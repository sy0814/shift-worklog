"""设备测点批量关联。建议只供核对，保存只新增用户指定的关联。"""

from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select, text

from .. import audit, equipment_access as access, permissions
from ..db import begin_sqlite_write
from ..equipment_point_groups import build_groups
from ..models import AppSetting, Equipment, EquipmentPoint, WinccPoint, WinccScreen, WinccSource
from ..wincc import scope, screens, views
from . import equipment_points as links, transfers
from .equipment_points import DB, Linker
from .wincc import Target

router = APIRouter(prefix="/api/equipment-points", tags=["equipment"])
ABBR = "equipment_point_abbr"
_LANGS = ("zh", "sr", "en")


def _abbr(db):
    row = db.get(AppSetting, ABBR)
    return row.value if row else dict(rev=0, items=[])


@router.get("/abbr")
def get_abbr(db: DB, who: Linker):
    return _abbr(db)


class Abbreviation(BaseModel):
    abbr: str = Field(pattern=r"^[a-zA-Z0-9]{1,12}$")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40, pattern=r"^[^\x00]+$")]


class AbbrIn(BaseModel):
    rev: int
    items: list[Abbreviation] = Field(max_length=500)

    @model_validator(mode="after")
    def unique(self):
        if len({item.abbr.upper() for item in self.items}) != len(self.items):
            raise ValueError("duplicate abbreviation")
        return self


@router.put("/abbr")
def put_abbr(body: AbbrIn, db: DB, who: Linker):
    permissions.require(who.has("equipment.manage"), "no permission to manage equipment")
    # 已有就直接锁。第一次保存时先补行再锁，两人同时存也只有一个成功。
    begin_sqlite_write(db)
    row = db.get(AppSetting, ABBR, with_for_update=True)
    if row is None:
        db.execute(text("INSERT INTO app_settings (key, value) VALUES (:key, :value) ON CONFLICT (key) DO NOTHING"),
                   {"key": ABBR, "value": '{"rev":0,"items":[]}'})
        row = db.get(AppSetting, ABBR, with_for_update=True)
    if row.value["rev"] != body.rev:
        raise HTTPException(409, "wincc abbreviations were changed by someone else")
    new = dict(rev=body.rev + 1, items=[item.model_dump() for item in body.items])
    audit.log(db, user_id=who.user.id, entity="app_setting", entity_id=ABBR, action="update", old=row.value, new=new)
    row.value = new
    db.commit()
    return new


def _screen_names(db, who, plant_id):
    names = defaultdict(set)
    if not transfers.can_view(who, "wincc", plant_id):
        return names
    query = select(WinccScreen.data).where(WinccScreen.id.in_(views.screen_ids(db, who, plant_id)))
    for data in db.scalars(query):
        for shape in screens.shapes(data):
            labels = {shape.get(k) for k in ("name", "label", "name_zh", "name_sr", "name_en",
                                             "label_zh", "label_sr", "label_en") if isinstance(shape.get(k), str)}
            if not labels:
                continue
            # bind 也含 runBit、mul 等数值参数，不能当成点编号。
            bind = shape.get("bind") or {}
            ids = [bind.get(k) for k in screens.PARAMS]
            ids.extend(v.get("point") for v in shape.get("vars") or [])
            for pid in ids:
                if type(pid) is int:
                    names[pid].update(labels)
    return names


def _tri(obj, field):
    return {lang: getattr(obj, f"{field}_{lang}") for lang in _LANGS}


