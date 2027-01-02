"""撤销本次修改：先看会恢复成什么，再执行。权限和车间范围同原来的编辑接口。"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import change_undo as service, permissions, spare_service, translation_service
from ..db import get_db
from ..departments import get_dept
from ..models import Department, Equipment, EquipmentPart, User
from ..security import get_current_user
from .equipment import _part_for_write
from .spares import StockRoute, commit

router = APIRouter(prefix="/api/undo", tags=["undo"], route_class=StockRoute)
Kind = Literal["spare", "part"]


def _target(db, user, dept, kind, ident, *, applying=False):
    if kind == "spare":
        spare_service.require(permissions.who(db, user), "spare.manage", dept)
        if applying:
            spare_service.lock_catalog(db, dept)
        return spare_service.get_part(db, ident, dept, lock=True)
    item = db.get(EquipmentPart, ident)
    if applying and item:
        # 撤销后要重查这些车间的异常：先锁车间再锁设备和部件，和批量处理等同序
        machine = db.get(Equipment, item.equipment_id)
        if machine is None:
            raise HTTPException(404, "equipment part not found")
        units = [machine.department_id] if machine.department_id is not None else db.scalars(
            select(Department.id).where(Department.plant_id == machine.plant_id).order_by(Department.id)).all()
        for unit in units:
            spare_service.lock_catalog(db, unit)
        item = db.scalar(select(EquipmentPart).where(EquipmentPart.id == ident).execution_options(populate_existing=True))
    return _part_for_write(db, user, item.equipment_id if item else 0, ident)[0]


@router.get("/{kind}/{ident}/{change}")
def preview(kind: Kind, ident: int, change: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
            dept: int | None = Depends(get_dept)):
    row = _target(db, user, dept, kind, ident)
    plan = (service.spare_plan if kind == "spare" else service.part_plan)(db, user, row, change)
    return service.preview(plan)


@router.post("/{kind}/{ident}/{change}")
def undo(kind: Kind, ident: int, change: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
         dept: int | None = Depends(get_dept)):
    row = _target(db, user, dept, kind, ident, applying=True)
    service.lock(db, row)
    plan = (service.undo_spare if kind == "spare" else service.undo_part)(db, user, row, change)
    commit(db)
    (translation_service.enqueue_spare if kind == "spare" else translation_service.enqueue_part)(ident)
    return service.preview(plan)
