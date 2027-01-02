"""改备件、改设备部件的防手误保护（用户 2026-12-28）：

- 防止互相覆盖：编辑窗口带上打开时的原值（expected），这些栏目期间被别人改过就返回 409，不写库；不带 expected 的调用方行为不变。
- 撤销本次修改：按操作记录恢复这一次改动的栏目。只有本人能撤；现在的值必须还是那次保存的值。
- 系统自动补的译名不算别人改过；撤销时连同按错误内容翻出来的译名一起恢复。

操作记录的 extra 里：change = 这次保存的编号，names = 部件三语名称改前 / 改后，undo_of = 撤销的是哪一次。
"""
from decimal import Decimal
import json

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from . import audit, equipment_access, equipment_parts, part_match, permissions, spare_issue_service, spare_service
from .models import AuditLog, Equipment, EquipmentPart, SpareCodeHistory, SparePart, utcnow

LANGS = ("zh", "sr", "en")
TRI = ("name", "note")
SPARE, PART = "spare_part", "equipment_part"
HEADER = "X-Change-Id"


def conflict():
    return HTTPException(409, "record changed by others")


# ---------- 比较 ----------

def same(field, a, b):
    if field in TRI:
        return all(((a or {}).get(l) or "") == ((b or {}).get(l) or "") for l in LANGS)
    if field == "equipment_ids":
        return set(a or []) == set(b or [])
    if field == "minimum_qty":
        return Decimal(str(a or 0)) == Decimal(str(b or 0))
    return (a or "") == (b or "")


def changed_fields(old, new):
    return [field for field in old if field in new and not same(field, old[field], new[field])]


def machines(db, snapshots):
    """这些快照里提到的设备 {id: Equipment}；已经不存在的没有。"""
    ids = {i for s in snapshots for i in (s or {}).get("equipment_ids") or []}
    return {e.id: e for e in db.scalars(select(Equipment).where(Equipment.id.in_(ids)))} if ids else {}


def _machine(item):
    return item and {"code": item.code, "name": spare_service.tri(item, "name"), "area": spare_service.tri(item, "area"),
                     "source_lang": item.source_lang}


def describe(old, new, found):
    """给网页显示的「旧值 → 新值」，只列变化的栏目；设备给编号和名称，不给内部编号。"""
    out = []
    for field in changed_fields(old, new):
        if field in TRI:
            out += [{"field": field, "lang": l, "old": (old[field] or {}).get(l), "new": (new[field] or {}).get(l)}
                    for l in LANGS if ((old[field] or {}).get(l) or "") != ((new[field] or {}).get(l) or "")]
        elif field == "equipment_ids":
            before, after = set(old[field] or []), set(new[field] or [])
            out.append({"field": "equipment", "removed": [_machine(found.get(i)) for i in sorted(before - after)],
                        "added": [_machine(found.get(i)) for i in sorted(after - before)]})
        else:
            out.append({"field": field, "old": old[field], "new": new[field]})
    return out


# ---------- 防止互相覆盖 ----------

def lock(db, row):
    """拿到写锁后重新读这一行：SQLite 的 SELECT … FOR UPDATE 不加锁，先原样写一次，之后的检查和写入才在同一个事务里。"""
    model = type(row)
    done = db.execute(update(model).where(model.id == row.id).values(is_active=model.is_active)
                      .execution_options(synchronize_session=False))
    if done.rowcount != 1:
        raise HTTPException(404)
    db.expire(row)


def _filled_by_system(db, entity, ident):
    """返回 check(栏目, 语言, 现在的值)：这个译名是不是系统补的，中间没有人再动过。
    从最近的操作记录往回找第一条动过这一列的；以前翻译过一样的文字不算。"""
    rows = None

    def check(field, lang, now):
        nonlocal rows
        if rows is None:
            rows = list(db.scalars(select(AuditLog).where(AuditLog.entity == entity, AuditLog.entity_id == str(ident))
                                   .order_by(AuditLog.id.desc())))
        column = f"{field}_{lang}"
        for r in rows:
            if r.field == column:
                return False
            if r.action == "translate" and r.user_id is None:
                filled = json.loads(r.new_value or "{}")
                if column in filled:
                    return (filled[column] or "") == now
            elif r.field is None:
                old, new = ((json.loads(v or "{}").get(field) or {}).get(lang) or "" for v in (r.old_value, r.new_value))
                if old != new:
                    return False
        return False

    return check


