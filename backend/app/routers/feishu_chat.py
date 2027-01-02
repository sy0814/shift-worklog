"""飞书问答的设置（系统运维人员）和本人绑定（能用 AI 问答的人）。"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import feishu_chat, permissions
from ..db import begin_sqlite_write, get_db
from ..models import Plant, User
from ..security import get_current_user, require_ops

router = APIRouter(prefix="/api", tags=["feishu"])
DB = Annotated[Session, Depends(get_db)]
Ops = Annotated[User, Depends(require_ops)]
Me = Annotated[User, Depends(get_current_user)]


class ChatIn(BaseModel):
    app_id: str = Field(max_length=100, pattern=r"^[A-Za-z0-9_]*$")
    secret: str | None = Field(None, max_length=200)  # 空 = 不改
    enabled: bool = False
    external: bool | None = None  # 允许把脱敏后的问题和数据交给外部 AI（DeepSeek）；不传 = 不改


class Approve(BaseModel):
    rid: str = Field(max_length=32)


class ApproveGroup(BaseModel):
    plant_id: int


def _view(db):
    rows = feishu_chat.binds(db)
    names = dict(db.execute(select(User.id, User.full_name)
                            .where(User.id.in_([v["user_id"] for v in rows.values()]))).all())
    groups = [dict(rid=v["rid"], chat=k[-8:], tenant=v.get("tenant", ""), at=v["at"] * 1000,
                   approved=bool(v.get("approved_by")), plant_id=v.get("plant_id"))
              for k, v in feishu_chat.groups(db).items()]
    plants = [dict(id=p.id, name=p.name_zh, name_sr=p.name_sr, name_en=p.name_en)
              for p in db.scalars(select(Plant).where(Plant.enabled).order_by(Plant.id))]
    return feishu_chat.settings(db) | dict(
        feishu_chat.status, groups=groups, plants=plants,
        binds=[dict(user_id=v["user_id"], name=names.get(v["user_id"], "?"), at=v["at"] * 1000,
                    approved=bool(v.get("approved_by")), rid=v.get("rid", ""), account=k[-8:], tenant=v.get("tenant", ""))
               for k, v in rows.items()])


@router.get("/feishu/chat")
def view(db: DB, admin: Ops):
    return _view(db)


@router.put("/feishu/chat")
def save(body: ChatIn, db: DB, admin: Ops):
    begin_sqlite_write(db)
    old = feishu_chat.settings(db)
    secret = (body.secret or "").strip()
    keeps = old["has_secret"] and body.app_id == old["app_id"]
    if body.enabled and not (body.app_id and (secret or keeps)):
        raise HTTPException(422, "feishu app id and secret are required")
    feishu_chat.save(db, app_id=body.app_id, secret=secret or None, enabled=body.enabled, user_id=admin.id,
                     external=body.external)
    db.commit()
    return _view(db)


@router.post("/feishu/chat/binds/{user_id}/approve")
def approve(user_id: int, body: Approve, db: DB, admin: Ops):
    begin_sqlite_write(db)
    if not feishu_chat.approve(db, user_id, body.rid, admin.id):
        raise HTTPException(409, "feishu link request changed")
    db.commit()
    return _view(db)


@router.delete("/feishu/chat/binds/{user_id}")
def remove(user_id: int, db: DB, admin: Ops):
    begin_sqlite_write(db)
    if not feishu_chat.unbind(db, user_id, admin.id):
        raise HTTPException(404)
    db.commit()
    return _view(db)


@router.post("/feishu/chat/groups/{rid}/approve")
def approve_group(rid: str, body: ApproveGroup, db: DB, admin: Ops):
    begin_sqlite_write(db)
    plant = db.get(Plant, body.plant_id)
    if plant is None or not plant.enabled:
        raise HTTPException(404)
    if not feishu_chat.approve_group(db, rid, plant.id, admin.id):
        raise HTTPException(409, "feishu link request changed")
    db.commit()
    return _view(db)


@router.delete("/feishu/chat/groups/{rid}")
def remove_group(rid: str, db: DB, admin: Ops):
    begin_sqlite_write(db)
    if not feishu_chat.remove_group(db, rid, admin.id):
        raise HTTPException(404)
    db.commit()
    return _view(db)


def _asker(db, user):
    permissions.require(permissions.who(db, user).has("ai.ask"), "no permission to use AI assistant")


def _mine(db, user):
    own = next((v for v in feishu_chat.binds(db).values() if v["user_id"] == user.id), None)
    return dict(enabled=feishu_chat.settings(db)["enabled"], bound=own is not None,
                approved=bool(own and own.get("approved_by")))


@router.get("/assistant/feishu")
def mine(db: DB, user: Me):
    _asker(db, user)
    return _mine(db, user)


@router.post("/assistant/feishu/code")
def code(db: DB, user: Me):
    _asker(db, user)
    if not feishu_chat.settings(db)["enabled"]:
        raise HTTPException(409, "feishu chat is off")
    return dict(code=feishu_chat.new_code(user.id), minutes=feishu_chat.CODE_SECONDS // 60)


@router.delete("/assistant/feishu")
def unbind(db: DB, user: Me):
    _asker(db, user)
    begin_sqlite_write(db)
    feishu_chat.unbind(db, user.id, user.id)
    db.commit()
    return _mine(db, user)
