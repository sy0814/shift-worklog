"""设备健康监测页面的接口。权限沿用 WinCC 监控：看 = wincc.view，设置和复核 = wincc.edit；设备还要本人看得见。"""

import threading
import time
from datetime import datetime, date, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, FiniteFloat
from sqlalchemy import delete, func, select

from .. import audit, equipment_access
from ..config import get_settings
from ..db import begin_sqlite_write
from ..models import (Equipment, EquipmentPoint, ExperienceCard, HealthBaseline, HealthCase, HealthSetup, Task,
                      TaskEquipment, User, WinccEvent, WinccPoint)
from ..wincc import anomalies, health, library, scope, screen_scale
from ..wincc.health_templates import BUILTINS
from ..wincc.signals import is_signal
from ..wincc.store import history
from .experience import _visible as readable
from .wincc import DB, Edit, Target, View

router = APIRouter(prefix="/api/wincc/health", tags=["wincc"])
HOUR, DAY = health.HOUR, health.DAY
BALLMILL = dict(ref="b:ballmill", content_rev=1, **BUILTINS["ballmill"])
BACKTEST_LOCK = threading.Lock()
Verdict = Literal["", "real", "false", "normal", "unsure", "sensor"]


def _device(db, w, pid, eid):
    e = db.scalar(select(Equipment).where(Equipment.id == eid, equipment_access.visible(w),
                                          (Equipment.plant_id == pid) | Equipment.company_shared))
    if e is None:
        raise HTTPException(404)
    return e


def _names(obj):
    return {x: getattr(obj, "name_" + x) or "" for x in ("zh", "sr", "en")}


def _linked(db, eid, pid):
    """这台设备已关联、本厂能用的点。"""
    query = (select(EquipmentPoint, WinccPoint).join(WinccPoint, WinccPoint.id == EquipmentPoint.point_id)
             .where(EquipmentPoint.equipment_id == eid, WinccPoint.active, scope.source_in(db, pid))
             .order_by(WinccPoint.source, WinccPoint.item_id))
    return db.execute(query).all()


def _setup(db, eid, pid):
    row = db.get(HealthSetup, eid)
    if row is not None and row.plant_id != pid:
        return None
    return row


def _param_specs(specs):
    return {k: dict(default=v[0], min=v[1], max=v[2]) for k, v in specs.items()}


def _summary(template):
    return {k: template[k] for k in ("ref", "content_rev", "names")}


def _audit_setup(values):
    # 模板可能是私人原件，设备留痕只记选用的版本，不重复存匹配词和整份定义。
    if values and values.get("template"):
        return values | {"template": _summary(values["template"])}
    return values


def _metrics(config):
    template = config.get("template")
    data = (template or BALLMILL)["data"]
    out = []
    for x in data["items"] + data["diffs"]:
        judge = x["judge"] if template else None
        default = x["limit"] if judge else None
        out.append(dict(key=x["key"], names=x["names"], group=x["group"], unit=x["unit"],
                        kind=x.get("kind", "num"), multi=x.get("multi", False), pick=x.get("pick", "max"),
                        derived="op" in x, judge=judge, default_limit=default, tol=x.get("tol") if template else None,
                        limit=config.get("limits", {}).get(x["key"], default)))
    return out


def _fields(config, linked):
    points = [(p.id, " ".join(_names(p).values()).strip() if config.get("template") else p.name_zh)
              for _, p in linked]
    return dict(metrics=_metrics(config), param_specs=_param_specs(health.specs(config)),
                suggest=health.suggest(points, config))


def _resolve(db, w, pid, ref):
    template = library.template(db, w, pid, ref)
    if template is None:
        library.missing()
    return template