def check_expected(db, entity, row, expected, current):
    """expected：编辑窗口打开时的原值，只有要改的栏目。期间被人改过就拒绝；系统补上空着的译名不算。"""
    filled = _filled_by_system(db, entity, row.id)
    for field, value in expected.items():
        if field not in TRI:
            if not same(field, value, current[field]):
                raise conflict()
            continue
        for l in LANGS:
            before, now = (value or {}).get(l) or "", current[field].get(l) or ""
            if before == now:
                continue
            if before or not filled(field, l, now):
                raise conflict()


# ---------- 撤销 ----------

def _rows(db, user, entity, ident, change):
    scope = (AuditLog.entity == entity, AuditLog.entity_id == str(ident))
    rows = list(db.scalars(select(AuditLog).where(*scope, AuditLog.extra["change"].as_string() == change)
                           .order_by(AuditLog.id)))
    if not rows:
        raise HTTPException(404, "change not found")
    if any(r.user_id != user.id for r in rows):
        raise HTTPException(403, "only the person who made the change can undo it")
    if db.scalar(select(AuditLog.id).where(*scope, AuditLog.extra["undo_of"].as_string() == change).limit(1)):
        raise HTTPException(409, "change already undone")
    if _deleted(db, entity, {ident}, rows[-1].id):
        raise HTTPException(404, "change not found")
    return rows


def _deleted(db, entity, ids, after):
    """这次修改以后删过的编号。SQLite 会把删掉的编号给新建的用，同一个编号不一定还是原来那个。"""
    return {int(i) for i in db.scalars(select(AuditLog.entity_id).where(
        AuditLog.entity == entity, AuditLog.action == "delete", AuditLog.id > after,
        AuditLog.entity_id.in_([str(i) for i in ids])))} if ids else set()


def _target(db, entity, ident, old, saved, current):
    """核对现在的值还是那次保存的值（之后系统补的译名不算改过），返回要恢复成的样子。"""
    fields = changed_fields(old, saved)
    filled = _filled_by_system(db, entity, ident)
    for f in fields:
        if f not in TRI:
            if not same(f, saved[f], current[f]):
                raise conflict()
            continue
        for l in LANGS:
            now = current[f].get(l) or ""
            if now != ((saved[f] or {}).get(l) or "") and not filled(f, l, now):
                raise conflict()
    return {**current, **{f: old[f] for f in fields}}


def spare_plan(db, user, part, change):
    rows = _rows(db, user, SPARE, part.id, change)
    old, saved = json.loads(rows[0].old_value), json.loads(rows[0].new_value)
    current = spare_service.snapshot(part)
    target = _target(db, SPARE, part.id, old, saved, current)
    # 适用设备：只放回这次修改确实去掉的（当时就关联着，停用、别的车间的也放回）；已经不存在的放不回
    removed = set(old["equipment_ids"]) - set(saved["equipment_ids"])
    gone = _deleted(db, "equipment", removed, rows[0].id)
    # 只核对本次增删。预览和执行都按当前权限重新查，不在冲突信息里带出设备。
    changed = (set(old["equipment_ids"]) ^ set(saved["equipment_ids"])) - gone
    if changed and equipment_access.hidden_ids(db, permissions.who(db, user), changed):
        raise conflict()
    found = machines(db, [old, saved, current])
    for i in gone:
        found.pop(i, None)
    missing = len(removed - found.keys()) + len((rows[0].extra or {}).get("dropped_missing") or [])
    target["equipment_ids"] = [i for i in target["equipment_ids"] if i in found]
    return {"current": current, "target": target, "changes": describe(current, target, found), "missing": missing,
            "machines": found}


def _part_value(field, text):
    return json.loads(text) if text is not None and field in ("quantity", "no_spare", "is_active", "sort_order") else text


def part_snapshot(part):
    return {"name": equipment_parts.names(part), **{f: getattr(part, f) for f in (
        "model", "manufacturer", "technical_parameters", "quantity", "no_spare", "is_active", "sort_order")}}


