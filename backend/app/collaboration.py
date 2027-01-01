"""协作单的双方授权、内容版本和状态。业务变更与处理记录在同一事务里提交。"""

import hmac
import json
from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select

from . import app_settings, attendance_service, audit, permissions, task_equipment, task_service
from .config import get_settings
from .db import begin_sqlite_write
from .models import (
    Attendance, Collaboration, CollaborationEquipment, Department, Equipment, Plant, Task, Team, User, Worker, utcnow,
)
from .schedule_service import load_schedule
from .task_service import aware, to_utc

PERM = {"loan": "attendance.edit", "handover": "task.handover"}


def enabled(db, *, lock=False):
    if lock:
        begin_sqlite_write(db)
    return app_settings.collaboration_enabled(db, lock=lock) and multiple(db)


def multiple(db):
    return db.scalar(select(Plant.id).where(Plant.enabled).offset(1).limit(1)) is not None


def active(db, plant, dept, team=None):
    unit = db.get(Department, dept)
    return (unit and unit.plant_id == plant and unit.is_active and db.get(Plant, plant).enabled
            and (team is None or db.get(Team, team).department_id == dept))


def can_send(w, kind, plant, team):
    key = PERM[kind]
    return (w.plant_ok(key, plant) or plant in (w.home_plant, w.acting_plant)) and w.team_ok(key, team)


def receiver(w, c):
    return w.user.id != c.created_by and w.dept_ok(PERM[c.kind], c.to_department_id)


def sender(w, c):
    return (w.dept_ok(PERM[c.kind], c.from_department_id)
            or (w.user.id == c.created_by and can_send(w, c.kind, c.from_plant_id, c.from_team_id)))


def can_withdraw(c):
    return c.status == "pending" or (c.status == "approved" and c.kind == "loan" and aware(c.ends_at) > utcnow())


def inbox(db, w, plant, *, count=False):
    """只按收单单位的权限，临时顶班、参与任务都不算。调厂后的单位不继承原厂记录。"""
    units = list(db.scalars(select(Department.id).where(Department.plant_id == plant)))
    allowed = [(Collaboration.kind == kind) & Collaboration.to_department_id.in_(
        [d for d in units if w.dept_ok(key, d)]) for kind, key in PERM.items()]
    q = select(func.count(Collaboration.id) if count else Collaboration).where(
        Collaboration.to_plant_id == plant, Collaboration.created_by != w.user.id, or_(*allowed))
    if count:
        return db.scalar(q.where(Collaboration.status == "pending"))
    return db.scalars(q.order_by(Collaboration.id.desc()))


def summary(db, w, dept):
    """随首页已有的刷新返回。没有可用入口时不改变原响应。"""
    if dept is None or not enabled(db):
        return None
    unit = db.get(Department, dept)
    if not unit or not unit.is_active or not db.get(Plant, unit.plant_id).enabled:
        return None
    pid = unit.plant_id
    receives = any(w.dept_ok(key, dept) for key in PERM.values())
    if not receives and not any(can_send(w, k, pid, t) for k in PERM for t in w.group or ()):
        return None
    return {"plant_id": pid, "pending": inbox(db, w, pid, count=True) if receives else 0}


def record(db, c, user, status, reply=None):
    old = c.status
    if old is None:
        c.status = status
        db.add(c)
        db.flush()
    else:
        c.status, c.handled_by, c.handled_at, c.reply = status, user.id, utcnow(), reply
    audit.log(db, user_id=user.id, entity="collaboration", entity_id=c.id, action="create" if old is None else "update",
              field="status", old=old, new=status, extra={"kind": c.kind, "from_plant_id": c.from_plant_id,
              "to_plant_id": c.to_plant_id, "task_id": c.task_id, "reply": reply})


def expire(db, c, user):
    record(db, c, user, "expired")
    db.commit()
    raise HTTPException(409, "collaboration expired")


