"""外部只读接口的授权和撤销。令牌只限定可用工具，业务权限每次重算。"""

from typing import Literal, get_args

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from . import audit, permissions
from .models import ApiKey, AppSetting, User, Worker

KEY = "api_access"
Tool = Literal["search_tasks", "equipment_history", "on_duty", "search_documents", "search_spares"]
TOOLS = get_args(Tool)


def enabled(db: Session) -> bool:
    row = db.get(AppSetting, KEY)
    return row is not None and row.value is True


def authorized(db: Session, user: User, *, sched=None) -> permissions.Who | None:
    if not user.is_active or user.must_change_password or (user.role == "admin" and not user.is_company_admin):
        return None
    if user.worker_id:
        worker = db.get(Worker, user.worker_id)
        if worker is None or not worker.is_active:
            return None
    w = permissions.who(db, user, sched=sched)
    return w if w.has("api.use") else None


def revoke(db: Session, condition, by: int | None, reason: str | None = None) -> None:
    rows = db.execute(delete(ApiKey).where(condition).returning(ApiKey.id, ApiKey.user_id))
    for row in rows:
        audit.log(db, user_id=by, action="delete", entity="api_key", entity_id=row.id,
                  old={"user_id": row.user_id}, extra={"reason": reason} if reason else None)


def revoke_on_move(db: Session, workers) -> None:
    # 与签发串行，即使调动前还没有令牌，也要等正在签发的事务结束。
    owners = db.scalars(select(User.id).where(User.worker_id.in_(workers)).order_by(User.id).with_for_update()).all()
    if owners:
        revoke(db, ApiKey.user_id.in_(owners), None, "plant changed")


def _table_identity(db: Session):
    if db.get_bind().dialect.name == "postgresql":
        return list(db.execute(text("SELECT relnamespace, oid FROM pg_class WHERE oid='api_keys'::regclass")).one())


def check_restore(db: Session) -> None:
    """restore.ps1 先改名旧 public 再整库恢复，命令行恢复没有网页状态文件。
    新表和所在模式的 OID 与备份中的不同。启动前撤销恢复出来的令牌，普通重启保留。
    """
    identity = _table_identity(db)
    if identity is None:
        return
    key = "api_keys_table"
    saved = db.get(AppSetting, key)
    if saved and saved.value == identity:
        return
    revoke(db, True, None, "database restored")
    if enabled(db):
        db.get(AppSetting, KEY).value = False
        audit.log(db, user_id=None, action="update", entity="setting", entity_id=KEY,
                  old=True, new=False, extra={"reason": "database restored"})
    db.merge(AppSetting(key=key, value=identity))