def _data(db, setup, hour=None):
    p = health.params(setup.config)
    hour = hour if hour is not None else health.last_hour()
    pinned = setup.config.get("baseline_until")
    begin = min(pinned or hour, hour) - (p["window_days"] + p["lag_days"]) * DAY
    data, stable, state = health.load(db, setup, begin, hour + HOUR)
    excluded = health.excluded_hours(db, setup.equipment_id, setup.plant_id, begin, hour + HOUR)
    return data, stable, state, health.Baseline(data, stable, excluded, p, pinned), hour


def _status(db, setup, data, stable, base, hour, groups):
    ongoing = db.execute(select(HealthCase.grp, HealthCase.verdict).where(
        HealthCase.equipment_id == setup.equipment_id, HealthCase.plant_id == setup.plant_id,
        HealthCase.template == health.template_ref(setup.config), HealthCase.last_seen > hour - DAY)).all()
    recent = [t for t in stable if t > hour - DAY]
    cache, out = {}, {}
    for group in groups:
        verdicts = {v for g, v in ongoing if g == group}
        judged = bool(recent) and any(
            max(recent) in data.series.get(series, {}) and base.comparable(series, keys, max(recent), cache)
            for _, g, signals, keys in data.rules if g == group for series, _, _ in signals)
        out[group] = ("abnormal" if "real" in verdicts else "review" if "" in verdicts
                      else "normal" if judged else "nodata")
    return out


def _case(row, users=None):
    out = {k: getattr(row, k) for k in ("id", "template", "rule", "grp", "level", "evidence", "rule_version", "verdict",
                                        "cause", "action", "effect", "task_id", "reviewed_at")}
    out.update({k: getattr(row, k) * 1000 for k in ("start", "end", "last_seen")})
    out["reviewer"] = (users or {}).get(row.reviewed_by)
    return out


def _cases(db, eid, pid, limit=100):
    # 公司共享设备各厂都看得见，异常记录和复核内容只给记录所属的厂
    rows = db.scalars(select(HealthCase).where(HealthCase.equipment_id == eid, HealthCase.plant_id == pid)
                      .order_by(HealthCase.last_seen.desc(), HealthCase.id.desc()).limit(limit)).all()
    users = _reviewers(db, rows)
    return [_case(r, users) for r in rows]


def _reviewers(db, rows):
    return dict(db.execute(select(User.id, User.full_name)
                           .where(User.id.in_({r.reviewed_by for r in rows if r.reviewed_by}))).all())


@router.get("")
def overview(db: DB, w: View, pid: Target):
    """试点设备和（有修改权限时）可以加进来的设备。"""
    can_edit = w.plant_ok("wincc.edit", pid)
    devices = anomalies._devices(db, pid)
    setups = {s.equipment_id: s for s in db.scalars(select(HealthSetup).where(HealthSetup.plant_id == pid))}
    rows = db.scalars(select(Equipment).where(Equipment.id.in_(set(devices) | set(setups)),
                                              equipment_access.visible(w),
                                              (Equipment.plant_id == pid) | Equipment.company_shared)
                      .order_by(Equipment.code)).all()
    pending = dict(db.execute(select(HealthCase.equipment_id, func.count()).where(
        HealthCase.plant_id == pid, HealthCase.verdict == "").group_by(HealthCase.equipment_id)).all())
    items, candidates = [], []
    for e in rows:
        s = setups.get(e.id)
        info = dict(equipment_id=e.id, code=e.code, names=_names(e))
        if s is None:
            if can_edit and devices.get(e.id, ([], []))[0]:
                candidates.append(info)
        else:
            items.append(info | dict(enabled=s.enabled, paused=s.paused, pending=pending.get(e.id, 0),
                                     template=(s.config.get("template") or BALLMILL)["names"],
                                     has_run=bool(devices.get(e.id, ([], []))[0])))
    return dict(items=items, candidates=candidates, can_edit=can_edit,
                slots=[{k: s[k] for k in ("key", "group", "kind", "unit", "multi", "names")} for s in health.SLOTS],
                params=_param_specs(health.PARAMS), generic_params=_param_specs(health.GENERIC_PARAMS))


