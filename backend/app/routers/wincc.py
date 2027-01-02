"""WinCC 网页接口。页面只能配置和读历史，不向采集机或 OPC 写值。"""

import base64
import csv
import io
import json
import math
import re
import secrets
import string
from copy import deepcopy
from datetime import datetime
from ipaddress import IPv4Address
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute
from pydantic import (
    BaseModel, Field, FiniteFloat, StrictBool, StrictInt, StringConstraints, ValidationError, field_validator, model_validator,
)
from sqlalchemy import case, func, or_, select, text, tuple_, update
from sqlalchemy.orm import Session, undefer

from .. import analysis, audit, departments, equipment_access, feishu, llm_config, permissions, plant_scope, report_schedule, secretbox, translation_service, translations, translator
from ..config import get_settings
from ..db import begin_sqlite_write, get_db
from ..models import (
    PlantSetting,
    Department,
    Plant,
    User,
    WinccAlarm,
    WinccAlarmLog,
    WinccBot,
    Equipment,
    HealthSetup, WinccAnomaly,
    WinccEvent,
    WinccPart,
    WinccPartImage,
    WinccPartVersion,
    WinccPoint,
    WinccPointTable,
    WinccReport,
    WinccScreen,
    WinccScreenCheck,
    WinccSource,
    WinccTrendGroup,
)
from ..security import get_session_user, require_ops
from ..wincc import ai, anomalies, calcs, library, parts, point_excel, protocol, reports, screens as drawings, scope, store, texts, views
from ..wincc.views import revision as _revision
from ..wincc.receiver import SKEW_MS, millis, service_fresh, source_version, state, worker_missing
from . import transfers, translation

router = APIRouter(prefix="/api/wincc", tags=["wincc"])
DB = Annotated[Session, Depends(get_db)]
Ops = Annotated[User, Depends(require_ops)]
Language = Literal["zh", "sr", "en"]


def _who(db: DB, user: User = Depends(get_session_user)):
    return permissions.who(db, user)


Who = Annotated[permissions.Who, Depends(_who)]


async def _shown(request: Request, plant_id: int | None = None):
    # 旧版 /points 正文是数组。统一支持查询参数，整份保存还要核对正文和各行上的厂号。
    if request.method in ("PUT", "POST") and await request.body():
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(422) from None
        if isinstance(body, dict):
            shown = body.get("plant_id")
            if shown is not None:
                if type(shown) is not int or (plant_id is not None and plant_id != shown):
                    raise HTTPException(409, "record changed by others")
                plant_id = shown
            body = body.get("items", body.get("sources"))
        if isinstance(body, list) and any(isinstance(row, dict) and "plant_id" in row
                                         and row["plant_id"] != plant_id for row in body):
            raise HTTPException(409, "record changed by others")
    return plant_id


def _plant(request: Request, db: DB, w: Who, shown: int | None = Depends(_shown)):
    return departments.page_plant(db, w, shown, write=request.method != "GET")


Target = Annotated[int, Depends(_plant)]


def viewer(w: Who, pid: Target):
    permissions.require(transfers.can_view(w, "wincc", pid))
    return w


View = Annotated[permissions.Who, Depends(viewer)]


def editor(w: View, pid: Target):
    permissions.require(w.plant_ok("wincc.edit", pid))
    return w.user.id


Edit = Annotated[int, Depends(editor)]


def importer(w: View, pid: Target):
    permissions.require(transfers.can_import(w, "wincc", pid))
    return w.user.id


Import = Annotated[int, Depends(importer)]


def _get(db, model, ident, pid, lock=False):
    if lock:
        begin_sqlite_write(db)
    key = WinccSource.code if model is WinccSource else model.id
    query = select(model).where(key == ident, model.plant_id == pid)
    obj = db.scalar(query.with_for_update() if lock else query)
    if obj is None:
        if model is WinccScreen:
            raise HTTPException(404, "wincc screen not found")
        if model is WinccSource:
            raise HTTPException(404, "wincc source not found")
        raise HTTPException(404)
    return obj


def _sources(db, pid):
    return db.scalars(select(WinccSource).where(WinccSource.plant_id == pid, ~WinccSource.deleted).order_by(WinccSource.code)).all()


@router.get("/meta")
def meta(db: DB, w: Who, pid: Target):
    ops_only = w.is_ops and not w.is_company_admin
    if not ops_only:
        viewer(w, pid)
    bot_plants = []
    multi = departments.single_plant(db) is None
    if w.is_ops and multi:  # 旧网页的机器人选择框
        bot_plants = db.execute(select(Plant.id, Plant.name_zh, Plant.name_sr, Plant.name_en).where(
            Plant.id.in_(select(Department.plant_id))).order_by(Plant.sort_order, Plant.id)).mappings().all()
    sources = [dict(code=s.code, name=s.name) for s in _sources(db, pid)]
    if ops_only:
        # 输出选点只用标识和名称，不开放监控画面、实时值、限值或历史。
        p = WinccPoint
        points = db.execute(select(p.id, p.source, p.item_id, p.alias, p.name_zh, p.name_sr, p.name_en, p.active)
                            .where(scope.source_in(db, pid), p.active, p.source.not_in(_retired(db, pid)))
                            .order_by(p.id)).mappings().all()
        return dict(plant_id=pid, multi_plant=multi, is_admin=True, ops_only=True, can_edit=False,
                    can_export=False, can_import=False, sources=sources, bot_plants=bot_plants, output_points=points)
    return dict(
        plant_id=pid,
        multi_plant=multi,
        can_edit=w.plant_ok("wincc.edit", pid),
        # 「智能分析」页：能设置的人，或本厂已经有试点设备
        health=w.plant_ok("wincc.edit", pid) or db.scalar(select(HealthSetup.equipment_id).where(
            HealthSetup.plant_id == pid).limit(1)) is not None or library.has_push(db, w, pid),
        can_export=transfers.can_export(w, "wincc", pid),
        can_import=transfers.can_import(w, "wincc", pid),
        is_admin=w.is_ops,  # 旧网页用这个字段显示接收、输出设置
        now=millis(),
        sources=sources,
        bot_plants=bot_plants,
        feishu_ready=bool(feishu.targets(db, "wincc_report", pid)),
        ai_ready=llm_config.current().configured,
    )


def _retired(db, pid):
    return set(db.scalars(select(WinccSource.code).where(WinccSource.plant_id == pid, WinccSource.deleted)))


# 普通点表也会写进离线 HTML，不能自动带上新列。
_POINT_FIELDS = ("id", "source", "item_id", "alias", "name_zh", "name_sr", "name_en", "name_checked",
                 "unit", "kind", "decimals", "lo", "hi", "lo_delay", "hi_delay", "alarm", "active")
_PLC_FIELDS = ("plc_conn", "plc_group", "plc_address")


def _point(row, retired):
    return {k: getattr(row, k) for k in _POINT_FIELDS} | {"source_deleted": row.source in retired}


@router.get("/points")
def points(db: DB, w: View, pid: Target):
    retired = _retired(db, pid)
    query = select(WinccPoint).where(scope.source_in(db, pid)).order_by(WinccPoint.id)
    return [_point(p, retired) for p in db.scalars(query)]


@router.get("/points/plc")
def point_plc(db: DB, w: View, pid: Target, response: Response):
    response.headers["Cache-Control"] = "no-store"
    p = WinccPoint
    fields = [getattr(p, key) for key in _PLC_FIELDS]
    query = select(p.id, *fields).where(
        scope.source_in(db, pid), p.source.not_in(_retired(db, pid)), or_(*(f != "" for f in fields))
    ).order_by(p.id)
    return db.execute(query).mappings().all()


@router.post("/points/table")
def point_table(file: UploadFile, db: DB, w: Who, response: Response, plant_id: int | None = None):
    # multipart 没有 JSON 正文，不能走 _shown。厂号只取查询参数，仍按写接口核权。
    pid = departments.page_plant(db, w, plant_id, write=True)
    uid = importer(w, pid)
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "invalid wincc excel file")
    try:
        sheets = point_excel.read(file.file.read(point_excel.MAX_FILE + 1))
    except point_excel.TooLarge:
        raise HTTPException(413, "wincc excel file too large") from None
    except point_excel.TooManyRows:
        raise HTTPException(422, "wincc excel too many rows") from None
    except ValueError:
        raise HTTPException(400, "invalid wincc excel file") from None
    audit.log(db, user_id=uid, action="import", entity="wincc", entity_id="wincc_plc_table",
              extra={"plant_id": pid, "count": sum(len(s["rows"]) for s in sheets)})
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"sheets": sheets}


class Names(BaseModel):
    name_zh: str = Field("", max_length=1024)
    name_sr: str = Field("", max_length=1024)
    name_en: str = Field("", max_length=1024)


