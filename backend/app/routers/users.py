"""公司业务管理维护账号。独立管理员的两项授权只能分别由持有人交接。"""

import re
from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import app_settings, audit
from ..db import begin_sqlite_write, get_db
from ..models import ApiKey, AppSetting, User, Worker, utcnow
from ..schemas import PasswordReset, UserCreate, UserOut, UserUpdate
from ..security import get_session_user, hash_password, require_company_admin, require_ops

router = APIRouter(prefix="/api/users", tags=["users"])


def _locked_admins(db, actor, *, business=True):
    """锁定同一组账号后重读操作者和目标。不能用等锁前的权限授权、重设密码或停用。"""
    if not (actor.is_company_admin or actor.is_ops):
        raise HTTPException(403, "admin only")
    begin_sqlite_write(db)
    rows = db.scalars(select(User).where(User.role == "admin").order_by(User.id)
                      .with_for_update().execution_options(populate_existing=True)).all()
    if actor not in rows or not actor.is_active or actor.must_change_password or (business and not actor.is_company_admin):
        raise HTTPException(403, "permission denied")
    return rows


def _keep_both(db, admins):
    now = utcnow()

    def available(u):
        # 独立账号一律用户名密码登录。需改初始密码仍能登录，临时锁定期间不能接手。
        if not u.is_active or not u.username or u.username != u.username.strip():
            return False
        if not re.fullmatch(r"\$2[aby]\$(0[4-9]|[12][0-9]|3[01])\$[./A-Za-z0-9]{53}", u.password_hash):
            return False
        locked = u.locked_until
        if locked and (locked if locked.tzinfo else locked.replace(tzinfo=timezone.utc)) > now:
            return False
        return not u.worker_id or db.scalar(select(Worker.is_active).where(Worker.id == u.worker_id))

    active = [u for u in admins if available(u)]
    if not any(u.is_ops for u in active):
        raise HTTPException(409, "keep a system operator able to sign in")
    if not any(u.is_company_admin for u in active):
        raise HTTPException(409, "keep a company administrator able to sign in")


def _account(db, actor, user_id):
    admins = _locked_admins(db, actor)
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404)
    # 重设密码等于能以对方身份登录。停用、删除和重新启用也不能绕过运维授权。
    if u.is_ops and not actor.is_ops:
        raise HTTPException(403, "system operations access required")
    return u, admins


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_company_admin)):
    return db.scalars(select(User).order_by(User.role, User.team_id, User.username)).all()


@router.get("/admins")
def admin_names(db: Session = Depends(get_db), _: User = Depends(require_ops)):
    """仅运维交接权限时只给独立账号的标识、启用状态和两项权限。"""
    return db.execute(select(User.id, User.username, User.full_name, User.is_active, User.system_ops, User.company_admin)
                      .where(User.role == "admin").order_by(User.username)).mappings().all()


class AdminChange(BaseModel, extra="forbid"):
    system_ops: StrictBool | None = None
    company_admin: StrictBool | None = None


@router.patch("/{user_id}/admin", status_code=204)
def change_access(user_id: int, body: AdminChange, db: Session = Depends(get_db),
                  admin: User = Depends(get_session_user)):
    admins = _locked_admins(db, admin, business=False)
    changes = body.model_dump(exclude_none=True)
    if not changes or ("system_ops" in changes and not admin.is_ops) or ("company_admin" in changes and not admin.is_company_admin):
        raise HTTPException(403, "cannot grant or revoke administrator access you do not hold")
    u = next((row for row in admins if row.id == user_id), None)
    if u is None:
        raise HTTPException(404)
    audit.log_changes(db, u, changes, user_id=admin.id, entity="user", entity_id=u.id)
    if False in changes.values():
        _keep_both(db, admins)
    if not (u.is_ops or u.is_company_admin):
        raise HTTPException(400, "choose at least one administrator permission")
    db.commit()


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    """新建系统管理员账号。"""
    _locked_admins(db, admin)
    # 旧网页两项都不传，按创建人持有的权限开通。只传一项时不擅自加另一项。
    legacy = not (body.model_fields_set & {"system_ops", "company_admin"})
    ops = admin.is_ops if legacy else body.system_ops
    company = legacy or body.company_admin
    if ops and not admin.is_ops:
        raise HTTPException(403, "cannot grant or revoke administrator access you do not hold")
    if not (ops or company):
        raise HTTPException(400, "choose at least one administrator permission")
    if db.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(status.HTTP_409_CONFLICT, "username exists")
    u = User(username=body.username, password_hash=hash_password(body.password),
             full_name=body.full_name, role="admin", lang=body.lang, system_ops=ops, company_admin=company)
    db.add(u)
    db.flush()
    audit.log(db, user_id=admin.id, action="create", entity="user", entity_id=u.id,
              new={"username": u.username, "full_name": u.full_name, "role": u.role,
                   "system_ops": u.system_ops, "company_admin": u.company_admin})
    db.commit()
    return u


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db),
                admin: User = Depends(require_company_admin)):
    u, admins = _account(db, admin, user_id)
    changes = body.model_dump(exclude_none=True)
    if u.id == admin.id and changes.get("is_active") is False:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "cannot demote or disable yourself")
    if u.worker_id:
        changes.pop("full_name", None)  # 名字以名册为准
    audit.log_changes(db, u, changes, user_id=admin.id, entity="user", entity_id=u.id)
    if u.role == "admin" and changes.get("is_active") is False:
        _keep_both(db, admins)
    db.commit()
    return u


