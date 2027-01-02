"""网页登录管理个人令牌，只有运维能开关外部接口。"""

import hashlib
import secrets
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool, StringConstraints, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import api_keys, audit, permissions
from ..db import begin_sqlite_write, get_db
from ..models import ApiKey, AppSetting, User, utcnow
from ..schedule_service import load_schedule
from ..security import get_session_user, require_ops
from ..task_service import aware
from .users import _locked_admins

router = APIRouter(prefix="/api/api-keys", tags=["api-keys"])
DB = Annotated[Session, Depends(get_db)]
Account = Annotated[User, Depends(get_session_user)]


class Create(BaseModel, extra="forbid"):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00]+$")]
    tools: list[api_keys.Tool] = Field(min_length=1)
    days: Literal[30, 90, 180, 365]

    @field_validator("tools")
    @classmethod
    def distinct(cls, tools):
        return list(dict.fromkeys(tools))


class Settings(BaseModel, extra="forbid"):
    enabled: StrictBool


def _item(row):
    return dict(id=row.id, name=row.name, hint=row.hint, tools=row.tools,
                created_at=aware(row.created_at), expires_at=aware(row.expires_at),
                last_used_at=aware(row.last_used_at) if row.last_used_at else None, last_ip=row.last_ip)


def _lock_account(db, user):
    # 与换绑、调厂及管理员授权交接串行，等锁后不能沿用原来的身份和权限。
    begin_sqlite_write(db)
    worker_id = user.worker_id
    db.refresh(user, with_for_update=True)
    permissions.require(user.is_active and not user.must_change_password and worker_id == user.worker_id)


@router.get("")
def mine(db: DB, user: Account):
    rows = db.scalars(select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.id.desc()))
    return dict(enabled=api_keys.enabled(db), can_create=api_keys.authorized(db, user) is not None,
                can_manage=user.is_ops or user.is_company_admin, tools=api_keys.TOOLS, items=[_item(r) for r in rows])


@router.post("")
def create(body: Create, db: DB, user: Account, response: Response):
    _lock_account(db, user)
    permissions.require(api_keys.authorized(db, user) is not None)
    permissions.require(api_keys.enabled(db), "external api is off")
    if db.scalar(select(func.count(ApiKey.id)).where(ApiKey.user_id == user.id)) >= 10:
        raise HTTPException(409, "too many api keys")
    token = "mka_" + secrets.token_urlsafe(32)
    now = utcnow()
    row = ApiKey(user_id=user.id, name=body.name, tools=body.tools, created_at=now,
                 expires_at=now + timedelta(days=body.days), hint=token[-4:],
                 digest=hashlib.sha256(token.encode()).hexdigest())
    db.add(row)
    db.flush()
    # 只记录授权范围和有效期。即使用户把别的令牌粘进名称也不进日志。
    audit.log(db, user_id=user.id, action="create", entity="api_key", entity_id=row.id,
              new={"tools": row.tools, "days": body.days})
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return _item(row) | dict(token=token)


@router.get("/all")
def all_keys(db: DB, user: Account):
    permissions.require(user.is_ops or user.is_company_admin)
    active = {}
    sched = load_schedule(db)
    items = []
    for row, owner in db.execute(select(ApiKey, User).join(User).order_by(ApiKey.id.desc())):
        if owner.id not in active:
            active[owner.id] = api_keys.authorized(db, owner, sched=sched) is not None
        items.append(_item(row) | dict(user_id=owner.id, user_name=owner.full_name, active=active[owner.id]))
    return items


@router.put("/settings")
def settings(body: Settings, db: DB, user: User = Depends(require_ops)):
    _locked_admins(db, user, business=False)
    permissions.require(user.is_ops)
    old = api_keys.enabled(db)
    db.merge(AppSetting(key=api_keys.KEY, value=body.enabled))
    audit.log(db, user_id=user.id, action="update", entity="setting", entity_id=api_keys.KEY, old=old, new=body.enabled)
    db.commit()
    return body


@router.delete("/{id}", status_code=204)
def remove(id: int, db: DB, user: Account):
    _lock_account(db, user)
    row = db.get(ApiKey, id, with_for_update=True)
    if row is None:
        raise HTTPException(404)
    permissions.require(row.user_id == user.id or user.is_ops or user.is_company_admin)
    api_keys.revoke(db, ApiKey.id == id, user.id)
    db.commit()