@router.get("/groups")
def get_groups(db: DB, who: Linker, target: Target):
    local = (Equipment.plant_id == target) | Equipment.company_shared
    query = select(Equipment).where(access.visible(who), local).order_by(Equipment.id)
    visible = set()
    equipment = []
    for e in db.scalars(query):
        visible.add(e.id)
        if e.is_active and access.allowed(who, "equipment.manage", e):
            equipment.append(dict(id=e.id, code=e.code, name=_tri(e, "name"), area=_tri(e, "area"),
                                  plant_id=e.plant_id, company_shared=e.company_shared))
    permissions.require(bool(equipment), "no permission to manage equipment")

    linked = defaultdict(list)
    hidden = defaultdict(int)
    roles = defaultdict(dict)
    counts = defaultdict(int)  # 含停用的点，页面据此提前查每台 200 个的上限
    for pid, eid, role in db.execute(select(EquipmentPoint.point_id, EquipmentPoint.equipment_id, EquipmentPoint.role)
                                     .where(EquipmentPoint.point_id.in_(scope.point_ids(db, target)))
                                     .order_by(EquipmentPoint.equipment_id)):
        counts[eid] += 1
        if eid in visible:
            linked[pid].append(eid)
            roles[pid][eid] = role
        else:
            hidden[pid] += 1
    for e in equipment:
        e["linked_count"] = counts[e["id"]]
    plants = dict(db.execute(select(WinccSource.code, WinccSource.plant_id).where(WinccSource.plant_id == target)).all())
    query = (select(WinccPoint, WinccSource.name, WinccSource.plant_id)
             .join(WinccSource, WinccSource.code == WinccPoint.source)
             .where(WinccPoint.active, ~WinccSource.deleted, WinccSource.plant_id == target).order_by(WinccPoint.source, WinccPoint.id))
    points = (dict(id=p.id, source=p.source, source_name=name, plant_id=plant, item_id=p.item_id,
                   alias=p.alias, name=_tri(p, "name"), unit=p.unit, kind=p.kind,
                   linked=linked[p.id], hidden_links=hidden[p.id]) for p, name, plant in db.execute(query))
    groups = build_groups(equipment, points, _abbr(db)["items"], _screen_names(db, who, target))
    for group in groups:
        group["plant_id"] = plants[group["source"]]
        for p in group["points"]:
            p["linked_roles"] = roles[p["id"]]  # 实际存的用途，role 只是猜的
    return dict(equipment=equipment, groups=groups)


class BulkPoint(links.Link):
    part_id: None = None  # 批量新增不指定部件


class BulkItem(BaseModel):
    equipment_id: int
    points: list[BulkPoint]


class BulkIn(BaseModel):
    items: list[BulkItem] = Field(max_length=200)

    @model_validator(mode="after")
    def size(self):
        if sum(len(item.points) for item in self.items) > 5000:
            raise ValueError("too many wincc points in batch")
        return self


@router.post("/bulk")
def bulk(body: BulkIn, db: DB, who: Linker, target: Target):
    requested = {item.equipment_id: item.points for item in body.items}
    if len(requested) != len(body.items):
        raise HTTPException(400, "duplicate equipment")
    count = sum(len(rows) for rows in requested.values())
    if len({p.point_id for rows in requested.values() for p in rows}) != count:
        raise HTTPException(400, "duplicate wincc point")

    equipment = {}
    for eid in sorted(requested):
        e = links._equipment(db, who, eid, lock=True)
        if not e.is_active or not (e.company_shared or e.plant_id == target):
            raise HTTPException(400, "equipment not found")
        equipment[eid] = e

    old = defaultdict(set)
    for eid, pid in db.execute(select(EquipmentPoint.equipment_id, EquipmentPoint.point_id)
                               .where(EquipmentPoint.equipment_id.in_(equipment),
                                      EquipmentPoint.point_id.in_(scope.point_ids(db, target)))):
        old[eid].add(pid)
    changes = {}
    added = {}
    for eid in equipment:
        new = {p.point_id: p for p in requested[eid] if p.point_id not in old[eid]}
        if len(old[eid]) + len(new) > 200:
            raise HTTPException(400, "too many wincc points for equipment")
        if new:
            changes[eid] = new
            added.update(new)
    if added:
        targets = links._lock_targets(db, None, {}, added, target)
        for eid, new in changes.items():
            links._apply_changes(db, who.user, eid, {}, new, target, targets=targets)
    db.commit()
    return dict(added=len(added), skipped=count - len(added))