class PointFields(Names):
    id: int
    unit: str = Field("", max_length=1024)
    decimals: int = Field(2, ge=0, le=15)
    lo: FiniteFloat | None = None
    hi: FiniteFloat | None = None
    alarm: bool = False
    active: bool = True
    lo_delay: int = 5
    hi_delay: int = 5
    plc_conn: str = Field("", max_length=1024)
    plc_group: str = Field("", max_length=1024)
    plc_address: str = Field("", max_length=1024)
    base_plc: tuple[str, str, str] | None = Field(None, exclude=True)

    @field_validator(*_PLC_FIELDS, "base_plc", mode="before")
    @classmethod
    def validate_plc(cls, value, info):
        if info.field_name == "base_plc":
            if not isinstance(value, (tuple, list)) or len(value) != 3:
                raise HTTPException(422, "invalid wincc plc fields")
            values = value  # 预览值须原样核对
        else:
            value = value.strip() if isinstance(value, str) else value
            values = (value,)
        if any(not isinstance(v, str) or len(v) > 1024 or re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", v)
               for v in values):
            raise HTTPException(422, "invalid wincc plc fields")
        return value

    @field_validator("lo_delay", "hi_delay", mode="before")
    @classmethod
    def delay(cls, v):
        if type(v) is not int or not 0 <= v <= 3600:
            raise HTTPException(422, "invalid wincc alarm delay")
        return v


class PointPatch(PointFields):
    source: str | None = Field(None, exclude=True)
    alias: str = Field("", max_length=1024)
    name_checked: bool = False
    seen: str | None = Field(None, max_length=1024, exclude=True)  # 核对时页面上看到的中文备注


class ImportPoint(PointFields, extra="forbid"):
    text: str = Field("", min_length=1, max_length=1024)
    base: tuple[str, str, str] = ("", "", "")

    @field_validator("text", "name_zh", "name_sr", "name_en", "unit", mode="before")
    @classmethod
    def clean(cls, value, info):
        if not isinstance(value, str):
            return value
        if "\0" in value:
            raise ValueError("NUL")
        if info.field_name == "text":
            return translator.to_latin(" ".join(value.split()))
        return translator.to_latin(value) if info.field_name == "name_sr" else value

    @model_validator(mode="after")
    def one_format(self):
        if self.text and self.model_fields_set.intersection(Names.model_fields):
            raise ValueError("text and name")
        return self


class ImportPoints(BaseModel, extra="forbid"):
    plant_id: int | None = None
    items: list[ImportPoint] = Field(min_length=1, max_length=5000)

    @field_validator("items")
    @classmethod
    def unique_ids(cls, items):
        if len({p.id for p in items}) != len(items):
            raise ValueError("duplicate id")
        return items


def _lock_points(db, pid, body):
    begin_sqlite_write(db)
    ids = {p.id for p in body}
    if any(i < 1 or i > 2147483647 for i in ids):
        raise HTTPException(404, "wincc point not found")
    query = select(WinccPoint).where(WinccPoint.id.in_(ids), scope.source_in(db, pid)).order_by(WinccPoint.id).with_for_update()
    if any(p.model_fields_set.intersection(_PLC_FIELDS) for p in body):
        query = query.options(*(undefer(getattr(WinccPoint, k)) for k in _PLC_FIELDS))
    rows = {p.id: p for p in db.scalars(query)}
    if len(rows) != len(ids):
        raise HTTPException(404)
    if any(isinstance(p, PointPatch) and p.source is not None and rows[p.id].source != p.source for p in body):
        raise HTTPException(404, "wincc point not found")
    retired = _retired(db, pid)
    if any(p.source in retired for p in rows.values()):
        raise HTTPException(409, "wincc point source is retired")
    return rows, retired


def _update_point(db, uid, pid, row, patch, changes):
    # 地址不交给 log_changes，审计列表和详情都只能看到改过哪些字段。
    plc = {k: changes.pop(k) for k in _PLC_FIELDS if k in changes}
    if isinstance(patch, ImportPoint):
        plc = {k: v for k, v in plc.items() if v}
    if plc:
        if patch.base_plc is None:
            raise HTTPException(422, "invalid wincc plc fields")
        if patch.base_plc != tuple(getattr(row, k) for k in _PLC_FIELDS):
            raise HTTPException(409, "wincc point was changed by someone else")
    changed = audit.log_changes(db, row, changes, user_id=uid, entity="wincc_point", entity_id=row.id,
                                extra={"plant_id": pid})
    for key, value in plc.items():
        if getattr(row, key) != value:
            setattr(row, key, value)
            changed = True
            audit.log(db, user_id=uid, action="update", entity="wincc_point", entity_id=row.id, field=key,
                      new="changed" if value else "cleared", extra={"plant_id": pid})
    if changes.keys() & {"lo", "hi", "alarm"}:
        if row.lo is not None and row.hi is not None and row.lo >= row.hi:
            raise HTTPException(422, "wincc low limit must be below high limit")
        if row.alarm and row.lo is None and row.hi is None:
            raise HTTPException(422, "wincc alarm requires a limit")
    return changed


def _save_points(db, pid, named):
    pending = {text for row in named if (text := texts.point_source(row))}
    if pending:
        translations.register_wincc(db, pending, wincc=False)
    db.commit()
    if pending:
        # 和翻译队列各自提交后都查一次，谁先提交都能补上。
        translation_service.fill_point_names(pending, {p.id: texts.point_names(p) for p in named}, plant_id=pid)
        translation_service.enqueue_translations()


class _PointWriteRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request):
            try:
                return await original(request)
            except RequestValidationError as exc:
                # 缺 id、重复 id 等错误的 input 会带回整行甚至整张地址表。
                errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
                raise RequestValidationError(errors) from None

        return handle


def import_points(body: ImportPoints, db: DB, uid: Import, pid: Target):
    rows, _ = _lock_points(db, pid, body.items)
    named, updated = [], 0
    for item in body.items:
        row = rows[item.id]
        changes = item.model_dump(exclude_unset=True, exclude={"id", "text", "base"})
        if item.text or item.model_fields_set.intersection(Names.model_fields):
            # 预览后译文刚写回来也算改过，整批重新核对。
            if "base" in item.model_fields_set and item.base != texts.point_names(row):
                raise HTTPException(409, "wincc point was changed by someone else")
            named.append(row)
            if item.text:
                if item.text not in texts.point_names(row):
                    changes.update(dict.fromkeys(Names.model_fields, item.text))
            else:
                names = {k: changes.get(k, getattr(row, k)) for k in Names.model_fields}
                original = next((v for v in names.values() if v.strip()), "")
                changes.update({k: v if v.strip() else original for k, v in names.items()})
            if any(changes[k] != getattr(row, k) for k in Names.model_fields if k in changes):
                changes["name_checked"] = False  # 导入的备注要重新核对
        updated += _update_point(db, uid, pid, row, item, changes)
    audit.log(db, user_id=uid, action="import", entity="wincc", entity_id="wincc_points",
              extra={"plant_id": pid, "count": len(body.items), "updated": updated})
    _save_points(db, pid, named)
    return {"updated": updated}


def _fill_point_names(fields, saved):
    if any(k.startswith("name_") for k in fields):
        # 先转写，翻译失败时三个栏位才能用同一段原文排队。
        if "name_sr" in fields:
            fields["name_sr"] = translator.to_latin(fields["name_sr"])
        names = translation_service.fill_names(
            {k: fields.get("name_" + k, saved["name_" + k]) for k in ("zh", "sr", "en")}
        )
        names["sr"] = translator.to_latin(names["sr"])
        fields.update({"name_" + k: v for k, v in names.items()})


def put_points(body: list[PointPatch], db: DB, uid: Edit, pid: Target):
    # 翻译会单独写共用表，不能占着测点的写锁等模型。
    changesets = [p.model_dump(exclude_unset=True, exclude={"id"}) for p in body]  # seen 声明了 exclude
    named = [p.id for p in body if p.model_fields_set.intersection(Names.model_fields)]
    if named:
        scope.check_points(db, pid, (p.id for p in body))
        saved = {r.id: {k: getattr(r, k) for k in Names.model_fields}
                 for r in db.scalars(select(WinccPoint).where(WinccPoint.id.in_(named)))}
        db.rollback()
        for patch, fields in zip(body, changesets):
            if patch.id in saved:
                _fill_point_names(fields, saved[patch.id])
    rows, retired = _lock_points(db, pid, body)
    retry = []
    for patch, changes in zip(body, changesets):
        row = rows[patch.id]
        for key in changes.keys() - patch.model_fields_set:
            if getattr(row, key) != saved[patch.id][key]:
                del changes[key]  # 等翻译期间有人填过了
        old = texts.point_names(row)
        if patch.seen is not None and patch.seen != (row.name_zh or ""):
            raise HTTPException(409, "wincc point was changed by someone else")
        if "name_checked" not in changes and any(
                changes[k] != getattr(row, k) for k in patch.model_fields_set & set(Names.model_fields) if k in changes):
            changes["name_checked"] = False
        _update_point(db, uid, pid, row, patch, changes)
        if row.name_zh and row.name_zh == row.name_sr == row.name_en and old != texts.point_names(row):
            retry.append(row)
    _save_points(db, pid, retry)
    if retry:
        # 命中已有译文时，回填在另一个事务里完成，返回前一起刷新。
        query = select(WinccPoint).where(WinccPoint.id.in_([p.id for p in retry]))
        db.scalars(query.execution_options(populate_existing=True)).all()
    return [_point(rows[p.id], retired) for p in body]


