"""WinCC 网页接口。页面只能配置和读历史，不向采集机或 OPC 写值。"""

import base64
import csv
import io
import json
import math
import secrets
from datetime import datetime
from ipaddress import IPv4Address
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, FiniteFloat, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import analysis, audit, feishu, llm_config, permissions, secretbox, translation_service, translator
from ..config import get_settings
from ..db import begin_sqlite_write, get_db
from ..models import (
    AppSetting,
    User,
    WinccEvent,
    WinccPoint,
    WinccReport,
    WinccScreen,
    WinccSource,
)
from ..security import get_current_user, require_admin
from ..wincc import ai, reports, store
from ..wincc.receiver import millis, state

router = APIRouter(prefix="/api/wincc", tags=["wincc"])
DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_admin)]
Language = Literal["zh", "sr", "en"]


def viewer(db: DB, user: User = Depends(get_current_user)):
    w = permissions.who(db, user)
    permissions.require(w.has("wincc.view") or w.has("wincc.edit"))
    return w


View = Annotated[permissions.Who, Depends(viewer)]


def editor(w: View):
    permissions.require(w.has("wincc.edit"))
    return w.user.id


Edit = Annotated[int, Depends(editor)]


def _get(db, model, ident, lock=False):
    if lock:
        begin_sqlite_write(db)
    obj = db.get(model, ident, with_for_update=lock)
    if obj is None:
        raise HTTPException(404)
    return obj


def _sources(db):
    return db.scalars(select(WinccSource).order_by(WinccSource.code)).all()


@router.get("/meta")
def meta(db: DB, w: View):
    return dict(
        can_edit=w.has("wincc.edit"),
        is_admin=w.is_admin,
        now=millis(),
        sources=[dict(code=s.code, name=s.name) for s in _sources(db)],
        feishu_ready=bool(feishu.config(db)[0]),
        ai_ready=llm_config.current().configured,
    )


@router.get("/points")
def points(db: DB, w: View):
    return db.scalars(select(WinccPoint).order_by(WinccPoint.id)).all()


class Names(BaseModel):
    name_zh: str = Field("", max_length=1024)
    name_sr: str = Field("", max_length=1024)
    name_en: str = Field("", max_length=1024)


class PointPatch(Names):
    id: int
    alias: str = Field("", max_length=1024)
    unit: str = Field("", max_length=1024)
    decimals: int = Field(2, ge=0, le=15)
    lo: FiniteFloat | None = None
    hi: FiniteFloat | None = None
    alarm: bool = False
    active: bool = True


def _names(fields, row=None):
    if any(k.startswith("name_") for k in fields):
        names = translation_service.fill_names(
            {k: fields.get("name_" + k, getattr(row, "name_" + k, "")) for k in ("zh", "sr", "en")}
        )
        names["sr"] = translator.to_latin(names["sr"])
        fields.update({"name_" + k: v for k, v in names.items()})
    return fields


@router.put("/points")
def put_points(body: list[PointPatch], db: DB, uid: Edit):
    begin_sqlite_write(db)
    rows = {
        p.id: p
        for p in db.scalars(
            select(WinccPoint).where(WinccPoint.id.in_([x.id for x in body])).order_by(WinccPoint.id).with_for_update()
        )
    }
    for patch in body:
        row = rows.get(patch.id)
        if not row:
            raise HTTPException(404)
        changes = _names(patch.model_dump(exclude_unset=True, exclude={"id"}), row)
        audit.log_changes(db, row, changes, user_id=uid, entity="wincc_point", entity_id=row.id)
        if row.lo is not None and row.hi is not None and row.lo > row.hi:
            raise HTTPException(422)
    db.commit()
    return [rows[p.id] for p in body]


@router.get("/live")
def live(db: DB, w: View):
    now, sources, values = millis(), [], {}
    data = store.history().live()
    for s in _sources(db):
        item = data.get(s.code, {}) if s.enabled else {}
        sources.append(
            dict(
                code=s.code,
                state=state(item, now),
                last_at=item.get("last_at"),
                error=item.get("clock_error") or item.get("error", ""),
                clock_offset=item.get("clock_offset"),
                period_ms=item.get("period_ms", 1000),
                protocol=item.get("protocol", ""),
                points=item.get("points", len(item.get("values", {}))),
                good=item.get("good", 0),
                completeness=item.get("completeness", 0) if now - item.get("last_at", 0) < 3600000 else 0,
            )
        )
        values.update(item.get("values", {}))
    return dict(now=now, sources=sources, values=values)