def check_source(db, c, user):
    """按发起时的单位重新算代管和角色。不得沿用接收人的单位头或发起时的权限。"""
    task = task_service.get_task_or_404(db, c.task_id, lock=True) if c.kind == "handover" else None
    author = db.get(User, c.created_by, populate_existing=True)
    if not (author and author.is_active and not author.must_change_password
            and (not author.worker_id or db.get(Worker, author.worker_id).is_active)
            and active(db, c.from_plant_id, c.from_department_id, c.from_team_id)
            and active(db, c.to_plant_id, c.to_department_id, c.to_team_id)):
        expire(db, c, user)
    author.acting_header = str(c.from_department_id)
    w = permissions.who(db, author)
    if not can_send(w, c.kind, c.from_plant_id, c.from_team_id):
        expire(db, c, user)
    if task:
        if (task.team_id != c.from_team_id or task.plant_id != c.from_plant_id or not task_service.visible(w, task)
                or not task_service.task_perms(w, task)["handover"]):
            expire(db, c, user)
        return task
    end = shift_end(db, c.from_team_id, date.fromisoformat(c.snapshot["day"]), c.snapshot["shift_kind"])
    if end <= utcnow():
        expire(db, c, user)
    c.ends_at = end


def revision(c, user, data):
    # 预览凭据绑定单号、接收人和实际内容。审批时重新读取，不能只信页面的“已核对”。
    raw = json.dumps([c.id, user.id, data], sort_keys=True).encode()
    return hmac.digest(get_settings().secret_key.encode(), raw, "sha256").hex()


def task_snapshot(db, task):
    devices = task_equipment.snapshot(task_equipment.rows(db, [task])[task.id])
    if not devices and task.equipment_id:
        devices.append({"equipment_id": task.equipment_id})
    return {"content": {l: getattr(task, f"content_{l}") for l in task_service.LANGS},
            "leftover": {l: getattr(task, f"leftover_{l}") for l in task_service.LANGS},
            "kind": task.kind or "other", "day": task.shift_date.isoformat(), "shift_kind": task.shift_kind,
            "status": task.status, "devices": devices, "attachments": sorted(a.id for a in task.attachments)}


def devices(db, c, snapshot, user):
    # 不转授上一次移交借来的资料，也不把设备所属单位的其余资料一起开放。
    ids = [d["equipment_id"] for d in snapshot["devices"]]
    rows = db.scalars(select(Equipment).where(Equipment.id.in_(ids), Equipment.plant_id == c.from_plant_id))
    equipment = {e.id: e for e in rows}
    scope = CollaborationEquipment.collaboration_id == c.id
    previous = set(db.scalars(select(CollaborationEquipment.equipment_id).where(scope)))
    if previous != set(equipment):
        db.execute(delete(CollaborationEquipment).where(scope))
        db.add_all(CollaborationEquipment(collaboration_id=c.id, equipment_id=i) for i in equipment)
        audit.log(db, user_id=user.id, entity="collaboration", entity_id=c.id, action="update",
                  field="equipment_ids", old=sorted(previous), new=sorted(equipment))
    return [{"id": e.id, "code": e.code, "name": {l: getattr(e, f"name_{l}") for l in task_service.LANGS},
             "result": d.get("result"), "fault_category": d.get("fault_category")}
            for d in snapshot["devices"] if (e := equipment.get(d["equipment_id"]))]


def shift_end(db, team, day, kind):
    return to_utc(load_schedule(db).for_team(team).shift_window(day, kind)[1])


def _exception(a):
    if not a:
        return None
    return {key: getattr(a, key) for key in (
        "id", "status", "team_id", "shift_kind", "hours", "code", "note", "source", "updated_by", "collaboration_id"
    )} | {"updated_at": aware(a.updated_at).isoformat()}