router.add_api_route("/points/import", import_points, methods=["POST"], route_class_override=_PointWriteRoute)
router.add_api_route("/points", put_points, methods=["PUT"], route_class_override=_PointWriteRoute)


def _snapshot(db, pid, need_kinds):
    now, sources, values = millis(), [], {}
    alarms = {}
    data = store.history().live()
    configured = _sources(db, pid)
    # 接收服务独立重载。多厂再按在用点表核对旧实时文件，不能只信快照的外层来源代号。
    owners = None
    kinds = {}
    if need_kinds or departments.single_plant(db) is None:
        columns = [WinccPoint.id, WinccPoint.source]
        if need_kinds:
            columns.append(WinccPoint.kind)
        rows = select(*columns).where(
            WinccPoint.active, WinccPoint.source.in_([s.code for s in configured]))
        if need_kinds:
            owners = {}
            for ident, code, kind in db.execute(rows):
                owners[str(ident)] = code
                kinds[ident] = kind
        else:
            owners = {str(i): code for i, code in db.execute(rows)}
    statuses = []
    for s in configured:
        item = data.get(s.code, {}) if s.enabled and s.key_enc else {}
        if "version" in item and item["version"] != source_version(s):
            item = {}
        if status := item.get("fault_status"):
            status = dict(status, code=s.code)
            if now - status["status_at"] > 30000:
                status["state"] = "offline"
            statuses.append(status)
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
        values.update((k, v) for k, v in item.get("values", {}).items() if owners is None or owners.get(k) == s.code)
        alarms.update((k, v) for k, v in item.get("alarms", {}).items()
                      if v in ("lo", "hi") and (owners is None or owners.get(k) == s.code))
    # 接收进程尚未重载或已停止时，也不能展示停用点的旧值。
    if owners is None:
        for ident in db.scalars(select(WinccPoint.id).where(~WinccPoint.active)):
            values.pop(str(ident), None)
            alarms.pop(str(ident), None)
    evaluate = calcs.live_evaluator(sources, values, owners, kinds) if need_kinds else None
    return dict(now=now, sources=sources, values=values, alarms=alarms), configured, statuses, evaluate


@router.get("/live")
def live(db: DB, w: View, pid: Target):
    definitions = calcs.for_live(db, pid)
    calculate = bool(definitions) and calcs.enabled(db, pid)
    result, configured, statuses, evaluate = _snapshot(db, pid, calculate)
    if definitions:
        calcs.add_live(definitions, result["values"], evaluate)
    total, latest = _current_faults(db, configured, 1)
    result["faults"] = dict(total=total, latest=latest[0] if latest else None, sources=statuses)
    return result


def _fault_item(row):
    fields = ("id", "kind") if isinstance(row, WinccAlarmLog) else ("key", "since")
    return {k: getattr(row, k) for k in ("source", *fields, "at", "sev", "acked", "text", *protocol.ALARM_NAMES)}


def _current_faults(db, sources, limit):
    a = WinccAlarm
    enabled = [
        (a.source == s.code) & (a.version == source_version(s)) for s in sources if s.enabled and s.key_enc
    ]
    if not enabled:
        return 0, []
    # 只数未恢复的索引项，/live 最多取一条正文。
    where = (a.closed_at.is_(None), or_(*enabled))
    total = select(func.count()).select_from(a).where(*where).correlate(None).scalar_subquery()
    rows = db.execute(
        select(a, total).where(*where).order_by(a.started.desc(), a.source, a.key.desc()).limit(limit)
    ).all()
    return (rows[0][1] if rows else 0), [_fault_item(row) for row, _ in rows]


@router.get("/faults")
def faults(db: DB, w: View, pid: Target):
    total, items = _current_faults(db, _sources(db, pid), 500)
    return dict(now=millis(), total=total, items=items)


@router.get("/faults/history")
def fault_history(
    db: DB, w: View, pid: Target,
    source: str = Query("", pattern="^[A-Z]?$"),
    q: str = Query("", pattern=r"^[^\x00]*$"),
    kind: Literal["", "in", "out", "ack", "event"] = "",
    start: int | None = Query(None, ge=0, le=2**63 - 1),
    end: int | None = Query(None, ge=0, le=2**63 - 1),
    before: str = Query("", pattern=r"^([0-9]{1,19}:[0-9]{1,19})?$"),
    limit: int = Query(100, ge=1, le=200),
):
    h = WinccAlarmLog
    query = select(h).where(scope.source_in(db, pid, h.source))
    if source:
        query = query.where(h.source == source)
    if kind:
        query = query.where(h.kind == kind)
    if start is not None:
        query = query.where(h.at >= start)
    if end is not None:
        query = query.where(h.at < end)
    if before:
        at, ident = map(int, before.split(":"))
        if at >= 2**63 or not 0 < ident < 2**63:
            raise HTTPException(422)
        query = query.where(tuple_(h.at, h.id) < tuple_(at, ident))
    if q:
        cols = (h.text, h.src, h.cond, h.cls, h.typ, h.area)
        if db.get_bind().dialect.name == "sqlite":  # SQLite 的 lower 只认 ASCII
            db.connection().connection.driver_connection.create_function("casefold", 1, str.casefold)
            query = query.where(or_(*(func.casefold(c).contains(q.casefold(), autoescape=True) for c in cols)))
        else:
            query = query.where(or_(*(c.icontains(q, autoescape=True) for c in cols)))
    rows = db.scalars(query.order_by(h.at.desc(), h.id.desc()).limit(limit + 1)).all()
    cursor = f"{rows[limit - 1].at}:{rows[limit - 1].id}" if len(rows) > limit else None
    return dict(items=[_fault_item(row) for row in rows[:limit]], next=cursor)


def _diagnosis(source, has_key, item, status, now, receiver_at):
    if not source.enabled:
        return "disabled", ""
    if not has_key:
        return "no_key", ""
    if status == "online":
        return None, ""
    if receiver_at is None or now - receiver_at > 30000:
        return "receiver", ""
    if (rejected := item.get("rejected")) and now - rejected[0] <= 60000:
        return rejected[1], rejected[2]
    if status in ("opc_error", "stale"):
        return "opc", item.get("error", "")
    if service := item.get("service"):
        last_at = item.get("last_at")
        if last_at and service["at"] < last_at - SKEW_MS:
            return "silent", ""
        if service["event"] in ("stop", "shutdown"):
            return service["event"], ""
        if (service["worker"] == "stopped" and service_fresh(service, now)) or worker_missing(service, last_at, now):
            return "worker", service["error"]
        return "silent", ""
    return "none", ""


@router.get("/sources/diagnostics")
def diagnostics(db: DB, admin: Ops, pid: Target):
    now = millis()
    data = store.history().live()
    sources = _sources(db, pid)
    local = {"", *(s.code for s in sources)}
    receiver_at = max((v["receiver_at"] for c, v in data.items() if c in local and "receiver_at" in v), default=None)
    result = []
    for source in sources:
        item = data.get(source.code, {})
        if "version" in item and item["version"] != source_version(source):
            item = {}
        has_key = bool(source.key_enc and secretbox.decrypt(source.key_enc))
        if not source.enabled or not has_key:
            item = {"packet_at": data.get("", {}).get("arrivals", {}).get(source.allowed_ip)}
        status = state(item, now)
        reason, detail = _diagnosis(source, has_key, item, status, now, receiver_at)
        service = item.get("service")
        fields = ("at", "app", "up_ms", "boot_ms", "restarts", "worker")
        result.append(
            dict(
                code=source.code,
                state=status,
                last_at=item.get("last_at"),
                packet_at=item.get("packet_at"),
                reason=reason,
                detail=detail,
                receiver_at=receiver_at,
                service={k: service[k] for k in fields} if service else None,
            )
        )
    return result


class TrendLast(BaseModel):
    point_ids: list[StrictInt] = Field(max_length=8)
    span: Literal[3600, 28800, 86400, 604800, 2592000]


class TrendGroup(TrendLast):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00]+$")]
    point_ids: list[StrictInt] = Field(min_length=1, max_length=8)


class TrendPatch(TrendGroup):
    # 只改名时不带点和时间，不覆盖同一账号在别的电脑上刚存的内容
    point_ids: list[StrictInt] | None = Field(None, min_length=1, max_length=8)
    span: Literal[3600, 28800, 86400, 604800, 2592000] | None = None


def _group(row):
    data = dict(point_ids=row.point_ids, span=row.span)
    if row.name:
        data.update(id=row.id, name=row.name)
    return data


@router.get("/trend-groups")
def trend_groups(db: DB, w: View, pid: Target):
    query = select(WinccTrendGroup).where(WinccTrendGroup.user_id == w.user.id, WinccTrendGroup.plant_id == pid).order_by(WinccTrendGroup.name)
    rows = db.scalars(query).all()
    if rows:
        ids = {i for row in rows for i in row.point_ids}
        calcs.require(db, pid, ids)
        if departments.single_plant(db) is None:
            scope.check_points(db, pid, (i for i in ids if i >= 0))
    last, groups = None, []
    for row in rows:
        if row.name:
            groups.append(_group(row))
        else:
            last = _group(row)
    return dict(last=last, groups=groups)


