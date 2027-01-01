"""跨厂借调、移交。只在线办理，普通移交和出勤接口仍然禁止直接跨厂。"""

from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import app_settings, audit, collaboration as co, departments, permissions, task_service, translator
from ..db import begin_sqlite_write, get_db
from ..models import AppSetting, Collaboration, Department, Plant, Team, User, utcnow
from ..schemas import Lang
from ..security import get_current_user, require_company_admin
from .handover import perform_handover

router = APIRouter(prefix="/api/collaborations", tags=["collaborations"])


class Switch(BaseModel):
    enabled: bool


class Request(BaseModel):
    client_id: UUID
    to_plant_id: int
    lang: Lang | None = None
    note: str = Field(default="", max_length=5000)


class Handover(Request):
    task_ids: list[int] = Field(min_length=1, max_length=200)
    to_team_id: int


class Loan(Request):
    from_team_id: int
    to_department_id: int
    day: date
    shift_kind: Literal["day", "middle", "night"]
    count: int = Field(ge=1, le=100)


class Preview(BaseModel):
    worker_ids: list[int] = Field(default=[], max_length=100)


class Decision(Preview):
    action: Literal["approve", "reject", "withdraw"]
    status: Literal["pending", "approved"]
    revision: str | None = None
    confirmed: bool = False
    reply: str = Field(default="", max_length=5000)


def _blockers(db):
    q = select(Collaboration).where((Collaboration.status == "pending") | (
        (Collaboration.kind == "loan") & (Collaboration.status == "approved") & (Collaboration.ends_at > utcnow())))
    return [dict(id=c.id, kind=c.kind, status=c.status, from_plant_id=c.from_plant_id, to_plant_id=c.to_plant_id,
                 ends_at=task_service.aware(c.ends_at) if c.ends_at else None) for c in db.scalars(q.order_by(Collaboration.id))]


@router.get("/settings")
def settings(db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    return {"enabled": app_settings.collaboration_enabled(db), "blockers": _blockers(db)}


@router.put("/settings")
def set_settings(body: Switch, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    begin_sqlite_write(db)
    # 初次开启时还没有设置行，锁住必有的选矿厂。之后与办单共用设置行锁。
    db.scalar(select(Plant.id).where(Plant.code == "concentrator").with_for_update())
    current = app_settings.collaboration_enabled(db, lock=True)
    if body.enabled and not co.multiple(db):
        raise HTTPException(409, "two enabled plants required")
    if not body.enabled and (blockers := _blockers(db)):
        numbers = ", ".join(f"#{x['id']}" for x in blockers)
        raise HTTPException(409, f"pending collaborations or active loans: {numbers}")
    if current != body.enabled:
        db.merge(AppSetting(key=app_settings.COLLABORATION, value=body.enabled))
        audit.log(db, user_id=admin.id, action="update", entity="setting", entity_id=app_settings.COLLABORATION,
                  field="collaboration_enabled", old=current, new=body.enabled)
        db.commit()
    return settings(db, admin)


def _page(db, user, plant_id, *, lock=True):
    if not co.enabled(db, lock=lock):
        raise HTTPException(409, "cross-plant collaboration is disabled")
    w = permissions.who(db, user)
    pid = departments.page_plant(db, w, plant_id, write=True)
    permissions.require(db.get(Plant, pid).enabled and
                        (pid in (w.home_plant, w.acting_plant) or any(w.plant_ok(k, pid) for k in co.PERM.values())))
    return w, pid


def _item(c, received):
    data = {"id": c.id, "kind": c.kind, "from_plant_id": c.from_plant_id, "to_plant_id": c.to_plant_id,
            "from_department_id": c.from_department_id, "to_department_id": c.to_department_id,
            "from_team_id": c.from_team_id, "to_team_id": c.to_team_id, "task_id": c.task_id,
            "status": c.status, "note": c.note, "reply": c.reply, "created_by": c.created_by,
            "created_at": task_service.aware(c.created_at), "handled_by": c.handled_by,
            "handled_at": task_service.aware(c.handled_at) if c.handled_at else None,
            "can_withdraw": co.can_withdraw(c) and (not received or c.status == "approved")}
    if c.kind == "loan":
        data.update(c.snapshot)
    else:
        data["content"] = (c.outcome["accepted"] if c.outcome else c.snapshot)["content"]
    return data


@router.get("")
def listing(plant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w, pid = _page(db, user, plant_id, lock=False)
    sent = select(Collaboration).where(Collaboration.from_plant_id == pid, Collaboration.from_department_id.in_(
        select(Department.id).where(Department.plant_id == pid))).order_by(Collaboration.id.desc())
    teams = [i for i in db.scalars(select(Team.id).join(Department).where(
        Department.plant_id == pid, Department.is_active).order_by(Team.id)) if co.can_send(w, "loan", pid, i)]
    targets = db.execute(select(Department.id, Department.plant_id).join(Plant).where(
        Plant.enabled, Plant.id != pid, Department.is_active).order_by(Department.sort_order, Department.id)) if teams else []
    outgoing = [_item(c, False) for c in db.scalars(sent) if co.sender(w, c)]
    incoming = [_item(c, True) for c in co.inbox(db, w, pid)]
    # 先按双方权限筛单，再只补这些单上的姓名和班组名称。
    items = outgoing + incoming
    user_ids = {i for r in items for i in (r["created_by"], r["handled_by"]) if i is not None}
    user_names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids))).all()) if items else {}
    for r in items:
        r["created_by_name"] = user_names[r["created_by"]]
        r["handled_by_name"] = user_names.get(r["handled_by"])
    ids = {i for r in items for i in (r["from_team_id"], r["to_team_id"]) if i}
    names = {t.id: dict(name_zh=t.name_zh, name_sr=t.name_sr, name_en=t.name_en)
             for t in db.scalars(select(Team).where(Team.id.in_(ids)))}
    return {"sent": outgoing, "received": incoming, "team_names": names,
            "teams": teams, "targets": [dict(id=i, plant_id=p) for i, p in targets]}


