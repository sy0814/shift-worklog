"""Ordered task equipment. The first ID owns parts and fault classification."""

from fastapi import HTTPException
from sqlalchemy import delete, or_, select, union_all
from sqlalchemy.orm import Session

from .models import Equipment, Task, TaskExtraEquipment as Extra


def selection(db: Session, body, previous: list[int]) -> list[int]:
    if "equipment_ids" not in body.model_fields_set:
        if previous and body.equipment_id == previous[0]:
            return previous  # A legacy client re-sent the unchanged primary.
        ids = [] if body.equipment_id is None else [body.equipment_id]
    else:
        ids = list(dict.fromkeys(body.equipment_ids))
        if "equipment_id" in body.model_fields_set and body.equipment_id != (ids[0] if ids else None):
            raise HTTPException(400, "unknown equipment")
    added = set(ids).difference(previous)
    if added:
        found = db.scalars(select(Equipment.id).where(
            Equipment.id.in_(added), Equipment.is_active.is_(True)).order_by(Equipment.id).with_for_update())
        if set(found) != added:
            raise HTTPException(400, "unknown equipment")
    return ids


def grouped(db: Session, tasks: list[Task]) -> dict[int, list[int]]:
    result = {t.id: [t.equipment_id] if t.equipment_id else [] for t in tasks}
    if result:
        for tid, eid in db.execute(select(Extra.task_id, Extra.equipment_id)
                                   .where(Extra.task_id.in_(list(result))).order_by(Extra.position)):
            result[tid].append(eid)
    return result


def add_extras(db: Session, task_id: int, ids: list[int]) -> None:
    db.add_all(Extra(task_id=task_id, equipment_id=eid, position=i) for i, eid in enumerate(ids[1:], 1))


def replace_extras(db: Session, task_id: int, ids: list[int]) -> None:
    db.execute(delete(Extra).where(Extra.task_id == task_id))
    add_extras(db, task_id, ids)


def matches(ids: list[int]):
    return or_(Task.equipment_id.in_(ids),
               Task.id.in_(select(Extra.task_id).where(Extra.equipment_id.in_(ids))))


def links():
    return union_all(
        select(Task.id.label("task_id"), Task.equipment_id).where(Task.equipment_id.is_not(None)),
        select(Extra.task_id, Extra.equipment_id),
    ).subquery()
