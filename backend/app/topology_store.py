"""网络拓扑台账的保存：网页保存和 AI 改动确认后共用（版本号、历史版本、留痕只在这里写）。"""

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit, topology
from .db import begin_sqlite_write
from .models import Plant, TopologyLedger, TopologyVersion, utcnow

KEEP = 100  # 历史版本留多少个
AUDIT_ROWS = 300  # 一次改得更多（例如整份导入）就只记一条汇总


def locked(db: Session, plant_id: int) -> TopologyLedger | None:
    """当前台账，锁住到事务结束（保存前用）。"""
    begin_sqlite_write(db)
    # 空白图还没有行可锁，先锁所属厂。不同厂的第一版可以同时保存。
    db.scalar(select(Plant.id).where(Plant.id == plant_id).with_for_update())
    return db.scalar(select(TopologyLedger).where(TopologyLedger.plant_id == plant_id).with_for_update()
                     .execution_options(populate_existing=True))


def store(db: Session, uid: int, plant_id: int, row: TopologyLedger | None, data: dict, template: str | None = None,
          extra: dict | None = None) -> TopologyLedger:
    """存成新版本并提交。row = locked() 拿到的当前版；extra 记进操作记录（例如 AI 提问的编号）。"""
    for k in topology.LATER:  # 存上来的台账没有这张表（旧网页、旧文件）：保留现有的，不当成清空
        if row and row.data and k not in data["sheets"] and k in row.data["sheets"]:
            data["sheets"][k] = row.data["sheets"][k]
    changes, summary = topology.diff(row.data if row else None, data)
    if extra:
        summary |= extra
    now = utcnow()
    if row is None:
        row = TopologyLedger(plant_id=plant_id, version=0)
        db.add(row)
    row.version, row.data, row.saved_at, row.saved_by = row.version + 1, data, now, uid
    if template:
        row.template = template
    db.add(TopologyVersion(plant_id=plant_id, version=row.version, data=data, summary=summary, saved_at=now, saved_by=uid))
    db.execute(delete(TopologyVersion).where(TopologyVersion.plant_id == plant_id, TopologyVersion.version <= row.version - KEEP))
    _audit(db, uid, row.version, changes, summary, bool(template), {"plant_id": plant_id} | (extra or {}))
    try:
        db.commit()
    except IntegrityError:  # 两个人同时存第一版
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "topology was changed by someone else")
    return row


def _audit(db: Session, uid: int, version: int, changes: list[dict], summary: dict, new_template: bool, more: dict) -> None:
    extra = {"version": version} | more
    if len(changes) > AUDIT_ROWS:
        audit.log(db, user_id=uid, action="import", entity="topology", entity_id=version, new=summary["sheets"], extra=extra)
    else:
        for c in changes:
            audit.log(db, user_id=uid, action=c["action"], entity="topology", entity_id=c["name"], field=c.get("field"),
                      old=c["row"] if c["action"] == "delete" else c.get("old"),
                      new=c["row"] if c["action"] == "create" else c.get("new"),
                      extra=extra | {"sheet": topology.SHEETS[c["sheet"]]})
    settings = summary["settings"] + (["template"] if new_template else [])
    if settings or not changes:
        audit.log(db, user_id=uid, action="update", entity="topology", entity_id=version,
                  field="settings" if settings else None, new=", ".join(settings) or None, extra=extra)