def _locked_groups(db, uid, pid):
    # 锁账号，首次保存和检查数量上限时也能串行。
    calcs.lock(db, pid, shared=True)  # 删除计算测点会清理所有人的组，改名也不能覆盖清理结果。
    db.scalar(select(User.id).where(User.id == uid).with_for_update())
    return db.scalars(select(WinccTrendGroup).where(WinccTrendGroup.user_id == uid, WinccTrendGroup.plant_id == pid)).all()


def _named_group(rows, ident):
    for row in rows:
        if row.name and row.id == ident:
            return row
    raise HTTPException(404, "wincc trend group not found")


def _save_group(db, uid, pid, body, ident=None):
    rows = _locked_groups(db, uid, pid)
    by_name = {r.name: r for r in rows}
    name = getattr(body, "name", "")
    if name:
        row = _named_group(rows, ident) if ident is not None else None
        if name in by_name and by_name[name] is not row:
            raise HTTPException(409, "duplicate wincc trend group")
        if row is None and len(by_name.keys() - {""}) >= 30:
            raise HTTPException(409, "too many wincc trend groups")
    else:
        row = by_name.get("")
    if body.point_ids is None:
        ids = row.point_ids
    else:
        ids = list(dict.fromkeys(body.point_ids))
        calcs.require(db, pid, ids)
        scope.check_points(db, pid, (i for i in ids if i >= 0))
    fields = dict(name=name, point_ids=ids, span=body.span or row.span)
    if row is None:
        row = WinccTrendGroup(user_id=uid, plant_id=pid, **fields)
        db.add(row)
        db.flush()
        audit.log(db, user_id=uid, action="create", entity="wincc_trend_group", entity_id=row.id,
                  new=fields, extra={"plant_id": pid})
    elif not audit.log_changes(db, row, fields, user_id=uid, entity="wincc_trend_group", entity_id=row.id,
                               extra={"plant_id": pid}):
        return _group(row)
    db.commit()
    return _group(row)


@router.put("/trend-groups/last")
def put_last(body: TrendLast, db: DB, w: View, pid: Target):
    return _save_group(db, w.user.id, pid, body)


@router.post("/trend-groups")
def create_group(body: TrendGroup, db: DB, w: View, pid: Target):
    return _save_group(db, w.user.id, pid, body)


@router.put("/trend-groups/{ident}")
def put_group(ident: int, body: TrendPatch, db: DB, w: View, pid: Target):
    return _save_group(db, w.user.id, pid, body, ident)


@router.delete("/trend-groups/{ident}", status_code=204)
def delete_group(ident: int, db: DB, w: View, pid: Target):
    uid = w.user.id
    row = _named_group(_locked_groups(db, uid, pid), ident)
    audit.log(db, user_id=uid, action="delete", entity="wincc_trend_group", entity_id=row.id,
              old=_group(row), extra={"plant_id": pid})
    db.delete(row)
    db.commit()


def _range(db, points, start, end, limit, step=None, *, plant_id, max_samples=None, allow_calcs=False):
    try:
        ids = list(dict.fromkeys(map(int, points.split(","))))
    except ValueError:
        raise HTTPException(422) from None
    if (not 1 <= len(ids) <= 8 or any(not 1 <= abs(i) <= 2147483647 or i < 0 and not allow_calcs for i in ids)
            or not 0 <= start < end <= 253402300799999):
        raise HTTPException(422)
    definitions = calcs.require(db, plant_id, ids)
    real = [i for i in ids if i > 0] if definitions else ids
    scope.check_points(db, plant_id, real)
    start, end = (start + 999) // 1000, (end + 999) // 1000
    cfg = store.settings(db)
    now = millis() // 1000
    age = now - start
    changes = None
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
            sources = set(db.scalars(select(WinccPoint.source).where(WinccPoint.id.in_(real)).distinct())) if real else set()
            sources.update(row.source for row in definitions.values())
            changes = store.history().period_history()
            cycle = max(
                (seconds for src in sources for _, _, seconds in store.periods(changes[src], start, end)), default=1
            )
            step = math.ceil(step / cycle) * cycle
    else:
        base = 3600 if step % 3600 == 0 else 60 if step % 60 == 0 else 1
        if step < 1 or step > 2147483647 or (end - start) > step * limit or (end - start) // base > 2_000_000:
            raise HTTPException(422)
    if max_samples is not None and math.ceil((end - start) / base) * len(ids) > max_samples:
        raise HTTPException(422)
    # 桶以第一个可用的采样时间起算，不把范围之前的数据算进去。
    start = (start + base - 1) // base * base
    if not definitions:
        return store.history().trend(ids, start, end, step, base)
    with calcs.history_slot():
        result = store.history().trend(real, start, end, step, base)
        cutoff = now - min(7, cfg["sec_days"] or 7) * store.DAY
        calcs.add_trends(db, plant_id, definitions, ids, result, start, end, cutoff, changes)
        return result


@router.get("/trend")
def trend(db: DB, w: View, pid: Target, points: str, start: int, end: int, max: int = Query(1500, ge=1, le=10000)):
    return _range(db, points, start, end, max, plant_id=pid, allow_calcs=True)


def _safe(text):
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")) else text