def _new(db, user, pid, body, team, dept, snapshot, *, task=None, end=None):
    if (pid == body.to_plant_id or not co.active(db, pid, team.department_id, team.id)
            or not co.active(db, body.to_plant_id, dept)):
        raise HTTPException(409, "record changed by others")
    key = str(body.client_id) + (f":{task.id}" if task else "")
    lang = body.lang or user.lang
    note = translator.to_latin(body.note.strip()) if lang == "sr" else body.note.strip()
    old = db.scalar(select(Collaboration).where(Collaboration.created_by == user.id, Collaboration.request_key == key))
    if old:
        if old.from_plant_id != pid or (old.from_team_id, old.to_plant_id, old.to_department_id, old.to_team_id) != (
                team.id, body.to_plant_id, dept, body.to_team_id if task else None):
            raise HTTPException(409, "client_id already used")
        if old.note != note or (not task and old.snapshot != snapshot):
            raise HTTPException(409, "client_id already used")
        return _item(old, False)
    if task and db.scalar(select(Collaboration.id).where(
            Collaboration.task_id == task.id, Collaboration.status == "pending")):
        raise HTTPException(409, "handover already pending")
    c = Collaboration(request_key=key, kind="handover" if task else "loan", from_plant_id=pid,
                      to_plant_id=body.to_plant_id, from_department_id=team.department_id, to_department_id=dept,
                      from_team_id=team.id, to_team_id=body.to_team_id if task else None, task_id=task.id if task else None,
                      snapshot=snapshot, note=note, lang=lang, created_by=user.id, ends_at=end)
    co.record(db, c, user, "pending")
    return _item(c, False)