def _range(db, points, start, end, limit, step=None):
    try:
        ids = list(dict.fromkeys(map(int, points.split(","))))
    except ValueError:
        raise HTTPException(422) from None
    if not 1 <= len(ids) <= 8 or any(i <= 0 or i > 2147483647 for i in ids) or not 0 <= start < end <= 253402300799999:
        raise HTTPException(422)
    start, end = (start + 999) // 1000, (end + 999) // 1000
    cfg = store.settings(db)
    age = millis() // 1000 - start
    minimum = 1
    if cfg["sec_days"] and age > cfg["sec_days"] * store.DAY:
        minimum = 60
    if cfg["minute_days"] and age > cfg["minute_days"] * store.DAY:
        minimum = 3600
    if step is None:
        desired = math.ceil((end - start) / limit)
        base = max(minimum, 3600 if desired >= 3600 else 60 if desired >= 60 else 1)
        step = max(1, math.ceil(desired / base)) * base
        if base == 1:
            sources = db.scalars(select(WinccPoint.source).where(WinccPoint.id.in_(ids)).distinct())
            changes = store.history().period_history()
            cycle = max(
                (seconds for src in sources for _, _, seconds in store.periods(changes[src], start, end)), default=1
            )
            step = math.ceil(step / cycle) * cycle
    else:
        base = 3600 if step % 3600 == 0 else 60 if step % 60 == 0 else 1
        if step < 1 or step > 2147483647 or (end - start) > step * limit or (end - start) // base > 2_000_000:
            raise HTTPException(422)
    # 桶以第一个可用的采样时间起算，不把范围之前的数据算进去。
    start = (start + base - 1) // base * base
    return store.history().trend(ids, start, end, step, base)


@router.get("/trend")
def trend(db: DB, w: View, points: str, start: int, end: int, max: int = Query(1500, ge=1, le=10000)):
    return _range(db, points, start, end, max)


def _safe(text):
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")) else text