@router.get("/export.csv")
def export(db: DB, w: View, pid: Target, points: str, start: int, end: int, step: int = Query(ge=1)):
    permissions.require(transfers.can_export(w, "wincc", pid))
    result = _range(db, points, start, end, 100000, step, plant_id=pid)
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
        extra={"plant_id": pid},
        new=dict(points=ids, start=start, end=end, step=step),
    )
    db.commit()
    return StreamingResponse(
        chunks(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=wincc.csv"}
    )


Num = Annotated[float, Field(strict=True, allow_inf_nan=False)]


Tag = tuple[
    Annotated[str, StringConstraints(pattern=r"^[A-Z]$")],
    Annotated[str, StringConstraints(min_length=1, max_length=1024, pattern=r"^[^\x00]+$")],
]


class Variable(BaseModel):
    """设备弹窗里的一个变量；show = 同时显示在画面上"""

    id: str = Field(max_length=40, pattern=r"^[\w-]+$")
    point: StrictInt | None = None
    wait: Tag | None = None
    label_zh: str = Field("", max_length=80)
    label_sr: str = Field("", max_length=80)
    label_en: str = Field("", max_length=80)
    unit: str = Field("", max_length=20)
    dec: StrictInt | None = Field(None, ge=0, le=6)
    mul: Num | None = None
    pos: Num | None = Field(None, ge=0, le=100)  # 物料计位置，占仓宽的百分比
    bit: StrictInt | None = Field(None, ge=0, le=31)  # 状态环：点是状态字，只看这一位（开到位）
    inv: StrictBool = False  # 状态环：反过来，0 = 开到位
    shut: StrictInt | None = Field(None, ge=0, le=31)  # 状态环：关到位是哪一位；两位都没到 = 黄
    shutInv: StrictBool = False
    show: StrictBool = False


class Card(BaseModel):
    """画面上小面板相对设备左上角的位置"""

    dx: Num
    dy: Num


class Shape(BaseModel):
    """画面里的一台设备 / 一条管线。数值会拼进网页的 SVG，必须真的是数字；页面读取时按白名单再过一遍"""

    el: str | None = None
    type: str | None = Field(None, max_length=40, pattern=r"^\w+$")
    x: Num | None = None
    y: Num | None = None
    w: Num | None = None
    h: Num | None = None
    rot: Num | None = None
    neat: StrictBool = False  # 按新排法画（支腿竖直、名称让开），点过角度按钮才有
    rev: StrictBool = False  # 反向运行，只改动画方向
    size: Num | None = None
    thick: Num | None = None
    high: Num | None = Field(None, ge=0.1, le=10000)
    drop: Num | None = Field(None, ge=5, le=95)
    span: Num | None = Field(None, ge=0.5, le=1000)
    angle: Num | None = Field(None, ge=10, le=60)
    pts: list[tuple[Num, Num]] = []
    tee: Literal["a", "b", "ab"] | None = None  # 管线哪一头吸附在别的管线上
    bind: dict[str, StrictBool | Num] = {}
    wait: dict[Literal["run", "fault", "back", "value", "level"], Tag] = {}
    vars: list[Variable] = Field([], max_length=60)
    card: Card | None = None

    @field_validator("bind", mode="before")
    @classmethod
    def check_bind(cls, value):
        if isinstance(value, dict):
            for key, v in value.items():
                if isinstance(v, float) and not math.isfinite(v):
                    raise HTTPException(422)
                if key in drawings.PARAMS and type(v) is not int:
                    raise ValueError(key)
                if key in ("runBit", "faultBit", "backBit") and (type(v) is not int or not 0 <= v <= 31):
                    raise ValueError(key)
                if key in ("on", "backOn", "min", "max", "mul") and type(v) not in (int, float):
                    raise ValueError(key)
                if key in ("inv", "invF", "invB", "backRun") and type(v) is not bool:
                    raise ValueError(key)
        return value


class Drawing(BaseModel):
    w: Num | None = None
    h: Num | None = None
    items: list[Shape] = []
    pipes: list[Shape] = []


class Screen(Names):
    sort: int = 0
    data: dict
    html: str = ""

    @field_validator("name_zh", "name_sr", "name_en")
    @classmethod
    def screen_name(cls, value, info):
        if "\0" in value:
            raise ValueError("name")
        return translator.to_latin(value.strip()) if info.field_name == "name_sr" else value.strip()

    @field_validator("html", mode="before")
    @classmethod
    def check_html(cls, value):
        if not isinstance(value, str) or chr(0) in value:
            raise HTTPException(422, "invalid wincc screen html")
        if len(value.encode()) > 3 * 1024**2:
            raise HTTPException(413, "wincc screen html exceeds 3 MB")
        return value

    @field_validator("data")
    @classmethod
    def drawing(cls, value):
        try:
            Drawing.model_validate(value)  # 保留前端扩展字段
        except ValidationError as exc:
            # 1e999 等会解析成无穷大，不能随校验错误原样写回 JSON。
            if any(e["type"] == "finite_number" for e in exc.errors()):
                raise HTTPException(422) from exc
            raise
        for shape in drawings.shapes(value):
            if "wait" in shape:
                for key in shape.get("bind", {}):
                    shape["wait"].pop(key, None)
                if not shape["wait"]:
                    del shape["wait"]
            for var in shape.get("vars", []):
                if var.get("point") is not None:
                    var.pop("wait", None)
        return value

    @model_validator(mode="after")
    def size(self):
        # 导入时同一长位号可以展开很多次，达到上限就停，避免一次拼出整个大字符串。
        encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        remaining = 1024**2
        for chunk in encoder.iterencode(self.data):
            remaining -= len(chunk.encode())
            if remaining < 0:
                raise ValueError("1 MB")
        return self


class Update(Screen):
    base_version: int


@router.get("/parts")
def list_parts(db: DB, w: View, pid: Target):
    used = parts.usage(db, views.screen_ids(db, w, pid))
    return [parts.present(row, used) for row in db.scalars(select(WinccPart).order_by(WinccPart.id))]


@router.get("/parts/images/{sha256}")
def part_image(sha256: str, db: DB, w: View):
    image = db.get(WinccPartImage, sha256) if parts.HASH.fullmatch(sha256) else None
    if not image:
        raise HTTPException(404, "wincc part not found")
    return Response(image.content, media_type=image.mime, headers={
        "Cache-Control": "private, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'",
    })


@router.post("/parts")
def create_part(body: dict, db: DB, user_id: Edit, pid: Target):
    parts.fields(body, "def", "name_zh name_sr name_en plant_id")
    uploads, refs = {}, set()
    data = parts.content(body, uploads, refs)
    parts.lock(db)
    existing = set(db.scalars(select(WinccPart.uid)))
    parts.capacity(len(existing) + 1)
    uid = secrets.token_hex(6)
    while uid in existing:
        uid = secrets.token_hex(6)
    parts.images(db, uploads, refs, [data["definition"]])
    row = WinccPart(uid=uid, active=True)
    parts.save(db, row, data, user_id, "create")
    parts.finish(db)
    return parts.present(row, parts.usage(db, select(WinccScreen.id).where(WinccScreen.plant_id == pid)))


@router.put("/parts/{uid}")
def update_part(uid: str, body: dict, db: DB, user_id: Edit, pid: Target):
    parts.fields(body, "def base_version active", "name_zh name_sr name_en plant_id")
    parts.check(type(body["active"]) is bool and type(body["base_version"]) is int)
    uploads, refs = {}, set()
    data = parts.content(body, uploads, refs)
    parts.lock(db)
    row = parts.get(db, uid, body["base_version"])
    parts.images(db, uploads, refs, [data["definition"]])
    row.active = body["active"]
    parts.save(db, row, data, user_id, "update")
    parts.finish(db)
    return parts.present(row, parts.usage(db, select(WinccScreen.id).where(WinccScreen.plant_id == pid)))


def _author(db, w):
    name = func.coalesce(func.nullif(User.full_name, ""), User.username)
    if plant_scope.company_people(w) or departments.single_plant(db) is not None:
        return name
    # 部件库共用，不能借版本和核对记录读到别厂的人员名单。
    people = plant_scope.worker_plants().subquery()
    local = select(people.c.id).where(people.c.plant == w.home_plant)
    return case(((User.id == w.user.id) | User.worker_id.in_(local), name), else_="")


@router.get("/parts/{uid}/versions")
def part_versions(uid: str, db: DB, w: View):
    row = parts.get(db, uid)
    v = WinccPartVersion
    query = (select(v, _author(db, w)).join(User, User.id == v.user_id)
             .where(v.part_id == row.id).order_by(v.version.desc()))
    return [dict(**parts.describe(item), at=item.updated_at, by=name)
            for item, name in db.execute(query)]


@router.post("/parts/{uid}/restore")
def restore_part(uid: str, body: dict, db: DB, user_id: Edit, pid: Target):
    parts.fields(body, "version base_version", "plant_id")
    parts.check(type(body["base_version"]) is int and type(body["version"]) is int
                and 1 <= body["version"] <= 2147483647)
    parts.lock(db)
    row = parts.get(db, uid, body["base_version"])
    old = db.scalar(select(WinccPartVersion).filter_by(part_id=row.id, version=body["version"]))
    if not old:
        raise HTTPException(404, "wincc part not found")
    data = {k: getattr(old, k) for k in (*parts.NAMES, "definition")}
    parts.save(db, row, data, user_id, "update", restored=old.version)
    parts.finish(db)
    return parts.present(row, parts.usage(db, select(WinccScreen.id).where(WinccScreen.plant_id == pid)))


@router.delete("/parts/{uid}")
def delete_part(uid: str, db: DB, user_id: Edit, base_version: int | None = None):
    parts.lock(db)
    row = parts.get(db, uid, base_version)
    # 与 INSERT、SELECT FOR UPDATE 和整批画面导入互斥，持锁到删除提交。
    _lock_screens(db)
    if parts.usage(db)[uid]:
        raise HTTPException(409, "wincc part is in use")
    parts.record(db, row, user_id, "delete")
    db.delete(row)
    parts.finish(db)
    return {"ok": True}


@router.post("/parts/import")
def import_parts(body: dict, db: DB, user_id: Import):
    parts.fields(body, "items replace", "plant_id")
    items = body["items"]
    parts.check(type(body["replace"]) is bool and isinstance(items, list) and 1 <= len(items) <= 50)
    uploads, refs, incoming = {}, set(), {}
    for item in items:
        parts.fields(item, "uid def", "name_zh name_sr name_en base_version")
        parts.check(type(item.get("base_version", 1)) is int)
        uid = item["uid"]
        parts.check(isinstance(uid, str) and parts.UID.fullmatch(uid) and uid not in incoming)
        incoming[uid] = parts.content(item, uploads, refs)

    parts.lock(db)
    existing = set(db.scalars(select(WinccPart.uid)))
    parts.capacity(len(existing | incoming.keys()))
    definitions = []
    rows = {r.uid: r for r in db.scalars(select(WinccPart).where(WinccPart.uid.in_(list(incoming))))}
    results = []
    for uid, data in incoming.items():
        row = rows.get(uid)
        if row is None:
            row = WinccPart(uid=uid, active=True)
            result = "new"
        elif all(getattr(row, k) == v for k, v in data.items()):
            result = "same"
        else:
            result = "updated" if body["replace"] else "kept"
            if result == "updated":
                parts.get(db, uid, next(i for i in items if i["uid"] == uid).get("base_version"))
        if result in ("new", "updated"):
            definitions.append(data["definition"])
            parts.save(db, row, data, user_id, "import", result=result)
        results.append(dict(uid=uid, result=result, version=row.version))
    parts.images(db, uploads, refs, definitions)
    parts.finish(db)
    return {"results": results}


@router.get("/texts")
def list_texts(db: DB, w: View, pid: Target):
    return translation.list_rows(db, wincc=True, used=views.text_scope(db, w, pid))


@router.put("/texts/{id}")
def edit_text(id: int, body: translation.TextEdit, db: DB, uid: Edit, w: View, pid: Target):
    return translation.edit_row(db, id, body, uid, wincc=True, used=views.text_scope(db, w, pid))


@router.post("/texts/retry")
def retry_texts(db: DB, uid: Edit, w: View, pid: Target):
    return translation.retry_rows(db, uid, wincc=True, used=views.text_scope(db, w, pid))


@router.get("/screens")
def screens(db: DB, w: View, pid: Target):
    query = select(WinccScreen, WinccScreen.html.is_not(None)).order_by(WinccScreen.sort, WinccScreen.id)
    query = query.where(WinccScreen.id.in_(views.screen_ids(db, w, pid)))
    result = [_screen(row, present) for row, present in db.execute(query)]
    points = None
    for screen in result:
        if drawings.waiting(screen["data"]):
            if points is None:
                points = drawings.point_ids(db, pid)
            screen["data"] = deepcopy(screen["data"])
            drawings.resolve(screen["data"], points)
    return result


def _screen(row, present):
    return {k: getattr(row, k) for k in ("id", "version", "sort", "name_zh", "name_sr", "name_en", "data")} | dict(
        has_html=present
    )


def _html_info(old, new):
    return dict(html_changed=old != new, html_bytes=len((new or "").encode()))


@router.get("/screens/{id}/html")
def screen_html(id: int, db: DB, w: View, pid: Target):
    query = select(WinccScreen.version, WinccScreen.html).where(WinccScreen.id == id)
    row = db.execute(query.where(WinccScreen.id.in_(views.screen_ids(db, w, pid)))).first()
    if not row:
        raise HTTPException(404, "wincc screen not found")
    return dict(id=id, version=row.version, html=row.html or "")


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


def _save_screens(db, rows):
    texts.register(db, rows)
    db.commit()
    translation_service.enqueue_translations()


@router.post("/screens")
def create_screen(body: Screen, db: DB, uid: Edit, pid: Target):
    calcs.lock(db, pid, shared=True)
    data = body.model_dump()
    data["html"] = body.html or None
    drawings.check_signals(db, pid, [body.data])
    row = WinccScreen(plant_id=pid, **data)
    db.add(row)
    db.flush()
    audit.log(
        db,
        user_id=uid,
        action="create",
        entity="wincc_screen",
        entity_id=row.id,
        new={k: v for k, v in data.items() if k.startswith("name_")},
        extra={"plant_id": pid} | _screen_counts({}, row.data) | _html_info(None, row.html),
    )
    _save_screens(db, [row])
    return _screen(row, bool(row.html))


class ImportScreen(Screen):
    html: str | None = None
    tags: dict[Annotated[str, StringConstraints(pattern=r"^[0-9]+$")], Tag]
    target_id: StrictInt | None = None
    base_version: StrictInt | None = None

    @field_validator("html", mode="before")
    @classmethod
    def check_html(cls, value):
        return None if value is None else super().check_html(value)

    @model_validator(mode="after")
    def named(self):
        names = (self.name_zh, self.name_sr, self.name_en)
        if not any(names):
            raise ValueError("name")
        # 文件只用 tags 内的临时编号。不能将本库的负编号当成丢失的文件编号静默剥离。
        if any(i is not None and i < 0 for shape in drawings.shapes(self.data) for i, _ in drawings.references(shape)):
            raise ValueError("tags")
        return self


class ScreenImport(BaseModel):
    dry_run: StrictBool
    items: list[ImportScreen] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def distinct(self):
        ids = [item.target_id for item in self.items if item.target_id is not None]
        if len(ids) != len(set(ids)):
            raise ValueError("target_id")
        return self


def _lock_screens(db):
    # 排序和批量追加都依赖完整集合，空表时也要防并发插入。普通读取不受影响。
    begin_sqlite_write(db)
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("LOCK TABLE wincc_screens IN EXCLUSIVE MODE"))