@router.post("/handover")
def handover(body: Handover, plant_id: int | None = None, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    w, pid = _page(db, user, plant_id)
    target = db.get(Team, body.to_team_id)
    if not target:
        raise HTTPException(400, "team not found")
    out = []
    for tid in sorted(set(body.task_ids)):
        task = task_service.get_task_or_404(db, tid, lock=True)
        permissions.require(task.plant_id == pid and co.can_send(w, "handover", pid, task.team_id)
                            and task_service.visible(w, task), "not your team's task")
        if not task_service.task_perms(w, task)["handover"]:
            raise HTTPException(409, "this task cannot be handed over")
        out.append(_new(db, user, pid, body, db.get(Team, task.team_id), target.department_id,
                        co.task_snapshot(db, task), task=task))
    db.commit()
    return out


@router.post("/loan")
def loan(body: Loan, plant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w, pid = _page(db, user, plant_id)
    team = db.get(Team, body.from_team_id)
    permissions.require(team is not None and co.can_send(w, "loan", pid, team.id), "not your team")
    if not body.note.strip():
        raise HTTPException(400, "reason required")
    end = co.shift_end(db, team.id, body.day, body.shift_kind)
    if end <= utcnow():
        raise HTTPException(409, "collaboration expired")
    snapshot = dict(day=body.day.isoformat(), shift_kind=body.shift_kind, count=body.count)
    out = _new(db, user, pid, body, team, body.to_department_id, snapshot, end=end)
    db.commit()
    return out


def _locked(db, user, plant_id, cid, *, withdraw=False):
    w, pid = _page(db, user, plant_id)
    c = db.get(Collaboration, cid, with_for_update=True, populate_existing=True)
    if c is not None:
        if pid == c.to_plant_id and co.receiver(w, c) and db.get(Department, c.to_department_id).plant_id == pid:
            if not withdraw or (c.kind == "loan" and c.status == "approved"):
                return c
        if withdraw and pid == c.from_plant_id and co.sender(w, c) and db.get(Department, c.from_department_id).plant_id == pid:
            return c
    raise HTTPException(404)


@router.post("/{cid}/preview")
def preview(cid: int, body: Preview, plant_id: int | None = None,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = _locked(db, user, plant_id, cid)
    if c.status != "pending":
        raise HTTPException(409, "record changed by others")
    task = co.check_source(db, c, user)
    if task:
        snap = co.task_snapshot(db, task)
        out = {"revision": co.revision(c, user, snap), "changed": snap != c.snapshot,
               "content": snap["content"], "leftover": snap["leftover"], "status": snap["status"], "kind": snap["kind"],
               "day": snap["day"], "shift_kind": snap["shift_kind"], "attachments": len(snap["attachments"]),
               "devices": co.devices(db, c, snap, user)}
    else:
        out, _, _ = co.loan_preview(db, c, user, body.worker_ids)
    db.commit()
    return out


@router.post("/{cid}/decide")
def decide(cid: int, body: Decision, plant_id: int | None = None,
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = _locked(db, user, plant_id, cid, withdraw=body.action == "withdraw")
    if body.status != c.status or (c.status != "pending" and body.action != "withdraw"):
        raise HTTPException(409, "record changed by others")
    reply = (translator.to_latin(body.reply) if user.lang == "sr" else body.reply).strip() or None
    if body.action == "withdraw":
        if not co.can_withdraw(c):
            raise HTTPException(409, "record changed by others")
        if c.status == "approved":
            co.restore(db, c, user)
        co.record(db, c, user, "withdrawn", reply)
    elif body.action == "reject":
        co.record(db, c, user, "rejected", reply)
    else:
        task = co.check_source(db, c, user)
        if task:
            snap = co.task_snapshot(db, task)
            if body.revision != co.revision(c, user, snap) or (snap != c.snapshot and not body.confirmed):
                raise HTTPException(409, "review the latest collaboration details")
            co.devices(db, c, snap, user)
            co.record(db, c, user, "approved", reply)
            new, = perform_handover(db, [task], c.to_team_id, c.note or None, c.lang, user.id, collaboration=c)
            c.outcome = {"accepted": snap, "task_id": new.id}
        else:
            co.approve_loan(db, c, user, body.worker_ids, body.revision, body.confirmed)
            co.record(db, c, user, "approved", reply)
    db.commit()
    return _item(c, plant_id == c.to_plant_id)
