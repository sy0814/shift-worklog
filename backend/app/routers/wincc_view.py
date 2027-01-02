"""WinCC 全厂默认和车间显示设置。"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from sqlalchemy import select
from typing_extensions import TypedDict

from .. import departments
from ..models import Plant, WinccScreen, Workshop
from ..wincc import views
from .wincc import DB, Edit, Target, View

router = APIRouter(prefix="/api/wincc", tags=["wincc"])


class Settings(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(extra="forbid", strict=True)

    screens: list[StrictInt] | None
    hide_prefix: bool
    hide_suffix: bool
    point_name: Literal["name", "tag", "both"]
    show_source: bool
    show_unit: bool
    show_labels: bool
    show_values: bool
    tabs: Annotated[list[Literal["flow", "list", "trend", "events", "reports"]], Field(min_length=1)]
    columns: list[Literal["name", "tag", "source", "value", "unit", "limits", "quality", "time",
                          "plc_conn", "plc_group", "plc_address"]]
    span: Annotated[StrictInt, Field(gt=0)]


class ViewList(BaseModel, extra="forbid"):
    plant_id: StrictInt | None = None
    rev: StrictInt
    items: dict[str, Settings]

    @model_validator(mode="after")
    def check(self):
        for entry in self.items.values():
            for key in ("tabs", "columns"):
                if key in entry and len(entry[key]) != len(set(entry[key])):
                    raise ValueError(key)
            if "columns" in entry and not {"name", "value"}.issubset(entry["columns"]):
                raise ValueError("columns")
            if "span" in entry and entry["span"] not in (3600, 28800, 86400, 604800, 2592000):
                raise ValueError("span")
        return self


@router.get("/view")
def view(db: DB, w: View, pid: Target):
    return views.effective(db, w, pid)


@router.get("/views")
def list_views(db: DB, uid: Edit, pid: Target):
    rev = views.revision(db, views.REV, plant_id=pid)
    shops = db.scalars(select(Workshop).join(Plant).where(Plant.id == pid).order_by(
        Plant.sort_order, Plant.id, Workshop.sort_order, Workshop.id))
    local = [views.shop_info(s) for s in shops]
    keys = {"default", *(str(s["id"]) for s in local)}
    return dict(rev=rev, shops=local, items={k: v for k, v in views.items(db, pid).items() if k in keys})


@router.put("/views")
def put_views(body: ViewList, db: DB, uid: Edit, pid: Target):
    if views.revision(db, views.REV, lock=True, plant_id=pid) != body.rev:
        raise HTTPException(409, "wincc view settings were changed")
    if body.items.keys() - {"default"} - {str(i) for i in db.scalars(select(Workshop.id).join(Plant).where(Plant.id == pid))}:
        raise HTTPException(422, "workshop not found")
    screens = set(db.scalars(select(WinccScreen.id).where(WinccScreen.plant_id == pid)))
    for entry in body.items.values():
        if entry.get("screens") is not None:
            if set(entry["screens"]) - screens and departments.single_plant(db) != pid:
                raise HTTPException(404, "wincc screen not found")
            entry["screens"] = list(dict.fromkeys(i for i in entry["screens"] if i in screens))
    views.save(db, uid, pid, body.rev, body.items)
    db.commit()
    return list_views(db, uid, pid)