def _check_version(row, version):
    if row.version != version:
        raise HTTPException(409, "wincc screen was changed by someone else")


@router.post("/screens/import")
def import_screens(body: ScreenImport, db: DB, uid: Import, pid: Target):
    if not body.dry_run:
        calcs.lock(db, pid, shared=True)
    points = drawings.point_ids(db, pid)
    results = []
    for item in body.items:
        counts = drawings.resolve(item.data, points, item.tags)
        # 一个长位号可能被多处引用，展开为 wait 后仍须满足 1 MB。
        try:
            item.size()
        except ValueError:
            raise HTTPException(422)
        results.append(counts)

    drawings.check_signals(db, pid, (item.data for item in body.items),
                           (tag[0] for item in body.items for tag in item.tags.values()))
    saved = []
    if not body.dry_run:
        _lock_screens(db)
    ids = [i.target_id for i in body.items if i.target_id is not None]
    targets = {}
    if ids:
        targets = {r.id: r for r in db.scalars(select(WinccScreen).where(WinccScreen.plant_id == pid, WinccScreen.id.in_(ids)))}
        if len(targets) != len(ids):
            raise HTTPException(404, "wincc screen not found")
    last = db.scalar(select(func.max(WinccScreen.sort)).where(WinccScreen.plant_id == pid)) or 0
    for item, counts in zip(body.items, results):
        row = targets.get(item.target_id)
        if row is not None:
            _check_version(row, item.base_version)
        if not body.dry_run:
            if row is None:
                last += 1
                row = WinccScreen(plant_id=pid, sort=last)
                db.add(row)
            else:
                row.version += 1
                drawings.prune_checks(db, row.id, item.data)
            names = item.model_dump(include={"name_zh", "name_sr", "name_en"})
            for key, value in names.items():
                setattr(row, key, value)
            row.data = item.data
            row.html = item.html or None
            db.flush()
            audit.log(db, user_id=uid, action="import", entity="wincc_screen", entity_id=row.id,
                      new=names, extra=counts | {"plant_id": pid, "waiting": len(counts["waiting"]), "html_bytes": len((item.html or "").encode())})
            saved.append(row)
        counts.update(id=row.id if row else None, version=row.version if row else None)
    if not body.dry_run:
        _save_screens(db, saved)
    return {"results": results}


class ScreenOrder(BaseModel):
    ids: list[StrictInt]


@router.put("/screens/order")
def order_screens(body: ScreenOrder, db: DB, uid: Edit, pid: Target):
    _lock_screens(db)
    ids = set(db.scalars(select(WinccScreen.id).where(WinccScreen.plant_id == pid)))
    if len(body.ids) != len(ids) or set(body.ids) != ids:
        raise HTTPException(409, "wincc screen was changed by someone else")
    if ids:
        db.execute(update(WinccScreen), [dict(id=i, sort=n) for n, i in enumerate(body.ids, 1)])
    audit.log(db, user_id=uid, action="order", entity="wincc_screen", entity_id=0,
              extra={"plant_id": pid, "count": len(ids)})
    db.commit()
    return {"ok": True}


class ScreenCheck(BaseModel):
    item_id: str = Field(min_length=1, max_length=80, pattern=r"^[^\x00]+$")
    version: StrictInt
    result: Literal["ok", "bad"] | None
    note: str = Field("", max_length=300, pattern=r"^[^\x00]*$")
    calcs: dict[int, int] | None = Field(None, max_length=100)  # 看到的计算测点：编号 → content_rev


@router.get("/screens/checks")
def screen_checks(db: DB, w: View, pid: Target):
    c = WinccScreenCheck
    query = select(c, _author(db, w)).join(User, c.user_id == User.id).order_by(c.screen_id, c.item_id)
    rows = db.execute(query.where(c.screen_id.in_(views.screen_ids(db, w, pid)))).all()
    result = []
    if rows:
        points = drawings.point_tags(db, pid, checks=True)
        query = select(WinccScreen.id, WinccScreen.data).where(WinccScreen.id.in_({r.screen_id for r, _ in rows}))
        shapes = {sid: drawings.indexed(data) for sid, data in db.execute(query)}
        for check, name in rows:
            shape = shapes.get(check.screen_id, {}).get(check.item_id)
            if shape is not None:
                result.append(dict(screen_id=check.screen_id, item_id=check.item_id, result=check.result,
                                   note=check.note, by=name, at=check.at,
                                   stale=check.sig != drawings.signature(shape, points)))
    return result


@router.put("/screens/{id}/checks")
def set_screen_check(id: int, body: ScreenCheck, db: DB, uid: Edit, pid: Target):
    calcs.lock(db, pid, shared=True)
    screen = _get(db, WinccScreen, id, pid, True)
    _check_version(screen, body.version)
    shape = drawings.indexed(screen.data).get(body.item_id)
    if shape is None:
        raise HTTPException(404)
    check = db.get(WinccScreenCheck, (id, body.item_id))
    old = check.result if check else None
    if body.result is None:
        if check:
            db.delete(check)
    else:
        if not check:
            check = WinccScreenCheck(screen_id=id, item_id=body.item_id)
            db.add(check)
        ids = [v for k, v in shape.get("bind", {}).items() if k in drawings.PARAMS]
        ids.extend(v["point"] for v in drawings.orebin_meters(shape) if v.get("point") is not None)
        tags = drawings.point_tags(db, pid, ids, checks=True)
        # 网页带上它看到的计算版本。别人刚改了算法时，不能把旧数值的核对记到新算法上。
        if any(ident in tags and tags[ident][2] != rev for ident, rev in (body.calcs or {}).items() if ident < 0):
            raise HTTPException(409, "wincc calc was changed by someone else")
        check.sig = drawings.signature(shape, tags)
        check.result = body.result
        check.note = body.note
        check.user_id = uid
        check.at = millis()
    audit.log(db, user_id=uid, action="delete" if body.result is None else "update",
              entity="wincc_screen_check", entity_id=id, old=old, new=body.result,
              extra={"plant_id": pid, "item_id": body.item_id})
    db.commit()
    return {"ok": True}


