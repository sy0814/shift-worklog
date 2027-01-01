"""两类独立管理员的交接、账号保护和旧登录状态。"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import permissions
from app.db import SessionLocal
from app.models import AuditLog, User, Worker, utcnow
from app.security import create_token
from .conftest import login
from .test_account_limits import HEAD, ok, role_id, upload
from .test_plant_scope import factory, person


def account(name, ops, company):
    with SessionLocal.begin() as db:
        pw = db.scalar(select(User.password_hash).where(User.username == "admin"))
        u = User(username=name, full_name=name, password_hash=pw, role="admin",
                 system_ops=ops, company_admin=company)
        db.add(u)
        db.flush()
        return SimpleNamespace(id=u.id, h={"Authorization": "Bearer " + create_token(u)})


@pytest.fixture
def split(rollback_case):
    return account("demo_ops", True, False), account("demo_business", False, True)


def change(client, headers, uid, **values):
    return client.patch(f"/api/users/{uid}/admin", headers=headers, json=values)


def test_old_client_token_and_independent_grants(client, admin_h, leader_h, split):
    ops, company = split
    me = "/api/auth/me"
    old = ok(client.get(me, headers=admin_h))
    assert old["role"] == "admin" and old["system_ops"] and old["company_admin"]
    assert set(old["perms"].values()) == {"all"}
    assert not {"system_ops", "company_admin"} & permissions.PERMS.keys()
    op = ok(client.get(me, headers=ops.h))
    assert op["role"] == "admin" and op["system_ops"] and not op["company_admin"]
    assert set(op["perms"].values()) == {"none"} and not op["can_switch_dept"]
    assert ok(client.get("/api/teams", headers=ops.h)) == []
    assert ok(client.patch(me, headers=ops.h, json=dict(lang="sr")))["lang"] == "sr"
    biz = ok(client.get(me, headers=company.h))
    assert not biz["system_ops"] and biz["company_admin"]
    assert biz["perms"] == old["perms"] and biz["can_switch_dept"]
    staff = ok(client.get(me, headers=leader_h))
    assert not staff["system_ops"] and not staff["company_admin"]
    assert change(client, leader_h, old["id"], system_ops=False).status_code == 403
    assert change(client, admin_h, staff["id"], company_admin=True).status_code == 404
    assert change(client, admin_h, ops.id, system_ops=1).status_code == 422
    assert change(client, admin_h, ops.id, company_admin=True, role="staff").status_code == 422
    assert change(client, admin_h, ops.id, system_ops=False).status_code == 400
    for user, key in [(ops, "company_admin"), (company, "system_ops")]:
        for uid, grant in [(user.id, True), (old["id"], False)]:
            r = change(client, user.h, uid, **{key: grant})
            assert r.status_code == 403 and "do not hold" in r.json()["detail"]
        assert change(client, user.h, user.id, system_ops=True, company_admin=True).status_code == 403
    # 两人只能分别交接自己那项。全程沿用原令牌，收回后下一次请求立即失效。
    uid = old["id"]
    for holder, key, path in [(ops, "system_ops", "/api/alerts"), (company, "company_admin", "/api/users")]:
        assert change(client, holder.h, uid, **{key: False}).status_code == 204
        assert not ok(client.get(me, headers=admin_h))[key]
        assert client.get(path, headers=admin_h).status_code == 403
        assert change(client, admin_h, uid, **{key: True}).status_code == 403
        assert change(client, holder.h, uid, **{key: True}).status_code == 204
        ok(client.get(path, headers=admin_h))
        assert ok(client.get(me, headers=admin_h))[key]
    with SessionLocal() as db:
        events = db.execute(select(AuditLog.user_id, AuditLog.field, AuditLog.new_value).where(
            AuditLog.entity == "user", AuditLog.entity_id == str(uid), AuditLog.field.in_(("company_admin", "system_ops"))
        ).order_by(AuditLog.id)).all()
        assert events == [(user.id, key, value) for user, key in [(ops, "system_ops"), (company, "company_admin")]
                          for value in ("false", "true")]


def test_create_account_and_protect_credentials(client, admin_h, leader_h, split):
    ops, biz = split
    new = dict(username="demo_dual", full_name="示例用户", role="admin", password="demo_pw123")
    dual = ok(client.post("/api/users", headers=admin_h, json=new))
    assert dual["system_ops"] and dual["company_admin"]
    assert client.post("/api/users", headers=ops.h, json=new).status_code == 403
    new["username"] = "demo_manager"
    assert client.post("/api/users", headers=biz.h, json=new | dict(system_ops=True)).status_code == 403
    assert client.post("/api/users", headers=admin_h, json=new | dict(system_ops=False, company_admin=False)).status_code == 400
    assert client.post("/api/users", headers=admin_h, json=new | dict(system_ops="true")).status_code == 422
    for key, omitted in [("system_ops", "company_admin"), ("company_admin", "system_ops")]:
        only = ok(client.post("/api/users", headers=admin_h, json=new | {"username": "demo_" + key, key: True}))
        assert only[key] and not only[omitted]
    # 旧网页只传 role。只有业务管理的人不能靠省略运维选项拿到运维。
    created = ok(client.post("/api/users", headers=biz.h, json=new))
    assert created["company_admin"] and not created["system_ops"]
    h = login(client, new["username"], new["password"])
    assert client.get("/api/settings/llm", headers=h).status_code == 403
    new["username"] = "demo_operator"
    op = ok(client.post("/api/users", headers=admin_h, json=new | dict(system_ops=True, company_admin=False)))
    assert not op["company_admin"] and op["system_ops"]
    assert client.get("/api/users", headers=ops.h).status_code == 403
    assert client.get("/api/users/admins", headers=leader_h).status_code == 403
    assert client.get("/api/users/admins", headers=biz.h).status_code == 403
    listing = ok(client.get("/api/users/admins", headers=ops.h))
    assert all(set(u) == {"id", "username", "full_name", "is_active", "system_ops", "company_admin"} for u in listing)
    assert {u["id"] for u in listing} == {u["id"] for u in ok(client.get("/api/users", headers=biz.h)) if u["role"] == "admin"}
    for who, uid in [(biz, op["id"]), (biz, dual["id"]), (ops, created["id"]), (ops, ops.id)]:
        url = f"/api/users/{uid}"
        assert client.post(url + "/reset-password", headers=who.h, json={"password": "demo_changed"}).status_code == 403
        assert client.post(url + "/unlock", headers=who.h).status_code == 403
        assert client.patch(url, headers=who.h, json={"is_active": False}).status_code == 403
        assert client.delete(url, headers=who.h).status_code == 403
    # 旧账号更新接口不处理角色和两项授权。个人资料也不能给自己加权。
    for url in [f"/api/users/{biz.id}", "/api/auth/me"]:
        data = ok(client.patch(url, headers=biz.h, json={"system_ops": True, "role": "staff", "company_admin": False}))
        assert data["role"] == "admin" and data["company_admin"] and not data["system_ops"]
    ok(client.patch(f"/api/users/{op['id']}", headers=admin_h, json={"is_active": False}))
    assert client.patch(f"/api/users/{op['id']}", headers=biz.h, json={"is_active": True}).status_code == 403
    assert client.delete(f"/api/users/{op['id']}", headers=admin_h).status_code == 204
    assert client.post(f"/api/users/{created['id']}/reset-password", headers=biz.h, json={"password": "demo_updated"}).status_code == 204
    assert client.get("/api/users", headers=h).status_code == 403
    assert client.post("/api/auth/change-password", headers=ops.h, json=dict(
        old_password="admin123", new_password="demo_changed")).status_code == 204
    assert ok(client.get("/api/auth/me", headers=login(client, "demo_ops", "demo_changed")))["system_ops"]


@pytest.mark.parametrize("key", ["system_ops", "company_admin"])
def test_last_login_capable_holder(client, admin_h, rollback_case, key):
    uid = ok(client.get("/api/auth/me", headers=admin_h))["id"]
    other = account("demo_second", True, True)
    url = f"/api/users/{other.id}"
    # 另一个账号处于停用、临时锁定或登录资料损坏状态，均不能接手。
    with SessionLocal() as db:
        good = db.get(User, other.id).password_hash
    for enabled, lock, pw in [(False, None, good), (True, utcnow() + timedelta(minutes=9), good), (True, None, "!")]:
        with SessionLocal.begin() as db:
            u = db.get(User, other.id)
            u.is_active, u.locked_until, u.password_hash = enabled, lock, pw
        r = change(client, admin_h, uid, **{key: False})
        assert r.status_code == 409 and "able to sign in" in r.json()["detail"]
        assert ok(client.get("/api/auth/me", headers=admin_h))[key]
    # 重置后能登录，首次改密前不能接管他人。管理员本人的旧令牌不因临时登录锁定失效，
    # 但在锁定期间不能停用、删除或收回唯一能登录的那个人。
    ok(client.post(url + "/reset-password", headers=admin_h, json={"password": "demo_updated"}))
    assert change(client, other.h, uid, **{key: False}).status_code == 403
    with SessionLocal.begin() as db:
        db.get(User, uid).locked_until = utcnow() + timedelta(minutes=10)
    assert client.patch(url, headers=admin_h, json={"is_active": False}).status_code == 409
    assert client.delete(url, headers=admin_h).status_code == 409
    assert change(client, admin_h, other.id, **{key: False}).status_code == 409
    assert change(client, admin_h, uid, **{key: False}).status_code == 204
    h = login(client, "demo_second", "demo_updated")
    assert ok(client.get("/api/auth/me", headers=h))["must_change_password"]
    ok(client.post("/api/auth/change-password", headers=h, json={"old_password": "demo_updated", "new_password": "demo_final"}))
    ok(change(client, h, uid, **{key: True}))


def test_roster_and_relink_cannot_demote_or_replace_admin(client, admin_h, factory):
    a, _, b, _, _ = factory
    uid = account("demo_unused", True, True).id  # 未使用过，不能靠登录历史兜底
    # 兼容异常旧数据。独立管理员即便被关联到名册，也不能从这条路改角色、停用或顶掉账号。
    with SessionLocal.begin() as db:
        w = Worker(name="示例员工", employee_no="DEMO8", team_id=a.team)
        db.add(w)
        db.flush()
        db.get(User, uid).worker_id = w.id
        wid = w.id
    ordinary = person(b.team)
    path = f"/api/workers/{wid}"
    for unit in (a, b):
        for changes in [dict(is_active=False), dict(team_id=b.team), dict(role_id=role_id(client, admin_h, "leader"))]:
            assert client.patch(path, headers=unit.h, json=changes).status_code == 403
        assert client.put(path + "/account", headers=unit.h, json=dict(is_active=False, password="demo_pw")).status_code == 403
        assert client.put(path + "/schedule", headers=unit.h, json=dict(
            effective_from="2027-01-01", team_id=unit.team)).status_code == 403
        assert client.delete(path + "/schedule/2027-01-01", headers=unit.h).status_code == 403
        assert client.delete(path, headers=unit.h).status_code == 403
        assert client.put(f"/api/users/{uid}/worker", headers=unit.h, json=dict(worker_id=ordinary.id)).status_code == 404
        assert client.put(f"/api/users/{ordinary.uid}/worker", headers=unit.h, json=dict(worker_id=wid)).status_code == 409
        res = upload(client, unit.h, HEAD, ["DEMO8", "示例员工", "否"])
        assert res["errors"] and not res["updated"]
    with SessionLocal() as db:
        u = db.get(User, uid)
        assert u.worker_id == wid and u.is_active and u.is_ops and u.is_company_admin
        assert db.get(Worker, wid).is_active and db.get(Worker, wid).team_id == a.team
