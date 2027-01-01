"""AI 提出、人确认后才执行的改动（用户 2026-12-22）。

AI 问答里的「提出改动」工具只把改动存进 `ai_questions.proposal`，什么都不改；提问的人点「确认修改」时才执行。
执行时按最新数据重新算一遍，和当时给人看的清单不一样就不执行。
以后监控视频拓扑图也用这一套：在 HANDLERS 里加一种（plan 用纯函数写，参考 topology_edit.py）。
"""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from . import permissions, topology_edit, topology_store
from .models import AiQuestion
from .schedule_service import local_now


@dataclass
class Handler:
    perm: str  # 要有这个权限才能提出、确认
    apply: Callable[[Session, AiQuestion, int], int]  # 执行，返回新版本号


def make(kind: str, ops: list, changes: list, plant_id: int) -> dict:
    """存进 ai_questions.proposal、也发给网页的内容。"""
    return {"kind": kind, "status": "pending", "ops": ops, "changes": changes,
            "plant_id": plant_id, "day": local_now().date().isoformat()}


def _apply_topology(db: Session, q: AiQuestion, uid: int) -> int:
    row = topology_store.locked(db, q.topology_plant_id)
    data, changes, errors = topology_edit.plan(row.data, q.proposal["ops"], q.proposal["day"]) if row else ({}, [], ["empty"])
    if errors or changes != q.proposal["changes"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "data changed since the AI proposed this, ask again")
    q.proposal = q.proposal | {"status": "applied", "version": row.version + 1}
    return topology_store.store(db, uid, q.topology_plant_id, row, data, extra={"ai_question": q.id}).version


HANDLERS = {"topology": Handler("topology.edit", _apply_topology)}


def decide(db: Session, w: permissions.Who, q: AiQuestion, accept: bool, plant_id: int) -> dict:
    """确认或取消。q 要先锁住（防止连点两下执行两次）。"""
    if not q.proposal:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if q.topology_plant_id != plant_id or q.proposal.get("plant_id") != plant_id:
        raise HTTPException(409, "record changed by others")
    permissions.require(w.plant_ok("topology.view", plant_id))
    if q.proposal["status"] != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "this change was already confirmed or cancelled")
    if not accept:
        q.proposal = q.proposal | {"status": "cancelled"}
        db.commit()
        return q.proposal
    handler = HANDLERS[q.proposal["kind"]]
    permissions.require(w.plant_ok(handler.perm, plant_id))
    handler.apply(db, q, w.user.id)
    return q.proposal