@router.put("/screens/{id}")
def update_screen(id: int, body: Update, db: DB, uid: Edit, pid: Target):
    calcs.lock(db, pid, shared=True)
    row = _get(db, WinccScreen, id, pid, True)
    _check_version(row, body.base_version)
    data = body.model_dump(exclude={"base_version"}, exclude_unset=True)
    layout = data.pop("data")
    drawings.check_signals(db, pid, [layout])
    info = {} if departments.single_plant(db) == pid else {"plant_id": pid}
    if "html" in data:
        html = data.pop("html") or None
        info.update(_html_info(row.html, html))
        row.html = html
    row.sort = data.pop("sort", row.sort)
    changed = {k: v for k, v in data.items() if getattr(row, k) != v}
    old = {k: getattr(row, k) for k in changed}
    new = dict(changed)
    # 数据面板隐藏 / 取消隐藏：图形没变，单独记一笔
    was, now = (d.get("hidden") is True for d in (row.data, layout))
    if was != now:
        old["panel_hidden"], new["panel_hidden"] = was, now
    audit.log(
        db,
        user_id=uid,
        action="update",
        entity="wincc_screen",
        entity_id=id,
        old=old,
        new=new,
        extra=_screen_counts(row.data, layout) | info,
    )
    for k, v in changed.items():
        setattr(row, k, v)
    drawings.prune_checks(db, id, layout)
    row.data = layout
    row.version += 1
    _save_screens(db, [row])
    return _screen(row, bool(row.html))


@router.delete("/screens/{id}")
def delete_screen(id: int, db: DB, uid: Edit, pid: Target):
    row = _get(db, WinccScreen, id, pid, True)
    audit.log(
        db,
        user_id=uid,
        action="delete",
        entity="wincc_screen",
        entity_id=id,
        old=_screen(row, bool(row.html)),
        extra={"plant_id": pid} | _html_info(row.html, None),
    )
    views.discard(db, uid, pid, screen=id)
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.get("/events")
def events(db: DB, w: View, pid: Target, limit: int = Query(200, ge=1, le=10000)):
    e = WinccEvent
    query = select(e).where(scope.source_in(db, pid, e.source))
    if departments.single_plant(db) is None:
        point = select(WinccPoint.id).where(WinccPoint.id == e.point_id, WinccPoint.source == e.source)
        query = query.where(or_(e.point_id.is_(None), point.exists()))
    return db.scalars(query.order_by(e.at.desc(), e.id.desc()).limit(limit)).all()


def _anomalies(db, w, pid):
    a = WinccAnomaly
    ids = equipment_access.ids(w).where((Equipment.plant_id == pid) | Equipment.company_shared)
    return select(a).where(a.plant_id == pid, a.equipment_id.in_(ids),
                           or_(a.point_id.is_(None), a.point_id.in_(scope.point_ids(db, pid))))


@router.get("/anomalies")
def anomaly_list(db: DB, w: View, pid: Target):
    """异常预警（试运行）：最近的记录和每台设备学到哪了。"""
    query = _anomalies(db, w, pid).order_by(WinccAnomaly.start.desc(), WinccAnomaly.id.desc())
    rows = db.scalars(query.limit(200)).all()
    names = dict(db.execute(select(Equipment.id, Equipment.code)
                            .where(Equipment.id.in_({r.equipment_id for r in rows}))).all())
    items = [dict(id=r.id, equipment_id=r.equipment_id, code=names.get(r.equipment_id), point_id=r.point_id,
                  kind=r.kind, start=r.start * 1000, end=r.end * 1000, value=r.value, lo=r.lo, hi=r.hi,
                  verdict=r.verdict) for r in rows]
    return dict(items=items, equipment=anomalies.learning(db, visible=equipment_access.visible(w), plant_id=pid))


class Verdict(BaseModel):
    verdict: Literal["", "real", "false"]


@router.post("/anomalies/{id}")
def anomaly_verdict(id: int, body: Verdict, db: DB, w: View, uid: Edit, pid: Target):
    """人标「确实异常 / 误报」，以后据此调整判断。"""
    begin_sqlite_write(db)
    row = db.scalar(_anomalies(db, w, pid).where(WinccAnomaly.id == id).with_for_update())
    if row is None:
        raise HTTPException(404)
    if row.verdict != body.verdict:
        audit.log(db, user_id=uid, entity="wincc_anomaly", entity_id=row.id, action="update",
                  field="verdict", old=row.verdict, new=body.verdict, extra={"plant_id": pid})
        row.verdict = body.verdict
    db.commit()
    return {"ok": True}


class Report(BaseModel):
    id: int | None = None
    name: str = Field(min_length=1, max_length=256)
    kind: Literal["hourly", "shift", "daily", "weekly", "monthly"]
    time: str = Field("07:30", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    lang: Language = "zh"
    point_ids: list[int] = Field(min_length=1)
    feishu: bool = False
    enabled: bool = False
    ai: bool = False


class ReportList(BaseModel):
    rev: int
    items: list[Report]


@router.get("/reports", response_model=ReportList)
def list_reports(db: DB, w: View, pid: Target):
    rev = _revision(db, "wincc_reports_rev", plant_id=pid)
    query = select(WinccReport).where(WinccReport.plant_id == pid).order_by(WinccReport.id)
    rows = db.scalars(query).all()
    if rows and departments.single_plant(db) is None:
        scope.check_points(db, pid, (i for row in rows for i in row.point_ids))
    return dict(rev=rev, items=rows)


@router.put("/reports", response_model=ReportList)
def put_reports(body: ReportList, db: DB, uid: Edit, pid: Target):
    if _revision(db, "wincc_reports_rev", lock=True, plant_id=pid) != body.rev:
        raise HTTPException(409, "wincc reports were changed by someone else")
    db.merge(PlantSetting(plant_id=pid, key="wincc_reports_rev", value=body.rev + 1))
    query = select(WinccReport).where(WinccReport.plant_id == pid).with_for_update()
    remaining = {r.id: r for r in db.scalars(query)}
    points = set(db.scalars(scope.point_ids(db, pid)))
    result = []
    for item in body.items:
        if not set(item.point_ids) <= points:
            raise HTTPException(422)
        fields = item.model_dump(exclude={"id"})
        if item.kind == "hourly":
            fields["ai"] = False  # 一天要发 24 次，不附 AI 总结
        if item.id:
            row = remaining.pop(item.id, None)
            if row is None:
                raise HTTPException(404)
            if row.kind != item.kind:
                fields["last_period"] = None
            audit.log_changes(db, row, fields, user_id=uid, entity="wincc_report", entity_id=row.id, extra={"plant_id": pid})
        else:
            row = WinccReport(plant_id=pid, **fields)
            db.add(row)
            db.flush()
            audit.log(db, user_id=uid, action="create", entity="wincc_report", entity_id=row.id, new=fields, extra={"plant_id": pid})
        result.append(row)
    for row in remaining.values():
        audit.log(
            db,
            user_id=uid,
            action="delete",
            entity="wincc_report",
            entity_id=row.id,
            old=Report.model_validate(row, from_attributes=True).model_dump(), extra={"plant_id": pid},
        )
        db.delete(row)
    db.commit()
    return dict(rev=body.rev + 1, items=result)


@router.get("/reports/belts")
def report_belts(db: DB, w: View, pid: Target):
    """每小时报表能选的皮带面板（行名是“7-8时…”的数据面板）。"""
    query = select(WinccScreen).where(WinccScreen.id.in_(views.screen_ids(db, w, pid)))
    return [dict(id=s.id, names={x: getattr(s, "name_" + x) for x in ("zh", "sr", "en")},
                 point_ids=[weight for weight, _ in slots.values()]) for s, slots in reports.plant_belts(db, pid, query)]


@router.get("/reports/names")
def report_names(db: DB, w: View, pid: Target, lang: Language = "zh"):
    """测点没起名时，画面和数据面板上认出来的叫法（报表里用的就是这个）。"""
    query = select(WinccScreen).where(WinccScreen.id.in_(views.screen_ids(db, w, pid)))
    names, words = reports.screen_names(db, pid, lang, query)
    return dict(names=names, words=sorted(words))


@router.get("/reports/{id}/preview")
def preview(id: int, db: DB, w: View, pid: Target):
    query = select(WinccScreen).where(WinccScreen.id.in_(views.screen_ids(db, w, pid)))
    return reports.preview(db, _get(db, WinccReport, id, pid), screens=query)


@router.post("/reports/{id}/ai")
def ai_summary(id: int, db: DB, uid: Edit, pid: Target):
    """预览里试写一段 AI 总结。sent = 实际发给 AI 的内容，页面上能看到"""
    report = _get(db, WinccReport, id, pid)
    plant_scope.require_enabled(db, [pid])
    if not llm_config.current().configured:
        raise HTTPException(400, "AI API not configured")
    body = reports.preview(db, report)
    content, names = reports.ai_input(db, report, body)
    skipped = len(body["rows"]) - len(names)
    if not names:
        return dict(summary="", items=[], sent=None, skipped=skipped)
    lang = report.lang
    db.commit()  # 等 AI 时不占着数据库连接
    try:
        result = ai.summarize(content, names, lang, attempts=1)
    except analysis.AnalysisError:
        raise HTTPException(502, "wincc: AI summary failed") from None
    return result | dict(sent=content, skipped=skipped)


@router.post("/reports/{id}/send")
def send(id: int, db: DB, uid: Edit, pid: Target):
    failed = []
    report = _get(db, WinccReport, id, pid)
    plant_scope.require_enabled(db, [pid])
    result = reports.send(db, report, uid, failed_names=failed)
    if result == "partial":
        raise HTTPException(502, f"feishu: some bots failed: {', '.join(failed)}")
    if result == "empty":
        raise HTTPException(400, "wincc report has no active points")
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
    alarm_days: StrictInt = Field(180, ge=1, le=3650)
    alarm_feishu: bool = False
    alarm_lang: Language = "zh"
    sources: list[Source]
    restore_codes: list[str] = []


def _taken_codes(db, pid):
    codes = select(WinccSource.code)
    if db.get(Plant, pid).code != "concentrator":
        # 旧库可能先有点表或记录，后补来源。不能让别厂登记这个字母，接走原有历史。
        codes = codes.union(*(select(m.source) for m in (
            WinccPoint, WinccPointTable, WinccEvent, WinccAlarm, WinccAlarmLog)))
    return set(db.scalars(codes))


@router.get("/settings")
def settings(db: DB, admin: Ops, pid: Target):
    rev = _revision(db, "wincc_settings_rev")
    taken = _taken_codes(db, pid)
    return store.settings(db) | dict(
        rev=rev,
        free_codes=[c for c in string.ascii_uppercase if c not in taken],
        usage=store.history().usage(),
        retired_sources=[
            dict(code=s.code, name=s.name)
            for s in db.scalars(select(WinccSource).where(WinccSource.plant_id == pid, WinccSource.deleted).order_by(WinccSource.code))
        ],
        sources=[
            dict(
                code=s.code,
                name=s.name,
                allowed_ip=s.allowed_ip,
                enabled=s.enabled,
                has_key=bool(s.key_enc and secretbox.decrypt(s.key_enc)),
            )
            for s in _sources(db, pid)
        ],
    )


@router.put("/settings")
def put_settings(body: Settings, db: DB, admin: Ops, pid: Target):
    if len({s.code for s in body.sources}) != len(body.sources):
        raise HTTPException(422, "duplicate wincc source code")
    if _revision(db, "wincc_settings_rev", lock=True) != body.rev:
        raise HTTPException(409, "wincc settings were changed by someone else")
    old = store.settings(db)
    new = old | body.model_dump(exclude={"sources", "rev", "restore_codes"}, exclude_unset=True)
    if any(new[k] != old[k] for k in ("alarm_feishu", "alarm_lang")):
        # 原来的共用机器人只能在单厂时从这里改。多厂的报警选择和归属在同一处保存。
        departments.legacy_plant(db)
        feishu.bump_revision(db)
    store.save_settings(db, admin.id, body.rev, old, new)
    query = select(WinccSource).where(WinccSource.plant_id == pid).with_for_update()
    remaining = {s.code: s for s in db.scalars(query)}
    restore = set(body.restore_codes)
    retired = {c for c, r in remaining.items() if r.deleted}
    requested = {s.code for s in body.sources}
    new_codes = requested - remaining.keys()
    if new_codes and new_codes & _taken_codes(db, pid):
        raise HTTPException(422, "duplicate wincc source code")
    if len(restore) != len(body.restore_codes) or not restore <= retired & requested:
        raise HTTPException(422, "invalid wincc source restore")
    if (retired & requested) - restore:
        raise HTTPException(409, "wincc source code is retired")
    for src in body.sources:
        row = remaining.pop(src.code, None)
        if row:
            if row.deleted:
                row.key_enc = None
                row.deleted = False
                audit.log(db, user_id=admin.id, action="restore", entity="wincc_source", entity_id=row.code,
                          extra={"plant_id": pid})
            audit.log_changes(
                db, row, src.model_dump(exclude={"code"}), user_id=admin.id, entity="wincc_source", entity_id=src.code,
                extra={"plant_id": pid}
            )
        else:
            db.add(WinccSource(plant_id=pid, **src.model_dump()))
            audit.log(
                db, user_id=admin.id, action="create", entity="wincc_source", entity_id=src.code,
                new=src.model_dump(), extra={"plant_id": pid}
            )
    for row in remaining.values():
        if row.deleted:
            continue
        audit.log(
            db,
            user_id=admin.id,
            action="delete",
            entity="wincc_source",
            entity_id=row.code,
            old=Source.model_validate(row, from_attributes=True).model_dump(), extra={"plant_id": pid},
        )
        row.deleted, row.enabled, row.key_enc = True, False, None
    db.commit()
    return settings(db, admin, pid)


@router.post("/sources/{code}/key")
def key(code: str, db: DB, admin: Ops, response: Response, pid: Target):
    row = _get(db, WinccSource, code, pid, True)
    if row.deleted:
        raise HTTPException(404, "wincc source not found")
    value = base64.b64encode(secrets.token_bytes(32)).decode()
    row.key_enc = secretbox.encrypt(value)
    audit.log(db, user_id=admin.id, action="rotate", entity="wincc_source", entity_id=code,
              extra={"plant_id": pid})
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"key": value}