@router.get("/cases")
def records(db: DB, w: View, pid: Target, verdict: Verdict | None = None,
            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    query = (select(HealthCase, Equipment).join(Equipment, Equipment.id == HealthCase.equipment_id)
             .where(HealthCase.plant_id == pid, equipment_access.visible(w),
                    (Equipment.plant_id == pid) | Equipment.company_shared))
    if verdict is not None:
        query = query.where(HealthCase.verdict == verdict)
    total = db.scalar(query.with_only_columns(func.count()))
    rows = db.execute(query.order_by(HealthCase.last_seen.desc(), HealthCase.id.desc()).limit(limit).offset(offset)).all()
    users = _reviewers(db, (r for r, _ in rows))
    return dict(items=[_case(r, users) | dict(equipment_id=e.id, code=e.code, names=_names(e)) for r, e in rows],
                total=total)


@router.get("/{eid}/template")
def preview(eid: int, ref: str, db: DB, w: View, uid: Edit, pid: Target):
    _device(db, w, pid, eid)
    template = _resolve(db, w, pid, ref)
    config = {} if ref == BALLMILL["ref"] else dict(template=template)
    return dict(template=_summary(template), **_fields(config, _linked(db, eid, pid)))


@router.get("/{eid}")
def detail(eid: int, db: DB, w: View, pid: Target):
    e = _device(db, w, pid, eid)
    setup = _setup(db, eid, pid)
    linked = _linked(db, eid, pid)
    displays = screen_scale.shown(db, pid)
    points = [dict(id=p.id, source=p.source, item_id=p.item_id, names=_names(p), unit=p.unit, kind=p.kind,
                   checked=p.name_checked, screen=sorted({(mul, label or screen_scale.unit(p.unit))
                                                          for mul, label in displays.get(p.id, ())})) for _, p in linked]
    signals = {name: [dict(id=p.id, bit=getattr(link, name + "_bit")) for link, p in linked if is_signal(link, name)]
               for name in ("run", "fault")}
    config = setup.config if setup else {}
    fields = _fields(config, linked)
    groups = (list(dict.fromkeys(x["group"] for x in fields["metrics"] if x["judge"]))
              if config.get("template") else health.GROUPS)
    out = dict(equipment_id=eid, code=e.code, names=_names(e), points=points, signals=signals,
               **fields, group_order=groups, template_status="current",
               can_edit=w.plant_ok("wincc.edit", pid), setup=None, cases=_cases(db, eid, pid), baselines=[])
    if setup is None:
        return out
    data, stable, state, base, hour = _data(db, setup)
    cache, now = {}, []
    recent = [t for t in stable if t > hour - DAY]
    for key, values in data.series.items():
        at = max((t for t in values if t > hour - DAY), default=None)
        stats = base.of(key, data.same_keys(key), at, cache) if at is not None and at in stable else None
        row = dict(series=key, at=None if at is None else at * 1000, value=None if at is None else values[at])
        if stats:
            row.update({k: stats[k] for k in ("median", "p5", "p95", "n")}, dev=values[at] - stats["median"])
        now.append(row)
    by_id = {p.id: p for _, p in linked}
    quality = []
    # 按原始配置查：取消关联 / 停用的点不参与计算，但要提示
    slots = config.get("slots") or {}
    used, scale_issues = screen_scale.resolve(db, setup, slots, data.items)
    for key, (ids, scale) in health.bound(config | {"slots": used}).items():  # scale 空 = 画面说法不一
        spec = data.items[key]
        for i in ids:
            p, issues = by_id.get(i), []
            if p is None:
                issues = ["unlinked"]
            elif spec["kind"] != "bool":
                raw = data.raw.get(i, {})
                last = [raw.get(hour - k * HOUR) for k in range(3)]
                if not any(last):
                    issues.append("nodata")
                elif all(last) and all(x[1] == 0 for x in last) and len({x[0] for x in last}) == 1 \
                        and sum(1 for x in raw.values() if x[1]) > 0.9 * len(raw):
                    issues.append("stuck")
                if i in data.bad:
                    issues.append("range")
                if key in scale_issues:
                    issues.append(scale_issues[key])
                elif (p.unit and spec["unit"] and screen_scale.unit(p.unit) != screen_scale.unit(spec["unit"])
                      and scale == 1
                      and screen_scale.unit(spec["unit"]) not in {label for _, label in displays.get(i, ())}):
                    issues.append("unit")  # 画面上按模板的单位显示过的不算
            if p is not None and not p.name_checked:
                issues.append("name")
            good = sum(hour - k * HOUR in data.raw.get(i, {}) for k in range(24))
            quality.append(dict(slot=key, point_id=i, issues=issues,
                                coverage=None if spec["kind"] == "bool" else round(good / 24 * 100)))
    template = config.get("template") or BALLMILL
    if config.get("template"):
        latest = library.template(db, w, pid, template["ref"])
        out["template_status"] = "gone" if latest is None else "current" if latest == template else "newer"
    history_list = [v for v in config.get("history", []) if v.get("template", "") == health.template_ref(config)]
    names = dict(db.execute(select(User.id, User.full_name)
                            .where(User.id.in_({v["by"] for v in history_list if v["by"]}))).all())
    versions = [dict(at=v["at"] and v["at"] * 1000, by=names.get(v["by"]), params=health.params(v),
                     limits=_limits(config, v.get("limits", {})))
                for v in reversed(history_list)]
    out.update(
        setup=dict(enabled=setup.enabled, paused=setup.paused, rev=setup.rev,
                   slots={k: v | {"auto": screen_scale.follows(v)} for k, v in slots.items()},
                   scales={k: v.get("scale", 1) for k, v in used.items()},
                   template=_summary(template), limits=config.get("limits", {}),
                   params=health.params(config), baseline_until=config.get("baseline_until"), versions=versions),
        state=state(hour), hour=hour * 1000, stable_day=len(recent),
        groups=_status(db, setup, data, stable, base, hour, groups), now=now, quality=quality,
        baselines=[dict(until=b.until, version=b.version, hours=b.data["hours"], series=b.data["series"])
                   for b in db.scalars(select(HealthBaseline).where(*health.baseline_filter(setup))
                                       .order_by(HealthBaseline.until.desc()).limit(30))])
    return out


class SlotIn(BaseModel):
    points: list[int] = Field(max_length=24)
    scale: float = Field(1, ge=1e-6, le=1e6, allow_inf_nan=False)
    auto: bool | None = None  # 倍率跟着画面走。旧网页不带这个，按 screen_scale.follows 判断
    checked: bool = False
    bit: int | None = Field(None, ge=0, le=31)


class TemplateIn(BaseModel, extra="forbid"):
    ref: str
    content_rev: int


class SetupIn(BaseModel):
    rev: int = 0  # 0 = 新建
    enabled: bool = False
    paused: bool = False
    slots: dict[str, SlotIn] = Field(default_factory=dict)
    params: dict[str, float] = Field(default_factory=dict)
    baseline_until: int | None = None
    template: TemplateIn | None = None
    limits: dict[str, FiniteFloat] | None = None


def _params(config, given):
    """只存和默认不同的参数。"""
    out = {}
    for key, value in given.items():
        spec = health.specs(config).get(key)
        if spec is None or not spec[1] <= value <= spec[2]:
            raise HTTPException(422, "invalid health setup")
        if value != spec[0]:
            out[key] = int(value) if isinstance(spec[0], int) else value
    return out


def _limits(config, given):
    # 更新模板、恢复历史参数时，已删除或改为只显示的量不再保留限值。
    defaults = health.judged_metrics(config)
    if any(v <= 0 for v in given.values()):
        raise HTTPException(422, "invalid health setup")
    return {k: v for k, v in given.items() if k in defaults and v != defaults[k]["limit"]}


def _criteria(config):
    # 改名、改关键词或调整显示顺序不影响已经绑定的判断。
    template = config.get("template")
    if not template:
        return None
    data = template["data"]
    return template["ref"], {x["key"]: {k: v for k, v in x.items() if k not in ("names", "words")}
                             for x in data["items"] + data["diffs"]}


def _versions(row, config, uid):
    """参数的历史版本（最多 20 个），用来对比和回退。"""
    out = list(row.config.get("history") or [])

    def values(c):
        return dict(template=health.template_ref(c), limits=c.get("limits", {}), params=c.get("params") or {})

    if not out and row.rev:
        out.append(dict(at=None, by=None, **values(row.config), rule=health.RULE_VERSION))
    if not out or values(row.config) != values(config):
        out.append(dict(at=int(time.time()), by=uid, **values(config), rule=health.RULE_VERSION))
    return out[-20:]


def _config(db, w, body, row):
    eid, pid = row.equipment_id, row.plant_id
    template = row.config.get("template")
    if body.template:
        template = _resolve(db, w, pid, body.template.ref)
        library.check_rev(template["content_rev"], body.template.content_rev)
        if template["ref"] == BALLMILL["ref"]:
            template = None
    config = dict(template=template) if template else {}
    items = health.measurements(config)
    linked = {p.id: p for _, p in _linked(db, eid, pid)}
    used, slots = set(), {}
    for key, slot in body.slots.items():
        spec = items.get(key)
        if spec is None or (not spec["multi"] and len(slot.points) > 1) or len(set(slot.points)) != len(slot.points):
            raise HTTPException(422, "invalid health setup")
        if not slot.points:
            continue
        for i in slot.points:
            p = linked.get(i)
            if p is None:
                raise HTTPException(422, "health point not linked to this equipment")
            # 状态量要开关点，或状态字指定哪一位；数值量不能绑开关点
            bool_ok = p.kind == "bool" or (slot.bit is not None and p.kind != "string")
            if (spec["kind"] == "bool" and not bool_ok) or (spec["kind"] != "bool" and p.kind in ("bool", "string")):
                raise HTTPException(422, "health point type does not fit")
            if (i, slot.bit) in used:
                raise HTTPException(422, "health point used twice")
            used.add((i, slot.bit))
        slots[key] = slot.model_dump(exclude_none=True) | ({"scale": 1} if slot.auto else {})
    config.update(slots=slots, params=_params(config, body.params))
    limits = _limits(config, row.config.get("limits", {}) if body.limits is None else body.limits)
    if template:
        config["limits"] = limits
    if health.template_ref(row.config) == health.template_ref(config):
        for key, slot in slots.items():
            screen_scale.keep_choice(slot, (row.config.get("slots") or {}).get(key))
    changed = _criteria(row.config) != _criteria(config)
    if body.baseline_until is not None and not changed:
        if not db.scalar(select(HealthBaseline.id).where(*health.baseline_filter(row),
                                                         HealthBaseline.until == body.baseline_until)):
            raise HTTPException(422, "invalid health setup")
        config["baseline_until"] = body.baseline_until
    return config, changed


def _meaning(config, key):
    """比较设置有没有真的改：早先存的没写倍率跟不跟画面，补上再比。"""
    value = config.get(key)
    return {k: v | {"auto": screen_scale.follows(v)} for k, v in (value or {}).items()} if key == "slots" else value


def _drop_unreviewed(db, eid, pid, since=0):
    db.execute(delete(HealthCase).where(HealthCase.equipment_id == eid, HealthCase.plant_id == pid,
                                        HealthCase.verdict == "",
                                        HealthCase.last_seen > since))


@router.put("/{eid}")
def save(eid: int, body: SetupIn, db: DB, w: View, uid: Edit, pid: Target):
    begin_sqlite_write(db)
    _device(db, w, pid, eid)
    if body.template:
        library.lock(db, pid)
    # 第一次保存还没有配置行可锁，共享设备也只能由一个厂先启用。
    db.scalar(select(Equipment.id).where(Equipment.id == eid).with_for_update())
    row = db.get(HealthSetup, eid, with_for_update=True)
    if (row.rev if row else 0) != body.rev or (row and row.plant_id != pid):
        raise HTTPException(409, "record changed by others")
    old = None
    if row is None:
        row = HealthSetup(equipment_id=eid, plant_id=pid, enabled=False, paused=False, config={}, rev=0)
        db.add(row)
    else:
        old = dict(enabled=row.enabled, paused=row.paused,
                   **{k: v for k, v in row.config.items() if k not in ("history", "screen_scale")})
    config, changed = _config(db, w, body, row)
    changed = changed or any(_meaning(row.config, k) != _meaning(config, k) for k in ("slots", "params", "limits"))
    new = dict(enabled=body.enabled, paused=body.paused, **config)
    if old != new:
        audit.log(db, user_id=uid, entity="equipment", entity_id=eid, action="update", field="health_monitor",
                  old=_audit_setup(old), new=_audit_setup(new), extra={"plant_id": pid})
        row.config = config | {"history": _versions(row, config, uid),
                               "screen_scale": row.config.get("screen_scale") or {}}
        row.enabled, row.paused, row.rev = body.enabled, body.paused, row.rev + 1
        if changed:
            # 点位、倍率、参数改了，没复核过的卡按新口径重算
            row.mark = None
            _drop_unreviewed(db, eid, pid)
    db.commit()
    return {"rev": row.rev}


class Backtest(BaseModel):
    days: int = Field(30, ge=7, le=90)
    params: dict[str, float] = Field(default_factory=dict)
    limits: dict[str, FiniteFloat] | None = None


@router.post("/{eid}/backtest")
def backtest(eid: int, body: Backtest, db: DB, w: View, uid: Edit, pid: Target):
    """现在的参数和想试的参数在同一段历史上各跑一遍。不改任何记录。"""
    _device(db, w, pid, eid)
    setup = _setup(db, eid, pid)
    if setup is None:
        raise HTTPException(404)
    trial = setup.config | {"params": _params(setup.config, body.params)}
    if body.limits is not None:
        trial["limits"] = _limits(trial, body.limits)
    if not BACKTEST_LOCK.acquire(blocking=False):
        raise HTTPException(409, "backtest is busy")
    try:
        current, candidate = health.backtest(db, setup, [setup.config, trial], body.days, health.last_hour())
    finally:
        BACKTEST_LOCK.release()
    signals = {"i:" + key: dict(names=x["names"], judge=x["judge"]) for key, x in health.judged_metrics(trial).items()}
    for version in (current, candidate):
        for f in version["items"]:
            f["start"], f["end"] = f["start"] * 1000, f["end"] * 1000
            f["signal"] = signals.get(f["rule"])
    return dict(days=body.days, current=current, candidate=candidate)


@router.post("/{eid}/recompute")
def recompute(eid: int, db: DB, w: View, uid: Edit, pid: Target):
    """按现在的历史数据重算最近 7 天（补传数据后用）。复核过的卡不动。"""
    begin_sqlite_write(db)
    _device(db, w, pid, eid)
    setup = db.get(HealthSetup, eid, with_for_update=True)
    if setup is None or setup.plant_id != pid or not setup.enabled or setup.paused:
        raise HTTPException(409, "health monitoring is off")
    hour = health.last_hour()
    # 开始时间早于窗口的卡保留：窗口里重算不出它前面那段
    db.execute(delete(HealthCase).where(HealthCase.equipment_id == eid, HealthCase.plant_id == pid,
                                        HealthCase.verdict == "", HealthCase.start > hour - health.BACKFILL * HOUR))
    health.follow_screen(db, setup)  # 先记下画面现在的倍率，免得下一次定时又重算一遍
    health.evaluate(db, setup, hour, health.BACKFILL)
    health.snapshot(db, setup, (hour + HOUR) // DAY * DAY)
    setup.mark = hour
    audit.log(db, user_id=uid, entity="equipment", entity_id=eid, action="update", field="health_monitor",
              new=dict(recompute=hour), extra={"plant_id": pid})
    db.commit()
    return {"ok": True}


def _series(db, setup, key, start, end, step):
    """画曲线用，没有数据的时刻留空。"""
    config = setup.config
    items, derived = health.measurements(config), health.derived(config)
    used, _ = screen_scale.resolve(db, setup, config.get("slots") or {}, items)
    slots = health.bound(config | {"slots": used})
    parts = derived.get(key, (key,))
    if any(x not in slots for x in parts):
        raise HTTPException(404)
    ids = sorted({i for x in parts for i in slots[x][0]} & {p.id for _, p in _linked(db, setup.equipment_id,
                                                                                   setup.plant_id)})
    rows = {}
    for r in history().rows(step, ids, start, end):
        if r.n:
            rows.setdefault(r._mapping["t"], {})[r.pid] = r.avg
    out = []
    width = HOUR if step == "hour" else 60  # 24 小时看分钟值
    for t in range(start // width * width, end, width):
        got = rows.get(t, {})

        def values(x):
            return [got[i] * slots[x][1] for i in slots[x][0] if i in got] if slots[x][1] else []  # 倍率说不准就不画
        if key in derived and len(parts) == 1:
            v = values(parts[0])
            value = max(v) - min(v) if len(v) > 1 else None
        elif key in derived:
            a, b = (health.pick(items[x])(values(x), default=None) for x in parts)
            value = a - b if a is not None and b is not None else None
        else:
            value = health.pick(items[key])(values(key), default=None)
        out.append((t * 1000, value))
    return dict(t=[t for t, _ in out], avg=[v for _, v in out])


@router.get("/{eid}/series")
def series(eid: int, db: DB, w: View, pid: Target, key: str, days: int = Query(1, ge=1, le=30)):
    _device(db, w, pid, eid)
    setup = _setup(db, eid, pid)
    if setup is None:
        raise HTTPException(404)
    end = int(time.time())
    return _series(db, setup, key, end - days * DAY, end, "minute" if days == 1 else "hour")


def _visible_tasks(db, w, eid, ids=None, around=None):
    """能看设备不等于能看任务正文：按任务本身的查看权限挑。"""
    query = (select(Task).join(TaskEquipment, TaskEquipment.task_id == Task.id)
             .where(TaskEquipment.equipment_id == eid, equipment_access.stats_tasks(w)))
    if ids is not None:
        query = query.where(Task.id.in_(ids))
    if around is not None:
        query = query.where(Task.shift_date.between(*around))
    found = db.scalars(query.order_by(Task.shift_date.desc(), Task.id.desc()).limit(200))
    return [t for t in found if readable(db, w, t)][:20]


def _task(t):
    return dict(id=t.id, date=t.shift_date.isoformat(), kind=t.kind, status=t.status,
                text={x: (getattr(t, "content_" + x) or "")[:200] for x in ("zh", "sr", "en")},
                lang=t.source_lang)


def _find(db, w, pid, cid, lock=False):
    query = select(HealthCase).where(HealthCase.id == cid, HealthCase.plant_id == pid)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404)
    _device(db, w, pid, row.equipment_id)
    return row


@router.get("/cases/{cid}")
def case_detail(cid: int, db: DB, w: View, pid: Target):
    row = _find(db, w, pid, cid)
    setup = _setup(db, row.equipment_id, pid)
    curves = []
    if setup and row.template == health.template_ref(setup.config):
        start, end = row.start - 3 * DAY, min(row.last_seen + DAY, int(time.time()))
        for s in row.evidence["signals"][:4]:
            try:
                got = _series(db, setup, s["series"], start, end, "hour")
            except HTTPException:
                continue  # 现在的配置里已经没有这一项
            curves.append(dict(series=s["series"], lo=s["p5"], hi=s["p95"], **got))
    ids = [p.id for _, p in _linked(db, row.equipment_id, pid)]
    alarms = db.execute(select(WinccEvent.at, WinccEvent.kind, WinccEvent.value, WinccPoint)
                        .join(WinccPoint, WinccPoint.id == WinccEvent.point_id)
                        .where(WinccEvent.point_id.in_(ids), WinccEvent.at >= (row.start - HOUR) * 1000,
                               WinccEvent.at <= row.last_seen * 1000)
                        .order_by(WinccEvent.at.desc()).limit(20)).all()
    tz = get_settings().tz
    day = datetime.fromtimestamp(row.start, tz).date()
    around = (day - timedelta(days=7), datetime.fromtimestamp(row.last_seen, tz).date() + timedelta(days=7))
    tasks = _visible_tasks(db, w, row.equipment_id, around=around)
    if row.task_id and row.task_id not in {t.id for t in tasks}:
        tasks += _visible_tasks(db, w, row.equipment_id, ids=[row.task_id])
    cards = []
    for c, day, last in db.execute(
            select(ExperienceCard, Task.shift_date, Task).join(Task, Task.id == ExperienceCard.last_task_id)
            .where(ExperienceCard.equipment_id == row.equipment_id, ExperienceCard.status == "confirmed",
                   equipment_access.stats_tasks(w))
            .order_by(Task.shift_date.desc()).limit(50)):
        if readable(db, w, last):
            cards.append(dict(id=c.id, date=day.isoformat(), fields=c.fields))
            if len(cards) == 5:
                break
    history_rows = db.execute(select(HealthCase.id, HealthCase.start, HealthCase.verdict).where(
        HealthCase.equipment_id == row.equipment_id, HealthCase.plant_id == pid, HealthCase.rule == row.rule,
        HealthCase.template == row.template, HealthCase.id != row.id)
        .order_by(HealthCase.start.desc()).limit(10)).all()
    return dict(case=_case(row), curves=curves,
                alarms=[dict(at=a.at, kind=a.kind, value=a.value, point=_names(a.WinccPoint),
                             item_id=a.WinccPoint.item_id) for a in alarms],
                tasks=[_task(t) for t in tasks],
                cards=cards,
                history=[dict(id=h.id, start=h.start * 1000, verdict=h.verdict) for h in history_rows])


class Review(BaseModel):
    verdict: Verdict
    cause: str = Field("", max_length=2000)
    action: str = Field("", max_length=2000)
    effect: str = Field("", max_length=2000)
    task_id: int | None = None
    seen: str = ""  # 打开时的结论，别人刚改过就不覆盖


@router.post("/cases/{cid}")
def review(cid: int, body: Review, db: DB, w: View, uid: Edit, pid: Target):
    begin_sqlite_write(db)
    row = _find(db, w, pid, cid, lock=True)
    if body.seen != row.verdict:
        raise HTTPException(409, "record changed by others")
    if body.task_id is not None and body.task_id != row.task_id \
            and not _visible_tasks(db, w, row.equipment_id, ids=[body.task_id]):
        raise HTTPException(422, "invalid health setup")
    new = body.model_dump(exclude={"seen"})
    old = {k: getattr(row, k) for k in new}
    if old != new:
        audit.log(db, user_id=uid, entity="equipment", entity_id=row.equipment_id, action="update",
                  field="health_case", old=old | {"case": row.id}, new=new | {"case": row.id},
                  extra={"plant_id": pid})
        for k, v in new.items():
            setattr(row, k, v)
        row.reviewed_by, row.reviewed_at = uid, int(time.time())
    db.commit()
    return {"ok": True}
