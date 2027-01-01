"""设备关联 WinCC 测点（用户 2026-12-27，设计见 docs/LEARNING_DESIGN.md）。

- 设备和测点多对多：一个泵池液位可能对应两台泵
- 程序只按设备编号给建议，人勾选保存后才算关联
- 要同时有 wincc.link 和这台设备的 equipment.manage；画面及实时值另按监控权限过滤
"""

import hashlib
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, equipment_parts, permissions
from .. import equipment_access as access
from ..db import begin_sqlite_write, get_db
from ..equipment_point_groups import point_quantity, split
from ..equipment_point_match import code_pattern, guess_role
from ..models import Equipment, EquipmentPart, EquipmentPoint, WinccPoint, WinccSource
from ..wincc import anomalies, scope
from . import equipment_point_hints as hints, wincc

router = APIRouter(prefix="/api/equipment", tags=["equipment"])
DB = Annotated[Session, Depends(get_db)]


def _linker(w: wincc.Who, pid: wincc.Target):
    permissions.require(w.plant_ok("wincc.link", pid))
    return w


Linker = Annotated[permissions.Who, Depends(_linker)]


def _invalid_bits():
    return HTTPException(400, "invalid status word bits")


class Link(BaseModel):
    point_id: int
    part_id: int | None = None
    role: Literal["run", "fault", "other"] = "other"
    run_bit: int | None = Field(None, ge=0, le=31)
    fault_bit: int | None = Field(None, ge=0, le=31)

    @field_validator("run_bit", "fault_bit", mode="before")
    @classmethod
    def bit_index(cls, value):
        if value is not None and (type(value) is not int or not 0 <= value <= 31):
            raise _invalid_bits()
        return value

    def check_bits(self, kind):
        if self.run_bit is not None or self.fault_bit is not None:
            if self.role != "other" or kind == "bool" or self.run_bit == self.fault_bit:
                raise _invalid_bits()


class LinksIn(BaseModel):
    rev: str
    items: list[Link] = Field(max_length=200)


def _equipment(db: Session, who: permissions.Who, eid: int, lock=False) -> Equipment:
    if lock:
        begin_sqlite_write(db)
    e = db.get(Equipment, eid, with_for_update=lock)
    if e is None or not (e.company_shared or who.plant_ok("wincc.link", e.plant_id)):
        raise HTTPException(404, "equipment not found")
    access.require_visible(db, who, eid)
    permissions.require(access.allowed(who, "equipment.manage", e), "no permission to manage equipment")
    return e


def _links(db: Session, eid: int, plant_id: int) -> dict[int, EquipmentPoint]:
    query = select(EquipmentPoint).where(EquipmentPoint.equipment_id == eid,
                                         EquipmentPoint.point_id.in_(scope.point_ids(db, plant_id)))
    return {r.point_id: r for r in db.scalars(query)}


def _fields(row):
    return row.part_id, row.role, row.run_bit, row.fault_bit


def _rev(links: dict[int, EquipmentPoint]) -> str:
    rows = sorted((r.point_id, *_fields(r)) for r in links.values())
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def _out(db: Session, e: Equipment, who: permissions.Who, plant_id: int) -> dict:
    links = _links(db, e.id, plant_id)
    others: dict[int, list[str]] = {}
    for pid, code in db.execute(select(EquipmentPoint.point_id, Equipment.code).join(
            Equipment, Equipment.id == EquipmentPoint.equipment_id).where(EquipmentPoint.equipment_id != e.id, access.visible(who),
                (Equipment.plant_id == plant_id) | Equipment.company_shared.is_(True))
            .order_by(Equipment.code)):
        others.setdefault(pid, []).append(code)
    pattern = code_pattern(e.code)
    items = []
    query = (select(WinccPoint, WinccSource)
             .outerjoin(WinccSource, WinccSource.code == WinccPoint.source)
             .where(scope.source_in(db, plant_id))
             .order_by(WinccPoint.source, WinccPoint.item_id))
    for p, src in db.execute(query):
        link = links.get(p.id)
        usable = p.active and src is not None and not src.deleted
        if link is None and not usable:
            continue
        texts = [v for v in (p.item_id, p.alias, p.name_zh, p.name_sr, p.name_en) if v]
        items.append(dict(
            id=p.id, source=p.source, source_name=src.name if src else p.source, item_id=p.item_id, alias=p.alias,
            name=dict(zh=p.name_zh, sr=p.name_sr, en=p.name_en), unit=p.unit, kind=p.kind, usable=usable,
            linked=link is not None, part_id=link.part_id if link else None,
            role=link.role if link else guess_role(p.kind, texts),
            run_bit=link.run_bit if link else None, fault_bit=link.fault_bit if link else None,
            suggested=bool(pattern and src and (e.company_shared or src.plant_id == e.plant_id)
                           and any(pattern.search(s) for s in texts)),
            others=others.get(p.id, [])))
    items.sort(key=lambda i: (not i["linked"], not i["suggested"]))
    parts = db.scalars(equipment_parts.parts_query().where(EquipmentPart.equipment_id == e.id))
    result = dict(rev=_rev(links), items=items,
                  parts=[dict(id=p.id, name=equipment_parts.names(p), is_active=p.is_active) for p in parts])
    for item in items:
        item["quantity"] = point_quantity(item, *split(item["item_id"]))
    bits = {}
    if any(i["quantity"] == "status" and i["kind"] != "bool" for i in items):
        _, bits = hints.screen_hints(db, who, plant_id)
    hints.add_status(db, who, plant_id, ((i["source"], i) for i in items), bits)
    return result


