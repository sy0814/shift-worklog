"""按来源限定测点和事件。来源停用或隐藏后，历史仍归原厂。"""

from fastapi import HTTPException
from sqlalchemy import select

from .. import departments
from ..models import WinccPoint, WinccSource


def source_in(db, pid, column=WinccPoint.source):
    s = WinccSource
    if departments.single_plant(db) == pid:
        # 早期单厂库有先于来源登记的点和记录，保留原有可见性。
        return column.not_in(select(s.code).where(s.plant_id != pid))
    return column.in_(select(s.code).where(s.plant_id == pid))


def point_ids(db, pid):
    return select(WinccPoint.id).where(source_in(db, pid))


def check_points(db, pid, ids):
    ids = set(ids)
    if ids and (any(i < 1 or i > 2147483647 for i in ids) or
                ids != set(db.scalars(point_ids(db, pid).where(WinccPoint.id.in_(ids))))):
        raise HTTPException(404, "wincc point not found")


def check_sources(db, pid, codes):
    if codes:
        local = select(WinccSource.code).where(WinccSource.plant_id == pid)
        if not set(codes) <= set(db.scalars(local)):
            raise HTTPException(404, "wincc source not found")
