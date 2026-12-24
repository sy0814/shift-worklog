"""「系统设置 → 系统更新」（仅系统管理员）：检查新版本、在网页上更新（app/update_service.py、deploy/windows/update.ps1）。"""

import os

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import audit, update_service as us
from ..db import get_db
from ..models import User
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


class UpdateIn(BaseModel):
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    password: str = Field(max_length=200)  # 管理员重新输入自己的密码


@router.get("", response_model=UpdateOut)
def get_update(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    us.audit_finished(db)
    db.commit()
    return UpdateOut(current=us.current(), status=us.status(), pending=us.pending(), stuck=us.stuck(), windows=os.name == "nt")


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