@router.get("/{eid}/wincc-points")
def get_points(eid: int, db: DB, who: Linker, pid: wincc.Target):
    e = _equipment(db, who, eid)
    if not e.company_shared and e.plant_id != pid:
        raise HTTPException(404, "equipment not found")
    return _out(db, e, who, pid)


def _lock_targets(db, eid, before, after, plant_id):
    """设备已锁定。只读写差异涉及的点和部件，旧值也要用于审计。"""
    added = after.keys() - before.keys()
    if added and db.get_bind().dialect.name == "postgresql":
        # put_settings 先锁版本行，再以未指定顺序锁全部来源。先共用版本锁，
        # 避免两边以不同顺序持有多个来源锁。只取锁，不递增设置版本。
        wincc._revision(db, "wincc_settings_rev", lock=True)

    # 与 wincc.put_points 同序。它对来源只做普通读，不会反向等来源锁。
    ids = before.keys() | after.keys()
    query = select(WinccPoint).where(WinccPoint.id.in_(ids)).order_by(WinccPoint.id)
    points = {p.id: p for p in db.scalars(query.with_for_update())}
    if added:
        codes = {points[pid].source for pid in added if pid in points}
        sources = (select(WinccSource).where(WinccSource.plant_id == plant_id, WinccSource.code.in_(codes))
                   .order_by(WinccSource.code).with_for_update(read=True))
        available = {s.code for s in db.scalars(sources) if not s.deleted}
        for pid in added:
            point = points.get(pid)
            if point is None or not point.active or point.source not in available:
                raise HTTPException(400, "unknown wincc point")

    part_ids = {r.part_id for r in (*before.values(), *after.values()) if r.part_id is not None}
    parts = {}
    if part_ids:
        query = (select(EquipmentPart).where(EquipmentPart.equipment_id == eid, EquipmentPart.id.in_(part_ids))
                 .order_by(EquipmentPart.id).with_for_update())
        parts = {p.id: p for p in db.scalars(query)}
    return points, parts


def _apply_changes(db, user, eid, before, after, plant_id, *, targets=None):
    # 批量新增时已统一按点、来源顺序加锁，不能逐台重新开始锁点。
    points, parts = targets or _lock_targets(db, eid, before, after, plant_id)
    for pid, item in after.items():
        old = before.get(pid)
        item.check_bits(points[pid].kind)
        if item.role != "other" and (not old or old.role != item.role) and points[pid].kind != "bool":
            raise HTTPException(400, "run and fault signals must be on/off points")
        if item.part_id is not None and (not old or old.part_id != item.part_id):
            part = parts.get(item.part_id)
            if part is None or not part.is_active:
                raise HTTPException(400, "invalid equipment part")

    def brief(row):
        point, part = points[row.point_id], parts.get(row.part_id)
        bits = {}
        if any(r and (r.run_bit is not None or r.fault_bit is not None)
               for r in (before.get(row.point_id), after.get(row.point_id))):
            bits = dict(run_bit=row.run_bit, fault_bit=row.fault_bit)
        return dict(point=f"{point.source}:{point.item_id}", role=row.role,
                    part=equipment_parts.name(part, "zh") if part else None, **bits)

    audit.log(db, user_id=user.id, action="update", entity="equipment", entity_id=eid,
              field="wincc_points", extra={"plant_id": plant_id},
              old=[brief(r) for r in before.values()], new=[brief(r) for r in after.values()])
    for pid, row in before.items():
        if pid not in after:
            db.delete(row)
    for pid, item in after.items():
        if pid in before:
            before[pid].part_id, before[pid].role = item.part_id, item.role
            before[pid].run_bit, before[pid].fault_bit = item.run_bit, item.fault_bit
        else:
            db.add(EquipmentPoint(equipment_id=eid, **item.model_dump()))


@router.put("/{eid}/wincc-points")
def put_points(eid: int, body: LinksIn, db: DB, who: Linker, pid: wincc.Target):
    """整份替换。未改的关联跳过校验，点、来源或部件停用后仍可原样保存。"""
    e = _equipment(db, who, eid, lock=True)
    if not e.company_shared and e.plant_id != pid:
        raise HTTPException(404, "equipment not found")
    old = _links(db, eid, pid)
    if body.rev != _rev(old):
        raise HTTPException(409, "equipment points were changed by someone else")
    new = {item.point_id: item for item in body.items}
    if len(new) != len(body.items):
        raise HTTPException(400, "duplicate wincc point")

    for key in new.keys() & old.keys():
        item = new[key]
        # 旧页面不传位号。逐字段保留，只有明确的 null 才清空。
        for field in {"run_bit", "fault_bit"} - item.model_fields_set:
            setattr(item, field, getattr(old[key], field))
    unchanged = {pid for pid, item in new.items() if pid in old and _fields(old[pid]) == _fields(item)}
    before = {pid: row for pid, row in old.items() if pid not in unchanged}
    after = {pid: item for pid, item in new.items() if pid not in unchanged}
    if before or after:
        backfill = any(i.run_bit is not None and (k not in before or before[k].run_bit != i.run_bit)
                       for k, i in after.items())
        _apply_changes(db, who.user, eid, before, after, pid)
        if backfill:
            anomalies.request_backfill(db)
    db.commit()
    return _out(db, e, who, pid)