def loan_rows(db, ids, day):
    attendance_service.lock_workers(db, ids)
    return {a.worker_id: a for a in db.scalars(select(Attendance).where(
        Attendance.worker_id.in_(ids), Attendance.day == day).with_for_update().execution_options(populate_existing=True))}


def loan_preview(db, c, user, ids):
    day = date.fromisoformat(c.snapshot["day"])
    rows = loan_rows(db, ids, day) if ids else {}
    pool = list(db.scalars(select(Worker).where(Worker.department_id == c.to_department_id,
                Worker.is_active).order_by(Worker.name, Worker.id).execution_options(populate_existing=True)))
    workers = [w for w in pool if w.id in ids]
    if len(workers) != len(ids) or len(ids) > c.snapshot["count"]:
        raise HTTPException(400, "check the selected workers")
    eff = attendance_service.effective(db, workers, day, day)
    conflicts, before = [], {}
    for w in workers:
        a, cell = rows.get(w.id), eff[w.id][day]
        before[str(w.id)] = _exception(a)
        if a or cell.status == "present":
            conflicts.append({"id": w.id, "status": cell.status, "shift_kind": cell.shift_kind,
                              "source": cell.source, "hours": cell.hours, "team_id": cell.team_id,
                              "note": cell.note, "code": cell.code,
                              "blocked": bool(a and a.collaboration_id)})
    data = {"before": before, "conflicts": conflicts, "end": aware(c.ends_at).isoformat(),
            "selected": [(w.id, w.name, w.team_id) for w in workers]}
    return {"workers": [{"id": w.id, "name": w.name, "team_id": w.team_id} for w in pool],
            "conflicts": conflicts, "revision": revision(c, user, data)}, rows, before


def _log_attendance(db, c, user, wid, day, old, new):
    audit.log(db, user_id=user.id, entity="attendance", entity_id=f"{wid}:{day}",
              action="create" if old is None else "delete" if new is None else "update",
              old=old, new=new, extra={"collaboration_id": c.id, "from_plant_id": c.from_plant_id,
                                      "to_plant_id": c.to_plant_id})


def approve_loan(db, c, user, ids, version, confirmed):
    preview, rows, before = loan_preview(db, c, user, ids)
    if len(ids) != c.snapshot["count"]:
        raise HTTPException(400, "check the selected workers")
    if any(x["blocked"] for x in preview["conflicts"]):
        raise HTTPException(409, "withdraw the loan before changing attendance")
    if version != preview["revision"] or (preview["conflicts"] and not confirmed):
        raise HTTPException(409, "review the latest collaboration details")
    day = date.fromisoformat(c.snapshot["day"])
    for wid in ids:
        if wid not in rows:
            rows[wid] = Attendance(worker_id=wid, day=day)
            db.add(rows[wid])
        a = rows[wid]
        a.status, a.source, a.note, a.hours, a.code = "present", "loan", "", None, None
        a.team_id, a.shift_kind, a.collaboration_id = c.from_team_id, c.snapshot["shift_kind"], c.id
        a.updated_by, a.updated_at = user.id, utcnow()
    db.flush()
    after = {str(wid): _exception(rows[wid]) for wid in ids}
    for wid in ids:
        _log_attendance(db, c, user, wid, day, before[str(wid)], after[str(wid)])
    c.outcome = {"before": before, "after": after}


def restore(db, c, user):
    day = date.fromisoformat(c.snapshot["day"])
    ids = [int(i) for i in c.outcome["after"]]
    rows = loan_rows(db, ids, day)
    if {str(i): _exception(rows.get(i)) for i in ids} != c.outcome["after"]:
        raise HTTPException(409, "loan attendance changed, cannot restore")
    for wid in ids:
        a, before = rows[wid], c.outcome["before"][str(wid)]
        _log_attendance(db, c, user, wid, day, _exception(a), before)
        if not before:
            db.delete(a)
        else:
            for key, value in before.items():
                setattr(a, key, datetime.fromisoformat(value) if key == "updated_at" else value)