@router.get("/export.csv")
def export(db: DB, w: View, points: str, start: int, end: int, step: int = Query(ge=1)):
    result = _range(db, points, start, end, 100000, step)
    ids = [s["id"] for s in result["series"]]
    tags = {p.id: p for p in db.scalars(select(WinccPoint).where(WinccPoint.id.in_(ids)))}
    # 每块最多约 64 KiB，避免长位号重复几十万次形成巨大的字符串。
    labels = {pid: [p.id, p.source, _safe(p.item_id), _safe(p.alias), _safe(p.unit)] for pid, p in tags.items()}

    def chunks():
        out = io.StringIO(newline="")
        out.write("\ufeff")
        writer = csv.writer(out)
        tz = get_settings().tz
        writer.writerow(["local_time", "utc_ms", "point_id", "source", "item_id", "alias", "unit", "avg", "min", "max"])
        for series in result["series"]:
            label = labels.get(series["id"])
            if label:
                for t, avg, low, high in zip(series["t"], series["avg"], series["min"], series["max"]):
                    local = datetime.fromtimestamp(t / 1000, tz).isoformat(sep=" ", timespec="seconds")
                    writer.writerow([local, t, *label, avg, low, high])
                    if out.tell() >= 65536:
                        yield out.getvalue()
                        out.seek(0)
                        out.truncate()
        yield out.getvalue()

    audit.log(
        db,
        user_id=w.user.id,
        action="export",
        entity="wincc_history",
        entity_id=0,
        new=dict(points=ids, start=start, end=end, step=step),
    )
    db.commit()
    return StreamingResponse(
        chunks(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=wincc.csv"}
    )


Num = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class Shape(BaseModel):
    """画面里的一台设备 / 一条管线。数值会拼进网页的 SVG，必须真的是数字；页面读取时按白名单再过一遍"""

    type: str | None = Field(None, max_length=40, pattern=r"^\w+$")
    x: Num | None = None
    y: Num | None = None
    w: Num | None = None
    h: Num | None = None
    rot: Num | None = None
    size: Num | None = None
    thick: Num | None = None
    pts: list[tuple[Num, Num]] = []
    bind: dict[str, bool | Num] = {}


class Drawing(BaseModel):
    w: Num | None = None
    h: Num | None = None
    items: list[Shape] = []
    pipes: list[Shape] = []


class Screen(Names):
    sort: int = 0
    data: dict

    @field_validator("data")
    @classmethod
    def drawing(cls, value):
        Drawing.model_validate(value)  # 只检查，不改写：原样存
        return value

    @model_validator(mode="after")
    def size(self):
        if len(json.dumps(self.data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()) > 1024**2:
            raise ValueError("1 MB")
        return self


class Update(Screen):
    base_version: int


@router.get("/screens")
def screens(db: DB, w: View):
    return db.scalars(select(WinccScreen).order_by(WinccScreen.sort, WinccScreen.id)).all()


def _screen_counts(before, after):
    # data 是前端自定义对象。无编号的条目按位置比对，不向日志写入图形内容。
    def index(data, key):
        entries = data.get(key)
        if not isinstance(entries, list):
            return {}
        result = {}
        for pos, item in enumerate(entries):
            ident = item.get("id") if isinstance(item, dict) else None
            key = ("id", ident) if type(ident) in (str, int) else None
            if key is None or key in result:
                key = ("pos", pos)
            result[key] = item
        return result

    counts = {}
    for key in ("items", "pipes"):
        old, new = index(before, key), index(after, key)
        counts[key] = dict(
            added=len(new.keys() - old.keys()),
            removed=len(old.keys() - new.keys()),
            changed=sum(old[i] != new[i] for i in old.keys() & new.keys()),
        )
    return counts


@router.post("/screens")
def create_screen(body: Screen, db: DB, uid: Edit):
    data = _names(body.model_dump())
    row = WinccScreen(**data)
    db.add(row)
    db.flush()
    audit.log(
        db,
        user_id=uid,
        action="create",
        entity="wincc_screen",
        entity_id=row.id,
        new={k: v for k, v in data.items() if k.startswith("name_")},
        extra=_screen_counts({}, row.data),
    )
    db.commit()
    return row


@router.put("/screens/{id}")
def update_screen(id: int, body: Update, db: DB, uid: Edit):
    row = _get(db, WinccScreen, id, True)
    if row.version != body.base_version:
        raise HTTPException(409, "wincc screen was changed by someone else")
    data = _names(body.model_dump(exclude={"base_version"}, exclude_unset=True), row)
    layout = data.pop("data")
    row.sort = data.pop("sort", row.sort)
    changed = {k: v for k, v in data.items() if getattr(row, k) != v}
    audit.log(
        db,
        user_id=uid,
        action="update",
        entity="wincc_screen",
        entity_id=id,
        old={k: getattr(row, k) for k in changed},
        new=changed,
        extra=_screen_counts(row.data, layout),
    )
    for k, v in changed.items():
        setattr(row, k, v)
    row.data = layout
    row.version += 1
    db.commit()
    return row


@router.delete("/screens/{id}")
def delete_screen(id: int, db: DB, uid: Edit):
    row = _get(db, WinccScreen, id, True)
    audit.log(
        db,
        user_id=uid,
        action="delete",
        entity="wincc_screen",
        entity_id=id,
        old=Screen.model_validate(row, from_attributes=True).model_dump(),
    )
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.get("/events")
def events(db: DB, w: View, limit: int = Query(200, ge=1, le=10000)):
    return db.scalars(select(WinccEvent).order_by(WinccEvent.at.desc(), WinccEvent.id.desc()).limit(limit)).all()


class Report(BaseModel):
    id: int | None = None
    name: str = Field(min_length=1, max_length=256)
    kind: Literal["shift", "daily", "weekly", "monthly"]
    time: str = Field("07:30", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    lang: Language = "zh"
    point_ids: list[int] = Field(min_length=1)
    feishu: bool = False
    enabled: bool = False
    ai: bool = False


def _revision(db, key, *, lock=False):
    # 整份替换必须锁同一行，空列表首次并发创建也不能同时通过版本检查。
    if lock:
        begin_sqlite_write(db)
        db.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '0') ON CONFLICT (key) DO NOTHING"),
            {"key": key},
        )
    row = db.get(AppSetting, key, with_for_update=lock)
    return row.value if row else 0


class ReportList(BaseModel):
    rev: int
    items: list[Report]


@router.get("/reports", response_model=ReportList)
def list_reports(db: DB, w: View):
    rev = _revision(db, "wincc_reports_rev")
    return dict(rev=rev, items=db.scalars(select(WinccReport).order_by(WinccReport.id)).all())


@router.put("/reports", response_model=ReportList)
def put_reports(body: ReportList, db: DB, uid: Edit):
    if _revision(db, "wincc_reports_rev", lock=True) != body.rev:
        raise HTTPException(409, "wincc reports were changed by someone else")
    db.merge(AppSetting(key="wincc_reports_rev", value=body.rev + 1))
    remaining = {r.id: r for r in db.scalars(select(WinccReport).with_for_update())}
    points = set(db.scalars(select(WinccPoint.id)))
    result = []
    for item in body.items:
        if not set(item.point_ids) <= points:
            raise HTTPException(422)
        fields = item.model_dump(exclude={"id"})
        if item.id:
            row = remaining.pop(item.id, None)
            if row is None:
                raise HTTPException(404)
            if row.kind != item.kind:
                fields["last_period"] = None
            audit.log_changes(db, row, fields, user_id=uid, entity="wincc_report", entity_id=row.id)
        else:
            row = WinccReport(**fields)
            db.add(row)
            db.flush()
            audit.log(db, user_id=uid, action="create", entity="wincc_report", entity_id=row.id, new=fields)
        result.append(row)
    for row in remaining.values():
        audit.log(
            db,
            user_id=uid,
            action="delete",
            entity="wincc_report",
            entity_id=row.id,
            old=Report.model_validate(row, from_attributes=True).model_dump(),
        )
        db.delete(row)
    db.commit()
    return dict(rev=body.rev + 1, items=result)


@router.get("/reports/{id}/preview")
def preview(id: int, db: DB, w: View):
    return reports.preview(db, _get(db, WinccReport, id))


@router.post("/reports/{id}/ai")
def ai_summary(id: int, db: DB, uid: Edit):
    """预览里试写一段 AI 总结。sent = 实际发给 AI 的内容，页面上能看到"""
    if not llm_config.current().configured:
        raise HTTPException(400, "AI API not configured")
    report = _get(db, WinccReport, id)
    content, names = reports.ai_input(db, report, reports.preview(db, report))
    lang = report.lang
    db.commit()  # 等 AI 时不占着数据库连接
    try:
        result = ai.summarize(content, names, lang, attempts=1)
    except analysis.AnalysisError:
        raise HTTPException(502, "wincc: AI summary failed") from None
    return result | dict(sent=content)


@router.post("/reports/{id}/send")
def send(id: int, db: DB, uid: Edit):
    result = reports.send(db, _get(db, WinccReport, id), uid)
    if result == "unconfigured":
        raise HTTPException(400, "feishu is not configured")
    if result == "failed":
        raise HTTPException(502, "feishu: delivery failed")
    return {"ok": True}


class Source(BaseModel):
    code: str = Field(pattern="^[A-Z]$")
    name: str = Field("", max_length=256)
    allowed_ip: str = ""
    enabled: bool = False

    @model_validator(mode="after")
    def address(self):
        if self.allowed_ip or self.enabled:
            ip = IPv4Address(self.allowed_ip)
            if ip.is_unspecified or ip.is_multicast or int(ip) == 0xFFFFFFFF:
                raise ValueError("IPv4")
            self.allowed_ip = str(ip)
        return self


class Settings(BaseModel):
    rev: int
    port: int = Field(5100, ge=1, le=65535)
    sec_days: int = Field(7, ge=0)
    minute_days: int = Field(90, ge=0)
    hour_days: int = Field(0, ge=0)
    alarm_feishu: bool = False
    alarm_lang: Language = "zh"
    sources: list[Source]


@router.get("/settings")
def settings(db: DB, admin: Admin):
    rev = _revision(db, "wincc_settings_rev")
    return store.settings(db) | dict(
        rev=rev,
        usage=store.history().usage(),
        sources=[
            dict(
                code=s.code,
                name=s.name,
                allowed_ip=s.allowed_ip,
                enabled=s.enabled,
                has_key=bool(s.key_enc and secretbox.decrypt(s.key_enc)),
            )
            for s in _sources(db)
        ],
    )


@router.put("/settings")
def put_settings(body: Settings, db: DB, admin: Admin):
    if len({s.code for s in body.sources}) != len(body.sources):
        raise HTTPException(422)
    if _revision(db, "wincc_settings_rev", lock=True) != body.rev:
        raise HTTPException(409, "wincc settings were changed by someone else")
    db.merge(AppSetting(key="wincc_settings_rev", value=body.rev + 1))
    old = store.settings(db)
    new = body.model_dump(exclude={"sources", "rev"})
    db.merge(AppSetting(key="wincc", value=new))
    audit.log(db, user_id=admin.id, action="update", entity="wincc_settings", entity_id=0, old=old, new=new)
    remaining = {s.code: s for s in db.scalars(select(WinccSource).with_for_update())}
    for src in body.sources:
        row = remaining.pop(src.code, None)
        if row:
            audit.log_changes(
                db, row, src.model_dump(exclude={"code"}), user_id=admin.id, entity="wincc_source", entity_id=src.code
            )
        else:
            db.add(WinccSource(**src.model_dump()))
            audit.log(
                db, user_id=admin.id, action="create", entity="wincc_source", entity_id=src.code, new=src.model_dump()
            )
    for row in remaining.values():
        audit.log(
            db,
            user_id=admin.id,
            action="delete",
            entity="wincc_source",
            entity_id=row.code,
            old=Source.model_validate(row, from_attributes=True).model_dump(),
        )
        db.delete(row)
    db.commit()
    return settings(db, admin)


@router.post("/sources/{code}/key")
def key(code: str, db: DB, admin: Admin, response: Response):
    row = _get(db, WinccSource, code, True)
    value = base64.b64encode(secrets.token_bytes(32)).decode()
    row.key_enc = secretbox.encrypt(value)
    audit.log(db, user_id=admin.id, action="rotate", entity="wincc_source", entity_id=code)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"key": value}