class Bot(BaseModel):
    id: int | None = None
    name: str
    enabled: bool = False
    lang: Language = "zh"
    sources: list[str] = []
    kinds: list[str]
    url: str | None = None
    secret: str | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not 1 <= len(value.strip()) <= 80 or chr(0) in value:
            raise ValueError("name")
        return value.strip()


class Bots(BaseModel):
    rev: int
    plant_id: int | None = None
    items: list[Bot]


def _bot(row):
    url = secretbox.decrypt(row.url_enc)
    return dict(
        id=row.id,
        name=row.name,
        enabled=row.enabled,
        lang=row.lang,
        sources=row.sources,
        kinds=row.kinds,
        topics=row.topics,
        url_hint="…" + url[-4:] if url else None,
        has_secret=bool(row.secret_enc),
    )


@router.get("/bots")
def bots(db: DB, admin: Ops, pid: Target):
    rev = _revision(db, feishu.REV)
    rows = db.scalars(select(WinccBot).where(WinccBot.plant_id == pid).order_by(WinccBot.id))
    return dict(rev=rev, plant_id=pid, items=[_bot(r) for r in rows],
                sources=list(db.scalars(select(WinccSource.code).where(WinccSource.plant_id == pid, ~WinccSource.deleted))))


@router.put("/bots")
def put_bots(body: Bots, db: DB, admin: Ops, pid: Target):
    if feishu.bump_revision(db) != body.rev:
        raise HTTPException(409, "wincc bots were changed by someone else")
    other = db.scalar(select(func.count()).select_from(WinccBot).where(WinccBot.plant_id.is_distinct_from(pid)))
    if len(body.items) + other > feishu.MAX_BOTS:
        raise HTTPException(422, "too many wincc bots")
    remaining = {r.id: r for r in db.scalars(select(WinccBot).where(WinccBot.plant_id == pid).with_for_update())}
    sources = set(db.scalars(select(WinccSource.code).where(WinccSource.plant_id == pid)))
    for item in body.items:
        if len(set(item.sources)) != len(item.sources) or not set(item.sources) <= sources:
            raise HTTPException(422, "invalid wincc bot sources")
        if (
            (not item.kinds and not (item.id in remaining and remaining[item.id].topics))
            or len(set(item.kinds)) != len(item.kinds)
            or not set(item.kinds) <= set(feishu.KINDS)
        ):
            raise HTTPException(422, "invalid wincc bot kinds")
        fields = item.model_dump(exclude={"id", "url", "secret"})
        if item.id is None:
            row = WinccBot(plant_id=pid, **fields)
            db.add(row)
        else:
            row = remaining.pop(item.id, None)
            if row is None:
                raise HTTPException(404, "wincc bot not found")
            audit.log_changes(db, row, fields, user_id=admin.id, entity="wincc_bot", entity_id=row.id,
                              extra={"plant_id": pid})
        try:
            feishu.set_credentials(row, item.url, item.secret)
        except ValueError:
            raise HTTPException(422, "invalid feishu webhook") from None
        db.flush()
        if item.id is None or item.url is not None or item.secret is not None:
            audit.log(
                db,
                user_id=admin.id,
                entity="wincc_bot",
                entity_id=row.id,
                action="create" if item.id is None else "update",
                new=fields if item.id is None else None,
                extra=dict(plant_id=pid, url_changed=item.url is not None, secret_changed=item.secret is not None),
            )
    for row in remaining.values():
        report_schedule.remove_bot(db, row.id)
        audit.log(db, user_id=admin.id, entity="wincc_bot", entity_id=row.id, action="delete",
                  old=dict(name=row.name), extra={"plant_id": pid})
        db.delete(row)
    db.commit()
    return bots(db, admin, pid)


@router.post("/bots/{id}/test")
def test_bot(id: int, db: DB, admin: Ops, pid: Target):
    row = db.get(WinccBot, id)
    if row is None or row.plant_id != pid:
        raise HTTPException(404, "wincc bot not found")
    bot = feishu.bot(row)
    uid = admin.id
    db.commit()
    message = {"zh": "报警发送测试", "sr": "Proba slanja alarma", "en": "Alarm delivery test"}[bot.lang]
    ok = feishu.deliver(
        id, bot.config, lambda config: feishu.post_message(*config, "MICA · WinCC", [[dict(tag="text", text=message)]])
    ) is None
    audit.log(db, user_id=uid, entity="wincc_bot", entity_id=id, action="test", new=dict(ok=ok), extra={"plant_id": pid})
    db.commit()
    if not ok:
        raise HTTPException(502, "feishu: delivery failed")
    return {"ok": True}
