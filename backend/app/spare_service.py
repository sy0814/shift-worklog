"""Stock ledger and reservation workflow. Helpers share the caller's transaction."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import delete, func, select, update, or_
from sqlalchemy.orm import Session
from . import audit, equipment_access, permissions, task_service
from .db import begin_sqlite_write
from .models import (Department, Equipment, SpareCodeHistory, SpareEquipment, SpareMerge, SparePart,
                     SpareBalance, SpareUsage, SpareMovement, Task, User, Worker, utcnow)
from .schemas import Trilingual

D = Decimal
LANGS = ("zh", "sr", "en")
UNITS = ("piece", "set", "device", "m", "kg", "l")
# 只能是整数的单位：个、套、台（用户 2026-12-10 加了「台」）
INTEGER_UNITS = ("piece", "set", "device")


def require(who, perm, dept):
    permissions.require(who.dept_ok(perm, dept))


def current_catalog():
    return ~SparePart.id.in_(select(SpareMerge.source_id))


def lock_catalog(db, dept):
    """空编码也需要保护。按车间串行修改编码，先锁车间再锁备件，和合并、资料导入同序。"""
    begin_sqlite_write(db)
    return db.scalar(select(Department.plant_id).where(Department.id == dept).with_for_update(key_share=True))


def lock_stock(db, dept):
    """库存操作（入库、盘点、移库、申请、确认、取消、退回、冲正）锁备件、申请、流水之前先调用。
    只和自检、合并的 FOR UPDATE 互斥：它们占着车间时先等，不能先占住备件（会互相等），也不能在它们读到一半时提交。
    库存操作之间、和 lock_catalog 之间不互相挡。"""
    begin_sqlite_write(db)
    db.scalar(select(Department.id).where(Department.id == dept).with_for_update(read=True, key_share=True))


def alias_matches(pattern, *, literal=False):
    def matches(column):
        return column.icontains(pattern, autoescape=True) if literal else column.ilike(pattern)

    # 互换、连环换码后仍被占用的编码只认当前持有人，不让旧别名指向另一条备件。
    h = SpareCodeHistory
    owner = SparePart.__table__.alias()
    occupied = select(1).where(owner.c.department_id == h.department_id, owner.c.code == h.old_code).exists()
    return or_(SparePart.id.in_(select(SpareMerge.target_id).where(matches(SpareMerge.source_code))),
               SparePart.id.in_(select(h.spare_id).where(matches(h.old_code), ~occupied)))


def previous_owners(db, dept, codes=None):
    """同一旧编码可能被换下多次，取最后一次的备件和它现在的编码。调用方先核对现码、合并编码。"""
    h = SpareCodeHistory
    query = (select(h.old_code, h.spare_id, SparePart.code).join(SparePart, SparePart.id == h.spare_id)
             .where(h.department_id == dept, SparePart.department_id == dept))
    if codes is not None:
        query = query.where(h.old_code.in_(codes))
    owners = {}
    for old, ident, code in db.execute(query.order_by(h.changed_at.desc(), h.id.desc())):
        owners.setdefault(old, (ident, code))
    return owners


def previous_codes(db, parts):
    h = SpareCodeHistory
    result = {p.id: {} for p in parts}
    if result:
        query = (select(h.spare_id, h.old_code).where(h.spare_id.in_(result.keys()))
                 .order_by(h.changed_at.desc(), h.id.desc()))
        for ident, code in db.execute(query):
            result[ident][code] = None
    return {p.id: [code for code in result[p.id] if code != p.code] for p in parts}


def remember_code(db, part, user, batch_id):
    db.add(SpareCodeHistory(spare_id=part.id, department_id=part.department_id, old_code=part.code,
                            user_id=user.id, batch_id=batch_id))


def get_part(db, part_id, dept, lock=False):
    q = select(SparePart).where(SparePart.id == part_id, SparePart.department_id == dept)
    part = db.scalar(q.with_for_update() if lock else q)
    if part is None:
        raise HTTPException(404)
    if db.get(SpareMerge, part.id):
        raise HTTPException(409, "spare already merged")
    return part


def validate_quantity(part, qty, allow_zero=False):
    try:
        value = D(str(qty))
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(400, "spare quantity invalid") from None
    if not value.is_finite() or value < 0 or (value == 0 and not allow_zero) or value > D("999999999999.999"):
        raise HTTPException(400, "spare quantity invalid")
    if value != value.quantize(D("0.001")) or (part.unit in INTEGER_UNITS and value != value.to_integral_value()):
        raise HTTPException(400, "spare quantity invalid")
    return value


def get_balance(db, part, location, create=True):
    location = (location or "未分配").strip()
    if not location or len(location) > 120:
        raise HTTPException(400, "spare location invalid")
    balance = db.scalar(select(SpareBalance).where(SpareBalance.spare_id == part.id, SpareBalance.location == location))
    if balance is None and create:
        balance = SpareBalance(spare_id=part.id, location=location, quantity=0, reserved_qty=0, version=0, initialized=False)
        db.add(balance)
        db.flush()
    return balance


def owned_balance(db, part, balance_id):
    balance = db.get(SpareBalance, balance_id)
    if balance is None or balance.spare_id != part.id:
        raise HTTPException(400, "spare balance invalid")
    return balance


def change_balance(db, balance, delta, reserved_delta=0, expected_version=None):
    delta, reserved_delta = D(str(delta)), D(str(reserved_delta))
    version = balance.version
    if expected_version is not None and version != expected_version:
        raise HTTPException(409, "spare stock changed")
    before = D(str(balance.quantity))
    reserved = D(str(balance.reserved_qty))
    if before + delta < reserved + reserved_delta or reserved + reserved_delta < 0 or before + delta < 0:
        raise HTTPException(409, "spare stock insufficient")
    new_quantity = func.round(SpareBalance.quantity + delta, 3)
    new_reserved = func.round(SpareBalance.reserved_qty + reserved_delta, 3)
    result = db.execute(update(SpareBalance).where(
        SpareBalance.id == balance.id, SpareBalance.version == version,
        new_quantity >= 0,
        new_reserved >= 0,
        new_quantity >= new_reserved,
    ).values(quantity=new_quantity, reserved_qty=new_reserved,
             version=SpareBalance.version + 1).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise HTTPException(409, "spare stock changed")
    db.expire(balance)
    db.refresh(balance)
    return before, D(str(balance.quantity))


def record_movement(db, user, part, balance, client_id, kind, delta, before, after, note="", *,
                    group_id=None, usage=None, source_movement_id=None):
    row = SpareMovement(client_id=client_id, group_id=group_id or client_id, department_id=part.department_id,
        spare_id=part.id, balance_id=balance.id, kind=kind, quantity=delta, before_qty=before, after_qty=after,
        usage_id=usage.id if usage else None, task_id=usage.task_id if usage else None,
        equipment_id=usage.equipment_id if usage else None, worker_id=usage.worker_id if usage else None,
        user_id=user.id, at=utcnow(), note=note or "", source_movement_id=source_movement_id)
    db.add(row)
    db.flush()
    audit.log(db, user_id=user.id, action="create", entity="spare_movement", entity_id=row.id,
        new={"spare_id": part.id, "location": balance.location, "kind": kind,
             "quantity": str(delta), "before": str(before), "after": str(after), "usage_id": row.usage_id, "note": note})
    return row


def _prior(db, key, part=None):
    row = db.scalar(select(SpareMovement).where(SpareMovement.client_id == key))
    if row and part is not None and row.spare_id != part.id:
        raise HTTPException(409, "spare operation key reused")
    return row


def receive(db, user, part, client_id, location, quantity, note="", initial=False):
    qty = validate_quantity(part, quantity, allow_zero=initial)
    key = ("initial:" if initial else "receive:") + str(client_id)
    prior = _prior(db, key, part)
    if prior:
        if D(str(prior.quantity)) != qty or db.get(SpareBalance, prior.balance_id).location != (location or "未分配").strip():
            raise HTTPException(409, "spare operation key reused")
        return prior
    balance = get_balance(db, part, location)
    if initial and (balance.initialized or balance.quantity or balance.reserved_qty or db.scalar(
            select(SpareMovement.id).where(SpareMovement.balance_id == balance.id).limit(1))):
        raise HTTPException(409, "spare stock already initialized")
    before, after = change_balance(db, balance, qty)
    balance.initialized = True
    return record_movement(db, user, part, balance, key, "initial" if initial else "in", qty, before, after, note)


def count_stock(db, user, part, client_id, balance_id, quantity, expected_version, note):
    if not (note or "").strip():
        raise HTTPException(400, "spare reason required")
    actual = validate_quantity(part, quantity, allow_zero=True)
    key = "count:" + str(client_id)
    prior = _prior(db, key, part)
    if prior:
        if prior.balance_id != balance_id or D(str(prior.after_qty)) != actual:
            raise HTTPException(409, "spare operation key reused")
        return prior
    balance = owned_balance(db, part, balance_id)
    delta = actual - D(str(balance.quantity))
    before, after = change_balance(db, balance, delta, expected_version=expected_version)
    balance.initialized = True
    return record_movement(db, user, part, balance, key, "count", delta, before, after, note.strip())


def transfer(db, user, part, client_id, from_balance_id, location, quantity, note=""):
    qty = validate_quantity(part, quantity)
    group = "transfer:" + str(client_id)
    prior = _prior(db, group + ":out", part)
    if prior:
        incoming = _prior(db, group + ":in", part)
        if (prior.balance_id != from_balance_id or -D(str(prior.quantity)) != qty or not incoming or
                db.get(SpareBalance, incoming.balance_id).location != location.strip()):
            raise HTTPException(409, "spare operation key reused")
        return prior
    source = owned_balance(db, part, from_balance_id)
    target = get_balance(db, part, location)
    if source.id == target.id:
        raise HTTPException(400, "spare same location")
    # Consistent row lock order, with compare-and-update on SQLite as well.
    db.execute(select(SpareBalance.id).where(SpareBalance.id.in_([source.id, target.id])).order_by(SpareBalance.id).with_for_update()).all()
    before, after = change_balance(db, source, -qty)
    out = record_movement(db, user, part, source, group + ":out", "transfer_out", -qty, before, after, note, group_id=group)
    before, after = change_balance(db, target, qty)
    target.initialized = True
    record_movement(db, user, part, target, group + ":in", "transfer_in", qty, before, after, note, group_id=group)
    return out


def snapshot(part):
    """操作记录里存的备件资料；撤销和「旧值 → 新值」都按它比较（app/change_undo.py）。"""
    return {"code": part.code, "model": part.model, "unit": part.unit,
            "technical_parameters": part.technical_parameters, "manufacturer": part.manufacturer,
            "order_number": part.order_number, "name": tri(part, "name"),
            "source_lang": part.source_lang, "note": tri(part, "note"), "minimum_qty": str(part.minimum_qty),
            "is_active": part.is_active, "equipment_ids": [e.id for e in part.equipment], "no_part_note": part.no_part_note}


def check_code(db, dept, code, part):
    if part.id and part.code == code:
        return  # 换码后，现码优先于其他备件的历史记录
    with db.no_autoflush:
        exists = db.scalar(select(SparePart.id).where(SparePart.department_id == dept, SparePart.code == code,
                                                    SparePart.id != (part.id or 0)))
        previous = previous_owners(db, dept, [code]).get(code)
    if exists or (previous and previous[0] != part.id):
        raise HTTPException(409, "spare code already exists")


def check_unit(db, part):
    if (db.scalar(select(SpareMovement.id).where(SpareMovement.spare_id == part.id).limit(1)) or db.scalar(
            select(SpareUsage.id).where(SpareUsage.spare_id == part.id).limit(1))):
        raise HTTPException(409, "spare unit already used")


def check_minimum(part):
    """单位和最低库存要配得上：改了其中一个（包括撤销），按改完的两个一起核对。"""
    if part.unit in INTEGER_UNITS and D(str(part.minimum_qty)) % 1:
        raise HTTPException(409, "spare minimum does not fit unit")


def save_part(db, user, dept, data, part=None, change=None, *, who=None):
    """change：这次保存的编号，记进操作记录，之后按它撤销（app/change_undo.py）。"""
    data = dict(data)
    creating = part is None
    if creating:
        code = (data.get("code") or "").strip() or "SP-" + uuid4().hex[:12].upper()
        part = SparePart(department_id=dept, code=code, created_by=user.id, updated_by=user.id,
                         created_at=utcnow(), updated_at=utcnow())
        db.add(part)
    old = {} if creating else snapshot(part)
    dropped = []
    code = (data.get("code") or part.code).strip()
    if not code or len(code) > 80:
        raise HTTPException(400, "spare code invalid")
    check_code(db, dept, code, part)
    if "unit" in data and data["unit"] != part.unit and not creating:
        check_unit(db, part)
    for field in ("model", "technical_parameters", "manufacturer", "order_number", "unit", "is_active"):
        if field in data and data[field] is not None:
            setattr(part, field, data[field])
    if not creating and code != part.code:
        remember_code(db, part, user, change or uuid4().hex)
    part.code = code
    part.unit = part.unit or "piece"
    if part.unit not in UNITS:
        raise HTTPException(400, "spare unit invalid")
    if "minimum_qty" in data:
        part.minimum_qty = validate_quantity(part, data["minimum_qty"], allow_zero=True)
    elif creating:
        part.minimum_qty = 0
    elif part.unit != old["unit"]:
        check_minimum(part)
    part.source_lang = data.get("lang") or part.source_lang or "zh"
    for field in ("name", "note"):
        if field in data and data[field] is not None:
            values = data[field]
            if hasattr(values, "model_dump"):
                values = values.model_dump()
            values = {l: (values.get(l) or "").strip() for l in LANGS}
            if field == "name" and not any(values.values()):
                raise HTTPException(400, "spare name required")
            for l in LANGS:
                setattr(part, field + "_" + l, values[l] or None)
    if "equipment_ids" in data:
        who = who or permissions.who(db, user)
        hidden = equipment_access.hidden_ids(db, who, old.get("equipment_ids", []))
        ids = set(data["equipment_ids"] or []) - hidden
        machines = list(db.scalars(select(Equipment).where(
            Equipment.id.in_(ids), (Equipment.department_id == dept) | Equipment.company_shared,
            Equipment.is_active.is_(True),
            equipment_access.visible(who))))
        if len(machines) != len(ids):
            raise HTTPException(400, "spare equipment invalid")
        part.equipment = [e for e in part.equipment if e.id in hidden] + machines
        if data.get("drop_missing_equipment") and not creating:
            gone = (SpareEquipment.spare_id == part.id, ~SpareEquipment.equipment_id.in_(select(Equipment.id)))
            dropped = list(db.scalars(select(SpareEquipment.equipment_id).where(*gone)))
            db.execute(delete(SpareEquipment).where(*gone))
    if "no_part_note" in data:
        part.no_part_note = (data["no_part_note"] or "").strip() or None
    part.updated_by, part.updated_at = user.id, utcnow()
    db.flush()
    audit.log(db, user_id=user.id, action="create" if creating else "update", entity="spare_part", entity_id=part.id,
              old=old or None, new=snapshot(part),
              extra={"change": change, **({"dropped_missing": dropped} if dropped else {})} if change else None)
    return part


def equipment_links(db, parts, who):
    """备件的适用设备，逐台写明现在的情况：{备件 id: [设备]}。usable = 保存备件时后端接受（本车间在用）。"""
    linked = db.execute(select(SpareEquipment.spare_id, SpareEquipment.equipment_id)
                        .where(SpareEquipment.spare_id.in_([p.id for p in parts]))).all()
    machines = {e.id: e for e in db.scalars(select(Equipment).where(
        Equipment.id.in_({eid for _, eid in linked}), equipment_access.visible(who)))}
    hidden = equipment_access.hidden_ids(db, who, (eid for _, eid in linked))
    departments, out = {p.id: p.department_id for p in parts}, {p.id: [] for p in parts}
    for spare_id, eid in linked:
        machine = machines.get(eid)
        if machine is None:
            if eid in hidden:
                continue  # 别的厂的设备：不发给他，也不当成可以清理的失效关联
            out[spare_id].append({"id": eid, "code": None, "name": None, "area": None, "source_lang": None,
                                  "states": ["missing"], "usable": False})
            continue
        states = [] if machine.is_active else ["inactive"]
        if machine.department_id is None and not machine.company_shared:
            states.append("shared")
        elif machine.department_id != departments[spare_id] and not machine.company_shared:
            states.append("other_department")
        out[spare_id].append({"id": eid, "code": machine.code, "name": tri(machine, "name"), "area": tri(machine, "area"),
                              "source_lang": machine.source_lang, "states": states or ["active"], "usable": not states})
    return {spare_id: sorted(rows, key=lambda e: (e["usable"], e["code"] or "")) for spare_id, rows in out.items()}


def unlink(db, user, part, note, who):
    """「取消关联并备注」（用户 2026-12-15：设备取消了、备件还在）：去掉停用 / 别的车间 / 不存在的适用设备，
    记下原因；以后自检不再报「找不到对应的设备部件」和「适用设备包含停用……」。"""
    from .models import SpareIssue
    note = note.strip()
    if not note:
        raise HTTPException(400, "note required")
    links = list(db.scalars(select(SpareEquipment).where(SpareEquipment.spare_id == part.id)))
    machines = {e.id: e for e in db.scalars(select(Equipment).where(Equipment.id.in_([l.equipment_id for l in links])))}
    removed = [l.equipment_id for l in links if l.equipment_id not in machines
               or not machines[l.equipment_id].is_active or (machines[l.equipment_id].department_id != part.department_id
                   and not machines[l.equipment_id].company_shared)]
    if equipment_access.hidden_ids(db, who, removed):
        raise HTTPException(409, "record changed by others")
    old = {"equipment_ids": sorted(l.equipment_id for l in links), "no_part_note": part.no_part_note}
    for link in links:
        if link.equipment_id in removed:
            db.delete(link)
    part.no_part_note = note
    part.updated_by, part.updated_at = user.id, utcnow()
    db.flush()
    db.expire(part, ["equipment"])
    audit.log(db, user_id=user.id, action="unlink_equipment", entity="spare_part", entity_id=part.id, old=old,
              new={"equipment_ids": sorted(set(old["equipment_ids"]) - set(removed)), "removed": sorted(removed),
                   "no_part_note": note})
    # 这个备件「对不上设备部件」的自检问题，备注写上原因并关掉
    for row in db.scalars(select(SpareIssue).where(
            SpareIssue.department_id == part.department_id, SpareIssue.spare_id == part.id, SpareIssue.status == "open",
            SpareIssue.origin == "self_check",
            SpareIssue.source_key.in_([f"check:spares:part:{part.id}:{c}" for c in ("no_part", "equipment_mapping")]))):
        text = (row.note + "\n" if row.note else "") + note
        audit.log_changes(db, row, {"note": text, "status": "resolved", "resolved_by": user.id, "resolved_at": utcnow(),
                                    "ack_signature": None}, user_id=user.id, entity="spare_issue", entity_id=row.id)
        row.updated_by, row.updated_at = user.id, utcnow()
    return removed


def check_equipment(db, equipment_id, dept, who):
    if equipment_id is None:
        return None
    equipment = db.get(Equipment, equipment_id)
    if equipment is None or (equipment.department_id != dept and not equipment.company_shared) or not equipment.is_active:
        raise HTTPException(400, "spare equipment invalid")
    equipment_access.require_visible(db, who, equipment_id)
    return equipment


def request_usage(db, user, dept, body):
    who = permissions.who(db, user)
    permissions.require(who.has("spare.request"))
    lock_stock(db, dept)
    part = get_part(db, body.spare_id, dept, lock=True)
    if not part.is_active:
        raise HTTPException(400, "spare inactive")
    task = None
    root_id = None
    if body.task_id is not None:
        task = task_service.get_task_or_404(db, body.task_id, lock=True)
        from .departments import dept_of_team
        if dept_of_team(db, task.team_id) != dept or not task_service.visible(who, task):
            raise HTTPException(403, "spare task not allowed")
        if not who.task_ok("spare.request", task):
            raise HTTPException(403, "spare task not allowed")
        root_id = task_service.chain_task_ids(db, task)[0]
    elif not who.dept_ok("spare.request", dept):
        raise HTTPException(403, "spare task required")
    prior = db.scalar(select(SpareUsage).where(SpareUsage.client_id == str(body.client_id)))
    if prior:
        if prior.department_id != dept or prior.spare_id != part.id or prior.task_root_id != root_id:
            raise HTTPException(409, "spare operation key reused")
        if D(str(prior.quantity)) != D(str(body.quantity)) or (body.balance_id is not None and prior.balance_id != body.balance_id):
            raise HTTPException(409, "spare operation key reused")
        return prior
    if root_id is not None and not body.additional:
        existing = db.scalar(select(SpareUsage).where(SpareUsage.task_root_id == root_id, SpareUsage.spare_id == part.id,
                                SpareUsage.status.in_(("pending", "confirmed"))).order_by(SpareUsage.id))
        if existing:
            return existing
    if body.additional and not body.note.strip():
        raise HTTPException(400, "spare reason required")
    qty = validate_quantity(part, body.quantity)
    if body.balance_id is None:
        candidates = list(db.scalars(select(SpareBalance).where(SpareBalance.spare_id == part.id,
            func.round(SpareBalance.quantity - SpareBalance.reserved_qty, 3) >= qty)))
        if len(candidates) != 1:
            raise HTTPException(400, "spare choose location")
        balance = candidates[0]
    else:
        balance = owned_balance(db, part, body.balance_id)
    equipment_id = body.equipment_id or (task.equipment_id if task else None)
    if task and task.collaboration_id and equipment_id and equipment_id == task.equipment_id:
        # 旧网页会把任务第一台设备一起传回。接收段用本单位的库，只关联本段，不把外厂设备挂进本库。
        device = db.get(Equipment, equipment_id)
        if device and device.plant_id != task.plant_id and not device.company_shared:
            equipment_id = None
    check_equipment(db, equipment_id, dept, who)
    worker_id = body.worker_id or who.worker_id
    if worker_id is not None:
        worker = db.get(Worker, worker_id)
        if worker is None or worker.department_id != dept or not worker.is_active:
            raise HTTPException(400, "spare worker invalid")
    change_balance(db, balance, 0, qty)
    usage = SpareUsage(client_id=str(body.client_id), department_id=dept, spare_id=part.id, balance_id=balance.id,
        quantity=qty, returned_qty=0, task_id=task.id if task else None, task_root_id=root_id,
        equipment_id=equipment_id, worker_id=worker_id, requested_by=user.id, requested_at=utcnow(), status="pending",
        note=body.note.strip(), active_key=f"{root_id}:{part.id}" if root_id and not body.additional else None)
    db.add(usage)
    db.flush()
    audit.log(db, user_id=user.id, action="create", entity="spare_usage", entity_id=usage.id,
              new={"spare_id": part.id, "quantity": str(qty), "task_id": usage.task_id, "status": "pending"})
    return usage


def get_usage(db, usage_id, dept, lock=False):
    q = select(SpareUsage).where(SpareUsage.id == usage_id, SpareUsage.department_id == dept)
    usage = db.scalar(q.with_for_update() if lock else q)
    if usage is None:
        raise HTTPException(404)
    return usage


def confirm_usage(db, user, usage):
    if usage.status == "confirmed":
        return usage
    if usage.status != "pending":
        raise HTTPException(409, "spare usage not pending")
    part = get_part(db, usage.spare_id, usage.department_id, lock=True)
    if not part.is_active:
        raise HTTPException(400, "spare inactive")
    result = db.execute(update(SpareUsage).where(SpareUsage.id == usage.id, SpareUsage.status == "pending")
        .values(status="confirmed", confirmed_by=user.id, confirmed_at=utcnow()).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.refresh(usage)
        if usage.status == "confirmed":
            return usage
        raise HTTPException(409, "spare usage not pending")
    balance = owned_balance(db, part, usage.balance_id)
    qty = D(str(usage.quantity))
    before, after = change_balance(db, balance, -qty, -qty)
    record_movement(db, user, part, balance, "issue:" + usage.client_id, "issue", -qty, before, after, usage.note, usage=usage)
    db.refresh(usage)
    audit.log(db, user_id=user.id, action="update", entity="spare_usage", entity_id=usage.id, field="status", old="pending", new="confirmed")
    return usage


def cancel_usage(db, user, usage):
    if usage.status == "cancelled":
        return usage
    if usage.status != "pending":
        raise HTTPException(409, "spare usage not pending")
    result = db.execute(update(SpareUsage).where(SpareUsage.id == usage.id, SpareUsage.status == "pending")
        .values(status="cancelled", active_key=None).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.refresh(usage)
        if usage.status == "cancelled":
            return usage
        raise HTTPException(409, "spare usage not pending")
    part = get_part(db, usage.spare_id, usage.department_id, lock=True)
    change_balance(db, owned_balance(db, part, usage.balance_id), 0, -D(str(usage.quantity)))
    db.refresh(usage)
    audit.log(db, user_id=user.id, action="update", entity="spare_usage", entity_id=usage.id, field="status", old="pending", new="cancelled")
    return usage


def return_usage(db, user, usage, client_id, quantity, location=None, note=""):
    key = "return:" + str(client_id)
    part = get_part(db, usage.spare_id, usage.department_id, lock=True)
    qty = validate_quantity(part, quantity)
    prior = _prior(db, key, part)
    if prior:
        if prior.usage_id != usage.id or D(str(prior.quantity)) != qty:
            raise HTTPException(409, "spare operation key reused")
        return usage
    if usage.status != "confirmed" or D(str(usage.returned_qty)) + qty > D(str(usage.quantity)):
        raise HTTPException(409, "spare return exceeds issued")
    returned = D(str(usage.returned_qty))
    next_returned = func.round(SpareUsage.returned_qty + qty, 3)
    result = db.execute(update(SpareUsage).where(SpareUsage.id == usage.id, SpareUsage.status == "confirmed",
        SpareUsage.returned_qty == returned, next_returned <= SpareUsage.quantity)
        .values(returned_qty=next_returned).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise HTTPException(409, "spare stock changed")
    original = owned_balance(db, part, usage.balance_id)
    target = get_balance(db, part, location or original.location)
    before, after = change_balance(db, target, qty)
    target.initialized = True
    record_movement(db, user, part, target, key, "return", qty, before, after, note, usage=usage)
    db.refresh(usage)
    return usage


def reverse_movement(db, user, movement, client_id, note):
    if not note.strip():
        raise HTTPException(400, "spare reason required")
    if movement.kind not in ("in", "initial", "count", "transfer_in", "transfer_out"):
        raise HTTPException(400, "spare movement cannot reverse")
    existing = db.scalar(select(SpareMovement).where(SpareMovement.source_movement_id == movement.id))
    if existing:
        return existing
    rows = list(db.scalars(select(SpareMovement).where(SpareMovement.group_id == movement.group_id).order_by(SpareMovement.balance_id)))
    part = get_part(db, movement.spare_id, movement.department_id, lock=True)
    result = None
    for source in rows:
        balance = owned_balance(db, part, source.balance_id)
        delta = -D(str(source.quantity))
        before, after = change_balance(db, balance, delta)
        current = record_movement(db, user, part, balance, "reverse:" + str(client_id) + ":" + str(source.id), "reversal",
            delta, before, after, note.strip(), group_id="reverse:" + str(client_id), source_movement_id=source.id)
        if source.id == movement.id:
            result = current
    return result


def tri(obj, field):
    return {l: getattr(obj, field + "_" + l) for l in LANGS}


# Placeholder values people type when they do not know a field; treated as empty.
BLANK_VALUES = ("", "-", "—", "n/a", "未知", "待确认", "未填写")
# Optional catalog data: shown as 「资料待完善」 in the catalog, never reported as an issue.
COMPLETENESS_FIELDS = ("model", "manufacturer", "technical_parameters", "equipment")


def is_blank(value):
    return str(value or "").strip().casefold() in BLANK_VALUES


def missing_fields(part):
    return [key for key in COMPLETENESS_FIELDS
            if (not part.equipment if key == "equipment" else is_blank(getattr(part, key)))]


def missing_clause(key):
    """SQL condition matching parts whose field ``key`` is missing (same rule as missing_fields)."""
    if key == "equipment":
        return ~SparePart.equipment.any()
    column = getattr(SparePart, key)
    return or_(column.is_(None), func.lower(func.trim(column)).in_(BLANK_VALUES))


def incomplete_filter(query, incomplete):
    if incomplete == "any":
        return query.where(or_(*[missing_clause(key) for key in COMPLETENESS_FIELDS]))
    if incomplete in COMPLETENESS_FIELDS:
        return query.where(missing_clause(incomplete))
    return query


def used_in(db, spares, who):
    """备件用在哪些设备部件上（型号 + 厂家一样，app/part_match.py）：{spare_id: [...]}。"""
    from . import part_match
    spares = list(spares)
    if not spares:
        return {}
    pairs = part_match.active_parts(db, spares[0].department_id, who)
    found = part_match.parts_by_spare(spares, pairs)
    return {sid: [{"equipment_id": e.id, "equipment_code": e.code, "equipment_name": tri(e, "name"),
                   "part_id": p.id, "part_name": tri(p, "name"),
                   "photo_path": p.photo_path} for p, e in rows[:30]]
            for sid, rows in found.items()}


def visible_machines(db, rows, who):
    ids = {e.id for part in rows for e in part.equipment}
    return set(db.scalars(equipment_access.ids(who).where(Equipment.id.in_(ids)))) if ids else set()


def part_out(db, part, who, parts=None, visible=None, previous=None):
    """parts = used_in() 算好的这个备件的结果；None 时现查（列表页一次算好传进来）。"""
    if visible is None:
        visible = visible_machines(db, [part], who)
    if previous is None:
        previous = previous_codes(db, [part])[part.id]
    machines = [e for e in part.equipment if e.id in visible]
    db.refresh(part, attribute_names=["balances"])
    balances = [{"id": b.id, "location": b.location, "quantity": b.quantity, "reserved_qty": b.reserved_qty,
                 "available_qty": D(str(b.quantity)) - D(str(b.reserved_qty)), "version": b.version,
                 "initialized": b.initialized} for b in sorted(part.balances, key=lambda b: b.location)]
    qty = sum((D(str(b["quantity"])) for b in balances), D(0))
    reserved = sum((D(str(b["reserved_qty"])) for b in balances), D(0))
    from .security import part_photo_url, spare_photo_url
    if parts is None:
        parts = used_in(db, [part], who).get(part.id, [])
    photo_url, photo_from_part = (spare_photo_url(part.id, part.photo_path) if part.photo_path else None), False
    if photo_url is None:
        # 型号 + 厂家一样的设备部件有图片：直接用（用户 2026-12-15）
        hit = next((p for p in parts if p["photo_path"]), None)
        if hit is not None:
            photo_url, photo_from_part = part_photo_url(hit["equipment_id"], hit["part_id"], hit["photo_path"]), True
    return {"id": part.id, "merged_codes": sorted(m.source_code for m in part.merged_codes), "department_id": part.department_id, "code": part.code, "name": tri(part, "name"),
        "previous_codes": previous, "source_lang": part.source_lang, "model": part.model, "unit": part.unit, "minimum_qty": part.minimum_qty,
        "technical_parameters": part.technical_parameters, "manufacturer": part.manufacturer, "order_number": part.order_number,
        "quantity": qty, "reserved_qty": reserved, "available_qty": qty-reserved,
        "low_stock": qty-reserved < D(str(part.minimum_qty)), "equipment_ids": [e.id for e in machines],
        "equipment": [{"id": e.id, "code": e.code, "name": tri(e, "name"), "area": tri(e, "area"),
                       "department_id": e.department_id, "source_lang": e.source_lang} for e in machines],
        "note": tri(part, "note"), "photo_url": photo_url, "photo_from_part": photo_from_part,
        "used_in": [{k: v for k, v in p.items() if k != "photo_path"} for p in parts],
        "no_part_note": part.no_part_note,
        "is_active": part.is_active, "balances": balances, "missing_fields": missing_fields(part),
        **{"can_"+key: who.dept_ok("spare."+key, part.department_id) for key in ("manage", "receive", "issue", "adjust")},
        "can_request": part.is_active and who.has("spare.request")}


def usage_out(db, usage, who, history_only=False):
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_([usage.requested_by, usage.confirmed_by]))).all())
    summary = {"id": usage.id, "client_id": usage.client_id, "spare_id": usage.spare_id,
        "quantity": usage.quantity, "returned_qty": usage.returned_qty,
        "task_id": usage.task_id, "task_root_id": usage.task_root_id,
        "equipment_id": usage.equipment_id, "worker_id": usage.worker_id,
        "requested_by_name": names.get(usage.requested_by, ""), "requested_at": as_utc(usage.requested_at),
        "status": usage.status, "confirmed_by_name": names.get(usage.confirmed_by),
        "confirmed_at": as_utc(usage.confirmed_at), "note": usage.note}
    if history_only:
        summary.pop("note", None)
        summary.pop("client_id", None)
        # An assigned task may cross workshops. Its use history follows the
        # chain, but the receiving workshop must not obtain source stock data.
        part = db.execute(select(SparePart.id, SparePart.code, SparePart.name_zh, SparePart.name_sr,
            SparePart.name_en, SparePart.source_lang, SparePart.model, SparePart.unit)
            .where(SparePart.id == usage.spare_id)).one()
        summary["spare"] = {"id": part.id, "code": part.code,
            "name": {"zh": part.name_zh, "sr": part.name_sr, "en": part.name_en},
            "source_lang": part.source_lang, "model": part.model, "unit": part.unit}
        return {**summary, "can_confirm": False, "can_cancel": False, "can_return": False}
    part = db.get(SparePart, usage.spare_id)
    balance = db.get(SpareBalance, usage.balance_id)
    return {**summary, "original_code": usage.original_code, "spare": part_out(db, part, who, parts=[]), "balance_id": usage.balance_id, "location": balance.location,
        "can_confirm": usage.status == "pending" and who.dept_ok("spare.issue", usage.department_id),
        "can_cancel": usage.status == "pending" and (usage.requested_by == who.user.id or who.dept_ok("spare.issue", usage.department_id)),
        "can_return": usage.status == "confirmed" and usage.returned_qty < usage.quantity and who.dept_ok("spare.issue", usage.department_id)}


def movement_out(db, movement, who):
    balance = db.get(SpareBalance, movement.balance_id)
    part = db.get(SparePart, movement.spare_id)
    user = db.get(User, movement.user_id)
    reversed_ = db.scalar(select(SpareMovement.id).where(SpareMovement.source_movement_id == movement.id)) is not None
    return {"id": movement.id, "client_id": movement.client_id, "group_id": movement.group_id,
        "spare_id": movement.spare_id, "code": part.code, "original_code": movement.original_code, "name": tri(part,"name"), "model": part.model, "unit": part.unit,
        "balance_id": movement.balance_id, "location": balance.location, "kind": movement.kind,
        "quantity": movement.quantity, "before_qty": movement.before_qty, "after_qty": movement.after_qty,
        "usage_id": movement.usage_id, "task_id": movement.task_id, "equipment_id": movement.equipment_id,
        "worker_id": movement.worker_id, "user_name": user.full_name if user else "", "at": as_utc(movement.at),
        "note": movement.note, "source_movement_id": movement.source_movement_id, "reversed": reversed_,
        "can_reverse": not reversed_ and movement.kind in ("in","initial","count","transfer_in","transfer_out") and who.dept_ok("spare.adjust", movement.department_id)}


def as_utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
