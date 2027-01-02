"""厂内计算测点。"""

import secrets
import string
from datetime import timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator, model_validator
from sqlalchemy import func, select

from .. import audit, translator
from ..models import PlantSetting, WinccCalc, WinccTrendGroup
from ..wincc import calc, calcs, screens
from .wincc import DB, Edit, Target, View, _snapshot

router = APIRouter(prefix="/api/wincc/calcs", tags=["wincc"])
Name = Annotated[str, StringConstraints(max_length=80, pattern=r"^[^\x00]*$")]


class Input(BaseModel, extra="forbid", strict=True, str_strip_whitespace=True):
    plant_id: int | None = Field(None, exclude=True)

    @model_validator(mode="wrap")
    @classmethod
    def validate_body(cls, value, handler):
        try:
            return handler(value)
        except ValidationError:
            calcs.invalid()


class Switch(Input):
    enabled: bool


class Preview(Input):
    definition: dict = Field(alias="def")


class Create(Preview):
    name_zh: Name = ""
    name_sr: Name = ""
    name_en: Name = ""
    unit: str = Field("", max_length=20, pattern=r"^[^\x00]*$")
    decimals: int = Field(2, ge=0, le=6)

    @field_validator("name_sr", mode="before")
    @classmethod
    def latin(cls, value):
        return translator.to_latin(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def check_names(self):
        if not (self.name_zh or self.name_sr or self.name_en) or (self.definition.get("kind") == "bool" and self.unit):
            calcs.invalid()
        return self


class Update(Create):
    rev: int = Field(ge=1)


def _item(row):
    data = {k: getattr(row, k) for k in ("uid", "item_id", "source", "name_zh", "name_sr", "name_en",
                                         "unit", "decimals", "kind", "rev", "content_rev")}
    at = row.updated_at
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return data | {"id": -row.id, "def": row.definition, "points": sorted(calc.Program(row.definition).kinds),
                   "updated_at": int(at.timestamp() * 1000)}


@router.get("")
def listing(db: DB, w: View, pid: Target):
    rows = db.scalars(select(WinccCalc).where(WinccCalc.plant_id == pid).order_by(WinccCalc.id))
    return dict(enabled=calcs.enabled(db, pid), can_edit=w.plant_ok("wincc.edit", pid),
                items=[_item(row) for row in rows])


@router.put("/enabled")
def toggle(body: Switch, db: DB, uid: Edit, pid: Target):
    calcs.lock(db, pid)
    old = calcs.enabled(db, pid)
    if body.enabled != old:
        db.merge(PlantSetting(plant_id=pid, key=calcs.SWITCH, value=body.enabled))
        audit.log(db, user_id=uid, action="update", entity="wincc_calc", entity_id=0, field="enabled",
                  old=old, new=body.enabled, extra={"plant_id": pid})
        db.commit()
    return dict(enabled=body.enabled)


@router.post("/preview")
def preview(body: Preview, db: DB, uid: Edit, pid: Target):
    source, program = calcs.validate(db, pid, body.definition)
    if not calcs.enabled(db, pid):
        return dict(value=None, why="na", at=None, steps={})
    _, sources, values, _, _, _, owners = _snapshot(db, pid, True)
    return next(calcs.realtime({0: (source, program)}, sources, values, owners))[1]


def _original(db, pid, ident, rev):
    calcs.lock(db, pid)
    row = calcs.require(db, pid, [ident]).get(ident)
    if row is None:
        raise HTTPException(404, "wincc calc not found")
    if row.rev != rev:
        raise HTTPException(409, "wincc calc was changed by someone else")
    return row


def _save(db, uid, pid, body, row=None):
    source, _ = calcs.validate(db, pid, body.definition)
    kind = body.definition["kind"]
    old = None
    if row is None:
        if db.scalar(select(func.count()).select_from(WinccCalc).where(WinccCalc.plant_id == pid)) >= 100:
            raise HTTPException(409, "too many wincc calcs")
        key = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(12))
        row = WinccCalc(plant_id=pid, uid=key, kind=kind)
        db.add(row)
    else:
        if row.kind != kind:
            calcs.invalid()
        old = _item(row)
        row.rev += 1
        if row.definition != body.definition:
            row.content_rev += 1
    row.source, row.updated_by = source, uid
    for field in ("name_zh", "name_sr", "name_en", "unit", "decimals", "definition"):
        setattr(row, field, getattr(body, field))
    db.flush()
    result = _item(row)
    audit.log(db, user_id=uid, entity="wincc_calc", entity_id=row.id, action="update" if old else "create",
              old=old, new=result, extra={"plant_id": pid})
    calcs.commit_membership(db, pid, True)
    return result


@router.post("")
def create(body: Create, db: DB, uid: Edit, pid: Target):
    calcs.lock(db, pid)
    return _save(db, uid, pid, body)


@router.put("/{id}")
def update(id: int, body: Update, db: DB, uid: Edit, pid: Target):
    return _save(db, uid, pid, body, _original(db, pid, id, body.rev))


@router.delete("/{id}", status_code=204)
def remove(id: int, rev: int, db: DB, uid: Edit, pid: Target):
    row = _original(db, pid, id, rev)
    if screens.uses_calc(db, row):
        raise HTTPException(409, "wincc calc is in use")
    groups = db.scalars(select(WinccTrendGroup).where(WinccTrendGroup.plant_id == pid))
    for group in groups:
        if id in group.point_ids:
            remaining = [i for i in group.point_ids if i != id]
            audit.log_changes(db, group, dict(point_ids=remaining), user_id=uid, entity="wincc_trend_group",
                              entity_id=group.id, extra={"plant_id": pid})
    audit.log(db, user_id=uid, entity="wincc_calc", entity_id=row.id, action="delete",
              old=_item(row), extra={"plant_id": pid})
    db.delete(row)
    other = db.scalar(select(WinccCalc.id).where(WinccCalc.plant_id == pid, WinccCalc.id != row.id).limit(1))
    calcs.commit_membership(db, pid, other is not None)
