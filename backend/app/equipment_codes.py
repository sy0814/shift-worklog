"""设备编号的事务锁和唯一性。停用设备继续占号，恢复时也重新校验。"""

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .db import begin_sqlite_write
from .models import Equipment


def lock(db: Session) -> None:
    # 编号可能尚不存在，不能靠锁设备行。换厂、批量导入和切换共用也用同一把事务锁。
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7393, 1)"))
    else:
        begin_sqlite_write(db)


def validate(db: Session, changed) -> None:
    """调用者已持锁。一次检查整批设备的最终值，包括随单位一起换厂的设备。"""
    if not changed:
        return
    ids = {e.id for e in changed if e.id is not None}
    codes = {e.code for e in changed}
    rows = db.execute(select(Equipment.id, Equipment.code, Equipment.plant_id, Equipment.company_shared)
                      .where(Equipment.code.in_(codes)))
    owners = {}
    for eid, code, plant, shared in rows:
        if eid not in ids:
            owners.setdefault(code, set()).add(None if shared else plant)
    for e in changed:
        taken = owners.setdefault(e.code, set())
        if None in taken or e.plant_id in taken or (e.company_shared and taken):
            raise HTTPException(409, "equipment code already exists")
        taken.add(None if e.company_shared else e.plant_id)
