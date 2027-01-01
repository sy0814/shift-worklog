"""两个独立事务争用最后一项管理员权限，不能用 rollback_case。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

from sqlalchemy import select

from app.db import SessionLocal
from app.models import User
from app.routers import users
from .test_account_limits import ok
from .test_company_5_accounts import account, change
from .test_repeat_submit import race


def test_competing_admin_changes(client, admin_h):
    uid = ok(client.get("/api/auth/me", headers=admin_h))["id"]
    other = account("demo_handover", True, True)
    for key in ("company_admin", "system_ops"):
        results = race(lambda: change(client, admin_h, uid, **{key: False}),
                       lambda: change(client, other.h, other.id, **{key: False}))
        assert sorted(r.status_code for r in results) == [204, 409]
        with SessionLocal() as db:
            survivor, = db.scalars(select(User.id).where(User.is_active, getattr(User, key))).all()
        # 失去权限的旧令牌不能重新授予自己。持有人可以再授予另一人。
        kept, lost, target = (admin_h, other.h, other.id) if survivor == uid else (other.h, admin_h, uid)
        assert change(client, lost, target, **{key: True}).status_code == 403
        ok(change(client, kept, target, **{key: True}))

    # 同时停用对方时，后获得锁的操作者已经被停用，不能继续执行。
    def disable(h, target):
        return client.patch(f"/api/users/{target}", headers=h, json={"is_active": False})
    result = race(lambda: disable(admin_h, other.id), lambda: disable(other.h, uid))
    assert sorted(r.status_code for r in result) in ([200, 401], [200, 403])
    with SessionLocal() as db:
        survivor, = db.scalars(select(User.id).where(User.is_active, User.system_ops, User.company_admin)).all()
    target = other.id if survivor == uid else uid
    ok(client.patch(f"/api/users/{target}", headers=admin_h if survivor == uid else other.h, json={"is_active": True}))


def test_revoked_while_waiting_for_lock(client, admin_h, monkeypatch):
    """旧请求已经通过登录检查，真正写入前还要重读权限。"""
    actor = account("demo_waiting", True, True)
    target = account("demo_recipient", False, True)
    waiting, resume = Event(), Event()
    lock = users._locked_admins

    def wait_before_lock(db, user, **kwargs):
        if user.id == actor.id:
            waiting.set()
            assert resume.wait(10)
        return lock(db, user, **kwargs)

    monkeypatch.setattr(users, "_locked_admins", wait_before_lock)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(change, client, actor.h, target.id, system_ops=True)
        try:
            assert waiting.wait(10)
            ok(change(client, admin_h, actor.id, system_ops=False))
        finally:
            resume.set()
        assert pending.result().status_code == 403
    with SessionLocal() as db:
        assert not db.get(User, target.id).is_ops
    # 本文件的请求用独立连接，不能让本例额外的持有人影响另一个用例。
    for uid in (actor.id, target.id):
        ok(client.patch(f"/api/users/{uid}", headers=admin_h, json={"is_active": False}))
