"""「系统设置 → 系统更新」（仅系统管理员）：检查新版本、在网页上更新（app/update_service.py、deploy/windows/update.ps1）。"""

import os

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, update_service as us
from ..db import get_db
from ..models import SystemUpdate, User
from ..schemas import UTCDateTime
from ..security import require_admin, verify_password

router = APIRouter(prefix="/api/system-update", tags=["system-update"])


class Version(BaseModel):
    sha: str
    date: str


class UpdateOut(BaseModel):
    current: Version | None  # None = 不知道（不是从 GitHub 的 ZIP 装的）
    status: dict | None  # 最近一次更新（update.ps1 写的）
    pending: bool  # 已提交、计划任务还没开始
    stuck: bool  # 提交 60 秒后计划任务还没启动
    windows: bool


class Commit(BaseModel):
    title: str
    date: str


class CheckOut(BaseModel):
    latest: Version
    newer: bool
    commits: list[Commit]


class HistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sha: str
    version_date: str | None
    from_sha: str | None  # None = 第一条记录，不知道之前是哪个版本
    installed_at: UTCDateTime
    by_name: str | None  # None = 在服务器上更新的
    commits: list[Commit] | None  # None = 还没取到


class UpdateIn(BaseModel):
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    password: str = Field(max_length=200)  # 管理员重新输入自己的密码


@router.get("", response_model=UpdateOut)
def get_update(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    us.sync_history(db)
    return UpdateOut(current=us.current(), status=us.status(), pending=us.pending(), stuck=us.stuck(), windows=os.name == "nt")


@router.get("/history", response_model=list[HistoryOut])
def history(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """装过的每个版本和改了什么，新的在前。"""
    us.sync_history(db)
    return db.scalars(select(SystemUpdate).order_by(SystemUpdate.id.desc())).all()


@router.post("/history/{update_id}/commits", response_model=HistoryOut)
def fetch_history_commits(update_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """更新后没连上 GitHub、没取到更新内容时，再取一次。"""
    row = db.get(SystemUpdate, update_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "update: record not found")
    if row.commits is None:
        try:
            us.fetch_commits(db, row)
        except RuntimeError as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"update: {e}") from e
    return row


@router.post("/check", response_model=CheckOut)
def check_update(_: User = Depends(require_admin)):
    try:
        return us.check()
    except RuntimeError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"update: {e}") from e


@router.post("", status_code=202)
def start_update(body: UpdateIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    if not verify_password(body.password, admin.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "wrong password")
    try:
        rid = us.request(body.sha, admin, admin.full_name or admin.username)
    except (RuntimeError, OSError) as e:
        raise HTTPException(status.HTTP_409_CONFLICT, f"update: {e}") from e
    audit.log(db, user_id=admin.id, action="system_update_request", entity="setting", entity_id="update", new={"sha": body.sha})
    db.commit()
    return {"id": rid}