@router.delete("/{user_id}", status_code=204)
def delete_user(user_id: int, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    """删除管理员账号：只有没用过的（没登录过、没留下任何记录）。名册里的人的账号在员工名册里随人一起删。"""
    from .. import usage

    u, admins = _account(db, admin, user_id)
    if u.id == admin.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "cannot demote or disable yourself")
    if u.worker_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "delete the worker in the roster instead")
    if u.role == "admin":
        _keep_both(db, [other for other in admins if other != u])
    refs = usage.user_refs(db, u.id)
    if u.last_login_at is not None:
        refs["login"] = 1
    if refs:
        raise HTTPException(status.HTTP_409_CONFLICT, "user in use: " + ",".join(sorted(refs)))
    audit.log(db, user_id=admin.id, action="delete", entity="user", entity_id=u.id,
              old={"username": u.username, "full_name": u.full_name, "role": u.role,
                   "system_ops": u.system_ops, "company_admin": u.company_admin})
    db.delete(u)
    db.commit()


@router.post("/{user_id}/reset-password", status_code=204)
def reset_password(user_id: int, body: PasswordReset, db: Session = Depends(get_db),
                   admin: User = Depends(require_company_admin)):
    from .auth import check_secret

    u, _ = _account(db, admin, user_id)
    check_secret(db, u, body.password)  # 以前一律要求 6 位：给点头像登录的成员设 4 位密码会报「请求失败」
    u.password_hash = hash_password(body.password)
    u.failed_logins, u.locked_until = 0, None
    u.must_change_password = u.id != admin.id  # 别人重设的密码：登录后必须先改
    audit.log(db, user_id=admin.id, action="reset_password", entity="user", entity_id=u.id)
    db.commit()


@router.post("/{user_id}/unlock", status_code=204)
def unlock(user_id: int, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    u, _ = _account(db, admin, user_id)
    u.failed_logins, u.locked_until = 0, None
    audit.log(db, user_id=admin.id, action="unlock", entity="user", entity_id=u.id)
    db.commit()


class Relink(BaseModel):
    worker_id: int


@router.put("/{user_id}/worker", response_model=UserOut)
def relink(user_id: int, body: Relink, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    """把账号改关联到名册里的另一个人（例如原来的班长账号关联到名册里真正的那个人，账号用过的记录都跟着走；
    原来那条名册记录请自行停用或删除）。那个人在名册里设成班长时自动开了账号、还没用过的话，那个空账号自动删掉；
    用过的不能顶掉（409）。"""
    from .. import api_keys, usage

    begin_sqlite_write(db)
    u = db.get(User, user_id, with_for_update=True)
    w = db.get(Worker, body.worker_id)
    if u is None or w is None or u.role == "admin":
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    other = db.scalar(select(User).where(User.worker_id == w.id).with_for_update())
    if other is not None and other.id != u.id:
        if other.role == "admin" or other.last_login_at is not None or usage.user_refs(db, other.id):
            raise HTTPException(status.HTTP_409_CONFLICT, "worker already has an account")
        audit.log(db, user_id=admin.id, action="delete", entity="user", entity_id=other.id,
                  old={"username": other.username, "worker_id": w.id, "reason": "relink"})
        db.delete(other)
        db.flush()
    old = u.worker_id
    if old != w.id:
        api_keys.revoke(db, ApiKey.user_id == u.id, admin.id, "relink")
    u.worker_id, u.full_name, u.team_id = w.id, w.name, w.team_id
    audit.log(db, user_id=admin.id, action="update", entity="user", entity_id=u.id, field="worker_id",
              old=old, new=w.id)
    db.commit()
    return u


# ---------------- 新员工默认密码 ----------------
class DefaultPassword(BaseModel):
    password: str
    show_on_login: bool = True  # 登录页写出默认密码（GET /api/auth/login-hint）


@router.get("/default-password", response_model=DefaultPassword)
def get_default_password(db: Session = Depends(get_db), _: User = Depends(require_company_admin)):
    return DefaultPassword(password=app_settings.default_password(db), show_on_login=app_settings.show_default_password(db))


@router.put("/default-password", response_model=DefaultPassword)
def put_default_password(body: DefaultPassword, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    """新员工开账号时用的默认密码（至少 6 位，班组账号和个人账号都能用）；登录后会被要求改掉。"""
    pw = body.password.strip()
    if len(pw) < 6:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "password must be at least 6 characters")
    row = db.get(AppSetting, app_settings.DEFAULT_PASSWORD_KEY)
    changed = row is None or row.value != pw
    if row is None:
        db.add(AppSetting(key=app_settings.DEFAULT_PASSWORD_KEY, value=pw))
    else:
        row.value = pw
    if changed:
        audit.log(db, user_id=admin.id, action="update", entity="setting", entity_id="default_password",
                  field="default_password")  # 不记密码本身
    if body.show_on_login != app_settings.show_default_password(db):
        srow = db.get(AppSetting, app_settings.SHOW_DEFAULT_PASSWORD_KEY)
        if srow is None:
            db.add(AppSetting(key=app_settings.SHOW_DEFAULT_PASSWORD_KEY, value=body.show_on_login))
        else:
            srow.value = body.show_on_login
        audit.log(db, user_id=admin.id, action="update", entity="setting", entity_id="default_password",
                  field="show_on_login", old=not body.show_on_login, new=body.show_on_login)
    db.commit()
    return DefaultPassword(password=pw, show_on_login=body.show_on_login)
