"""磨矿工艺分析的接口。看 = wincc.view；配置、录化验 = wincc.edit。磨机设备还要本人看得见。"""

import time

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import audit, equipment_access
from ..db import begin_sqlite_write
from ..models import Equipment, ProcessCircuit, ProcessSample, WinccPoint, WinccScreen
from ..wincc import anomalies, process, scope, screen_scale, views
from .wincc import DB, Edit, Target, View

router = APIRouter(prefix="/api/wincc/process", tags=["wincc"])


def _mills(db, w, pid):
    ids = set(anomalies._devices(db, pid))
    return db.scalars(select(Equipment).where(Equipment.id.in_(ids), equipment_access.visible(w),
                                              (Equipment.plant_id == pid) | Equipment.company_shared)
                      .order_by(Equipment.code)).all()


def _circuit(db, w, pid, cid, lock=False):
    query = select(ProcessCircuit).where(ProcessCircuit.id == cid, ProcessCircuit.plant_id == pid)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None or (row.equipment_id and row.equipment_id not in {e.id for e in _mills(db, w, pid)}):
        raise HTTPException(404)
    return row


def _config(c):
    """早先存的没写倍率跟不跟画面，补上。"""
    return c.config | {"vars": {k: v | {"auto": screen_scale.follows(v)} for k, v in (c.config.get("vars") or {}).items()}}


def _out(db, c):
    used, issues = process.scales(db, c)
    return dict(id=c.id, name=c.name, equipment_id=c.equipment_id, config=_config(c), rev=c.rev, scales=used,
                scale_issues=issues)


@router.get("")
def overview(db: DB, w: View, pid: Target):
    mills = _mills(db, w, pid)
    seen = {e.id for e in mills}
    rows = db.scalars(select(ProcessCircuit).where(ProcessCircuit.plant_id == pid).order_by(ProcessCircuit.id))
    screens = select(WinccScreen).where(WinccScreen.id.in_(views.screen_ids(db, w, pid)))
    return dict(circuits=[_out(db, c) for c in rows if not c.equipment_id or c.equipment_id in seen],
                can_edit=w.plant_ok("wincc.edit", pid),
                mills=[dict(id=e.id, code=e.code, names={x: getattr(e, "name_" + x) or "" for x in ("zh", "sr", "en")})
                       for e in mills],
                belts=[{k: b[k] for k in ("screen_id", "name")} for b in process.belt_choices(db, pid, screens)],
                vars=[dict(key=k, unit=u) for k, u in process.VARS])


class Var(BaseModel):
    points: list[int] = Field(max_length=12)
    scale: float = Field(1, ge=1e-6, le=1e6, allow_inf_nan=False)
    auto: bool | None = None  # 倍率跟着画面走。旧网页不带这个


class CircuitIn(BaseModel):
    id: int | None = None
    rev: int = 0
    name: str = Field(min_length=1, max_length=100)
    equipment_id: int | None = None
    belt: int | None = None
    vars: dict[str, Var] = Field(default_factory=dict)
    goal: str = Field("rate", pattern="^(rate|energy)$")
    p80_max: float | None = Field(None, gt=0, le=10000, allow_inf_nan=False)
    lag_min: int = Field(30, ge=0, le=480)


@router.put("")
def save(body: CircuitIn, db: DB, w: View, uid: Edit, pid: Target):
    begin_sqlite_write(db)
    if body.equipment_id is not None and body.equipment_id not in {e.id for e in _mills(db, w, pid)}:
        raise HTTPException(422, "invalid health setup")
    ids = {i for v in body.vars.values() for i in v.points}
    if any(i < 1 or i > 2147483647 for i in ids):
        raise HTTPException(422, "invalid health setup")
    known = set(db.scalars(select(WinccPoint.id).where(WinccPoint.id.in_(ids), WinccPoint.active,
                                                       WinccPoint.kind.not_in(("bool", "string")),
                                                       scope.source_in(db, pid))))
    if ids - known or set(body.vars) - {k for k, _ in process.VARS}:
        raise HTTPException(422, "invalid health setup")
    if body.belt is not None and body.belt not in {b["screen_id"] for b in process.belt_choices(db, pid)}:
        raise HTTPException(422, "invalid health setup")
    if body.id is None:
        row, old = ProcessCircuit(plant_id=pid, rev=0, config={}, name=""), None
        db.add(row)
    else:
        row = _circuit(db, w, pid, body.id, lock=True)
        if row.rev != body.rev:
            raise HTTPException(409, "record changed by others")
        old = dict(name=row.name, equipment_id=row.equipment_id, **_config(row))
    config = body.model_dump(exclude={"id", "rev", "name", "equipment_id"}, exclude_none=True)
    for key, var in config["vars"].items():
        screen_scale.keep_choice(var, (row.config.get("vars") or {}).get(key))
        var["auto"] = screen_scale.follows(var)
        if var["auto"]:
            var["scale"] = 1
    new = dict(name=body.name, equipment_id=body.equipment_id, **config)
    if old != new:
        row.name, row.equipment_id, row.config, row.rev = body.name, body.equipment_id, config, row.rev + 1
        db.flush()
        audit.log(db, user_id=uid, entity="process_circuit", entity_id=row.id, action="update" if old else "create",
                  old=old, new=new, extra={"plant_id": pid})
    db.commit()
    return _out(db, row)