def part_plan(db, user, part, change):
    rows = _rows(db, user, PART, part.id, change)
    old, saved = {}, {}
    for r in rows:
        if not r.field.startswith("name_"):
            old[r.field], saved[r.field] = _part_value(r.field, r.old_value), _part_value(r.field, r.new_value)
    names = (rows[0].extra or {}).get("names")
    if names:
        old["name"], saved["name"] = names["old"], names["new"]
    current = part_snapshot(part)
    target = _target(db, PART, part.id, old, saved, current)
    return {"current": current, "target": target, "changes": describe(current, target, {}), "missing": 0}


def preview(plan):
    return {"changes": plan["changes"], "missing": plan["missing"]}


def _matching_items(db, part):
    pairs = part_match.active_parts(db, part.department_id)
    return {item.id for item, _ in part_match.parts_by_spare([part], pairs)[part.id]}


def undo_spare(db, user, part, change):
    plan = spare_plan(db, user, part, change)
    if not plan["changes"]:
        raise HTTPException(409, "nothing to undo")
    target, fields = plan["target"], changed_fields(plan["current"], plan["target"])
    if "code" in fields:
        spare_service.check_code(db, part.department_id, target["code"], part)
        # 撤销只去掉这一次留下的旧码，保留更早的同名记录，也不把误填的编码当成旧码。
        db.execute(delete(SpareCodeHistory).where(
            SpareCodeHistory.spare_id == part.id, SpareCodeHistory.department_id == part.department_id,
            SpareCodeHistory.batch_id == change, SpareCodeHistory.old_code == target["code"]))
    if "unit" in fields:
        spare_service.check_unit(db, part)
    items = _matching_items(db, part)
    for field in fields:
        if field in TRI:
            for l in LANGS:
                setattr(part, f"{field}_{l}", target[field].get(l))
        elif field == "equipment_ids":
            part.equipment = [plan["machines"][i] for i in target[field]]
        elif field == "minimum_qty":
            part.minimum_qty = Decimal(target[field])
        else:
            setattr(part, field, target[field])
    if {"unit", "minimum_qty"} & set(fields):
        spare_service.check_minimum(part)
    part.updated_by, part.updated_at = user.id, utcnow()
    db.flush()
    audit.log(db, user_id=user.id, action="undo", entity=SPARE, entity_id=part.id, old=plan["current"],
              new=spare_service.snapshot(part), extra={"undo_of": change})
    # 型号变回去后，设备部件那边「没有对应的备件」也可能重新成立
    spare_issue_service.recheck_related(db, user, part.department_id, spare_ids=[part.id],
                                        item_ids=items | _matching_items(db, part))
    return plan


def _matching_spares(db, part, machine):
    return {s.id for s in part_match.spares_by_part(db, [part], machine).get(part.id, [])}


def undo_part(db, user, part, change):
    plan = part_plan(db, user, part, change)
    if not plan["changes"]:
        raise HTTPException(409, "nothing to undo")
    machine = db.get(Equipment, part.equipment_id)
    spares = _matching_spares(db, part, machine)
    changes = {}
    for field in changed_fields(plan["current"], plan["target"]):
        if field == "name":
            changes.update({f"name_{l}": plan["target"]["name"].get(l) for l in LANGS})
        else:
            changes[field] = plan["target"][field]
    audit.log_changes(db, part, changes, user_id=user.id, entity=PART, entity_id=part.id, action="undo",
                      extra={"undo_of": change})
    db.flush()
    spares |= _matching_spares(db, part, machine)
    # 全厂共用设备的部件会影响本厂各车间的备件
    owners = {}
    for sid, dept in db.execute(select(SparePart.id, SparePart.department_id).where(SparePart.id.in_(spares))):
        owners.setdefault(dept, []).append(sid)
    if machine.department_id is not None:
        owners.setdefault(machine.department_id, [])
    for dept, ids in sorted(owners.items()):
        spare_issue_service.recheck_related(db, user, dept, spare_ids=ids,
                                            item_ids=[part.id] if dept == machine.department_id else [])
    return plan