@router.get("/{cid}/analysis")
def analysis(cid: int, db: DB, w: View, pid: Target, days: int = Query(30, ge=1, le=180)):
    return process.analyse(db, _circuit(db, w, pid, cid), days)


SAMPLE = ("kind", "sampled_at", "result_at", "p80", "f80", "solids", "ore", "balls_kg", "note")


@router.get("/{cid}/samples")
def samples(cid: int, db: DB, w: View, pid: Target):
    _circuit(db, w, pid, cid)
    rows = db.scalars(select(ProcessSample).where(ProcessSample.circuit_id == cid, ProcessSample.deleted.is_(False))
                      .order_by(ProcessSample.sampled_at.desc()).limit(500))
    return [dict({k: getattr(s, k) for k in SAMPLE}, id=s.id, source=s.source) for s in rows]


class Sample(BaseModel):
    kind: str = Field("lab", pattern="^(lab|balls)$")
    sampled_at: int = Field(gt=0, lt=2**40)  # UTC 秒
    result_at: int | None = Field(None, gt=0, lt=2**40)
    p80: float | None = Field(None, gt=0, le=10000, allow_inf_nan=False)
    f80: float | None = Field(None, gt=0, le=500000, allow_inf_nan=False)
    solids: float | None = Field(None, ge=0, le=100, allow_inf_nan=False)
    ore: str = Field("", max_length=100)
    balls_kg: float | None = Field(None, gt=0, le=1000000, allow_inf_nan=False)
    note: str = Field("", max_length=500)


class Samples(BaseModel):
    items: list[Sample] = Field(min_length=1, max_length=1000)
    source: str = Field("manual", pattern="^(manual|import)$")


@router.post("/{cid}/samples")
def add_samples(cid: int, body: Samples, db: DB, w: View, uid: Edit, pid: Target):
    begin_sqlite_write(db)
    _circuit(db, w, pid, cid, lock=True)
    have = set(db.execute(select(ProcessSample.kind, ProcessSample.sampled_at).where(
        ProcessSample.circuit_id == cid, ProcessSample.deleted.is_(False))).all())
    added = 0
    for item in body.items:
        empty = item.p80 is None and item.f80 is None and item.solids is None if item.kind == "lab" \
            else item.balls_kg is None
        if empty or item.sampled_at > time.time() + 300:
            raise HTTPException(422, "invalid process sample")
        if (item.kind, item.sampled_at) in have:  # 同一份表导两次不重复
            continue
        have.add((item.kind, item.sampled_at))
        db.add(ProcessSample(circuit_id=cid, source=body.source, created_by=uid, **item.model_dump()))
        added += 1
    if added:
        audit.log(db, user_id=uid, entity="process_circuit", entity_id=cid, action="update", field="process_samples",
                  new=dict(added=added, source=body.source), extra={"plant_id": pid})
    db.commit()
    return {"added": added, "skipped": len(body.items) - added}


@router.delete("/{cid}/samples/{sid}")
def remove_sample(cid: int, sid: int, db: DB, w: View, uid: Edit, pid: Target):
    begin_sqlite_write(db)
    _circuit(db, w, pid, cid)
    row = db.get(ProcessSample, sid, with_for_update=True)
    if row is None or row.circuit_id != cid or row.deleted:
        raise HTTPException(404)
    row.deleted = True  # 只打标记，留痕
    audit.log(db, user_id=uid, entity="process_circuit", entity_id=cid, action="update", field="process_samples",
              old={k: getattr(row, k) for k in SAMPLE}, extra={"plant_id": pid})
    db.commit()
    return {"ok": True}
