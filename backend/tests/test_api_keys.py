"""个人令牌与只读外部接口。所有人员、设备和资料都是虚构的。"""

import hashlib
import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select, text
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import api_keys, api_privacy, assistant, migrate, permissions, usage
from app.db import SessionLocal
from app.main import app
from app.models import (
    ApiKey, AreaAdmin, AuditLog, Department, Equipment, EquipmentDoc, EquipmentDocChunk, EquipmentPart,
    Plant, Role, SparePart, TaskEquipment, Team, User, Worker, Workshop, utcnow,
)
from app.routers import api_keys as key_routes, ext, wincc_out
from app.schedule_service import load_schedule, local_now
from .test_account_limits import custom, ok
from .test_assistant import _task
from .test_company_4 import approve, call, loan, pair
from .test_company_5_accounts import account
from .test_migrations import engine
from .test_plant_scope import at, factory, person
from .test_repeat_submit import race

KEYS = "/api/api-keys"
EXT = "/api/ext/v1"
TOOLS = ["search_tasks", "equipment_history", "on_duty", "search_documents", "search_spares"]
BODY = dict(name="Test CLI", tools=TOOLS, days=30)
ROUTES = ["tasks", "equipment-history?equipment=PU-101", "on-duty", "documents?query=motor", "spares?keyword=motor"]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(ext, "_requests", OrderedDict())
    monkeypatch.setattr(ext, "_failures", OrderedDict())


def switch(client, h, enabled=True):
    return client.put(KEYS + "/settings", headers=h, json={"enabled": enabled})


@pytest.fixture
def issue(client, admin_h, rollback_case):
    ok(switch(client, admin_h))

    def create(h=admin_h, **kw):
        r = client.post(KEYS, headers=h, json=BODY | kw)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
        return r.json()
    return create


def bearer(row):
    return {"Authorization": "Bearer " + row["token"]}


def query(client, h, path, **params):
    r = client.get(EXT + "/" + path, headers=h, params=params)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json() if path == "me" else r.json()["data"]


def invalid(client, h):
    r = client.get(EXT + "/me", headers=h)
    assert r.status_code == 401 and r.json() == {"detail": "invalid token"}
    assert r.headers["www-authenticate"] == "Bearer"


def grant(**changes):
    with SessionLocal.begin() as db:
        r = db.scalar(select(Role).filter_by(code="leader"))
        r.permissions = r.permissions | changes


def test_0110_upgrade_downgrade(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as c:
        cfg.attributes["connection"] = c
        command.upgrade(cfg, "0109")
        old = c.execute(text("SELECT id, permissions FROM roles ORDER BY id")).all()
        command.upgrade(cfg, "0110")
        assert not [d for d in migrate.schema_diff(c) if "api_keys" in str(d)]  # 只看这一步，以后的迁移不影响
        assert inspect(c).get_foreign_keys("api_keys")[0]["referred_table"] == "users"
        assert inspect(c).get_unique_constraints("api_keys")[0]["column_names"] == ["digest"]
        assert c.execute(text("SELECT id, permissions FROM roles ORDER BY id")).all() == old
        c.execute(text("INSERT INTO app_settings (key, value) VALUES ('api_access', 'true')"))
        command.downgrade(cfg, "0109")
        assert "api_keys" not in inspect(c).get_table_names()
        assert not c.scalar(text("SELECT count(*) FROM app_settings WHERE key='api_access'"))
        assert migrate.current_revision(c) == "0109"
        command.upgrade(cfg, "head")
        assert migrate.schema_diff(c) == []


def test_defaults_and_switch(client, admin_h, leader_h, rollback_case):
    assert permissions.GROUPS["ai"]["api.use"] == ("none", "dept", "plant", "all")
    assert permissions.normalize({})["api.use"] == "none"
    assert all(row[4]["api.use"] == "none" for row in permissions.BUILTIN_ROLES)
    for scope in ("plant", "all"):
        assert not permissions.factory_wide({"api.use": scope})
        assert not permissions.factory_wide({"api.use": scope}, ignore=set())
    assert ok(client.get(KEYS, headers=leader_h)) == dict(
        enabled=False, can_manage=False, can_create=False, tools=TOOLS, items=[])
    info = ok(client.get(KEYS, headers=admin_h))
    assert info["can_manage"] and info["can_create"] and not info["enabled"]
    for path in ["me", *ROUTES]:
        r = client.get(EXT + "/" + path)
        assert r.status_code == 403 and r.json() == {"detail": "external api is off"}
    assert client.post(KEYS, headers=admin_h, json=BODY).status_code == 403
    ops, biz = account("demo_ops", True, False), account("demo_biz", False, True)
    for h in (leader_h, biz.h):
        assert switch(client, h).status_code == 403
    ok(switch(client, ops.h))
    assert client.get(KEYS + "/all", headers=leader_h).status_code == 403
    for h in (ops.h, leader_h):
        assert not ok(client.get(KEYS, headers=h))["can_create"]
        assert client.post(KEYS, headers=h, json=BODY).status_code == 403
    assert ok(client.get(KEYS, headers=ops.h))["can_manage"]
    row = ok(client.post(KEYS, headers=biz.h, json=BODY))
    h = bearer(row)
    assert query(client, h, "me")["names_hidden"]
    ok(switch(client, ops.h, False))
    assert client.get(EXT + "/me", headers=h).status_code == 403
    ok(switch(client, ops.h))
    # 仅运维能管理其他账号的令牌，不能持原业务令牌继续读。
    with SessionLocal.begin() as db:
        u = db.get(User, biz.id)
        u.system_ops, u.company_admin = True, False
    invalid(client, h)
    assert not ok(client.get(KEYS + "/all", headers=ops.h))[0]["active"]
    assert client.delete(f"{KEYS}/{row['id']}", headers=ops.h).status_code == 204


def test_token_isolation_lifetime_and_audit(client, admin_h, leader_h, issue):
    grant(**{"api.use": "dept"})
    row = issue(leader_h, tools=["search_tasks", "search_tasks"], days=90)
    token = row["token"]
    assert re.fullmatch(r"mka_[a-zA-Z0-9_-]{43}", token)
    assert row["hint"] == token[-4:] and row["tools"] == ["search_tasks"]
    assert set(row) == {"id", "name", "hint", "tools", "created_at", "expires_at", "last_used_at", "last_ip", "token"}
    created, expires = (datetime.fromisoformat(row[k]) for k in ("created_at", "expires_at"))
    assert created.utcoffset() == expires.utcoffset() == timedelta(0) and expires - created == timedelta(days=90)
    assert row["last_used_at"] is row["last_ip"] is None
    h = bearer(row)
    for headers in ({}, admin_h, leader_h, {"Authorization": "Basic " + token}, bearer({"token": "mka_" + "A" * 43})):
        invalid(client, headers)
    for path in ("/api/auth/me", "/api/tasks", KEYS, "/api/wincc-out/v1/status"):
        assert client.get(path, headers=h).status_code == 401
    assert not ok(client.get(KEYS, headers=admin_h))["items"]
    with SessionLocal() as db:
        key = db.get(ApiKey, row["id"])
        uid, digest = key.user_id, key.digest
        assert digest == hashlib.sha256(token.encode()).hexdigest()
        assert usage.user_refs(db, uid)["api_keys"] == 1
        count = db.scalar(select(func.count(AuditLog.id)))
    me = query(client, h, "me", lang="en")
    assert set(me) == {"tools", "department_id", "departments", "names_hidden", "expires_at"}
    assert me["tools"] == row["tools"] and me["expires_at"] == row["expires_at"]
    assert me["departments"] == [{"id": me["department_id"], "name": "Default workshop"}]
    query(client, h, "tasks")
    for path in ROUTES[1:]:
        assert client.get(EXT + "/" + path, headers=h).status_code == 403
    mine = ok(client.get(KEYS, headers=leader_h))["items"][0]
    assert "token" not in mine and "digest" not in mine
    assert datetime.fromisoformat(mine["last_used_at"]).utcoffset() == timedelta(0)
    all_keys = ok(client.get(KEYS + "/all", headers=admin_h))
    assert all_keys == [mine | dict(user_id=uid, user_name="t1_leader1", active=True)]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AuditLog.id))) == count
    assert client.delete(f"{KEYS}/{row['id']}", headers=leader_h).status_code == 204
    invalid(client, h)
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where((AuditLog.entity == "api_key") | (AuditLog.entity_id == "api_access"))).all()
        assert {x.action for x in logs} == {"create", "delete", "update"}
        raw = str([vars(x) for x in logs])
        assert token not in raw and digest not in raw


def test_validation_limit_and_ownership(client, admin_h, leader_h, issue):
    for bad in (dict(days=0), dict(days=31), dict(name=" "), dict(name="a" * 81), dict(tools=[]),
                dict(tools=["worker_work"]), dict(tools=["search_tasks", "past_cases"]), dict(user_id=1)):
        assert client.post(KEYS, headers=admin_h, json=BODY | bad).status_code == 422
    row = issue(days=365)
    for _ in range(9):
        issue(days=180)
    assert client.post(KEYS, headers=admin_h, json=BODY).status_code == 409
    assert client.delete(f"{KEYS}/{row['id']}", headers=leader_h).status_code == 403
    assert client.delete(f"{KEYS}/{row['id']}", headers=account("test_biz", False, True).h).status_code == 204
    assert issue()["id"] > row["id"]


def test_immediate_recheck(client, admin_h, leader_h, issue):
    grant(**{"api.use": "dept"})
    row = issue(leader_h)
    h = bearer(row)
    with SessionLocal.begin() as db:
        key = db.get(ApiKey, row["id"])
        uid = key.user_id
        key.expires_at = utcnow() - timedelta(seconds=1)
    invalid(client, h)
    with SessionLocal.begin() as db:
        db.get(ApiKey, row["id"]).expires_at = utcnow() + timedelta(days=1)
    for field, value in [("is_active", False), ("must_change_password", True)]:
        with SessionLocal.begin() as db:
            setattr(db.get(User, uid), field, value)
        invalid(client, h)
        assert not ok(client.get(KEYS + "/all", headers=admin_h))[0]["active"]
        with SessionLocal.begin() as db:
            setattr(db.get(User, uid), field, not value)
        query(client, h, "me")
    grant(**{"api.use": "none"})
    invalid(client, h)
    mine = ok(client.get(KEYS, headers=leader_h))
    assert not mine["can_create"] and len(mine["items"]) == 1
    assert not ok(client.get(KEYS + "/all", headers=admin_h))[0]["active"]
    assert client.delete(f"{KEYS}/{row['id']}", headers=leader_h).status_code == 204


def test_strict_parameters(client, issue):
    h = bearer(issue())
    for path in ("tasks?worker=example", "me?lang=de", "me?username=1", "tasks?limit=41",
                 "tasks?limit=0", "tasks?status=invalid", "tasks?kind=test", "tasks?date_from=2026-02-30",
                 "tasks?limit=2&limit=4", "tasks?keyword=" + "x" * 101, "equipment-history",
                 "equipment-history?equipment=p&days=6", "equipment-history?equipment=p&days=1096",
                 "on-duty?which=last", "documents", "documents?query=%20", "spares", "spares?keyword=x&company=true"):
        res = client.get(EXT + "/" + path, headers=h)
        assert res.status_code == 422 and res.json() == {"detail": "invalid query"}, path
    for path in ROUTES:
        assert client.post(EXT + "/" + path, headers=h).status_code == 405
    query(client, h, "tasks", limit=40, status="open", kind="fault", date_from="2026-12-01", date_to="2027-01-31",
          overdue_only=True, team="Demo", lang="sr")


def test_departments_and_acting(client, admin_h, factory, issue):
    a, b, c, manager, _ = factory
    h = bearer(issue(manager.h))
    assert [d["id"] for d in query(client, h, "me")["departments"]] == [a.dept, b.dept]
    assert query(client, at(h, b), "me")["department_id"] == b.dept
    for header in ("", "abc", str(c.dept), "2147483648", "9999999"):
        for path in ["me", *ROUTES]:
            r = client.get(EXT + "/" + path, headers=h | {"X-Department": header})
            assert r.status_code == 403 and r.json()["detail"] == "not your department"
    # api.use=all 不赋予单位切换。获任命后，须先按本次请求头进入代管单位。
    local = person(a.team, custom(client, admin_h, **{"api.use": "all", "task.view": "dept"}))
    key = bearer(issue(local.h))
    assert client.get(EXT + "/me", headers=at(key, b)).status_code == 403
    with SessionLocal.begin() as db:
        db.add(AreaAdmin(user_id=local.uid, workshop_id=b.shop))
        _task(db, b.team, [], content="borrowed work")
    assert query(client, at(key, b), "tasks")["total"] == 1
    assert not query(client, key, "tasks")["items"]
    assert {x["id"] for x in query(client, key, "me")["departments"]} == {a.dept, b.dept}
    root = bearer(issue())
    with SessionLocal.begin() as db:
        db.get(Department, b.dept).is_active = False
        db.get(Plant, c.plant).enabled = False
    for unit in (b, c):
        assert client.get(EXT + "/me", headers=at(root, unit)).status_code == 403
        assert unit.dept not in {d["id"] for d in query(client, root, "me")["departments"]}


def test_no_current_unit_and_api_scope(client, admin_h, factory, issue):
    a, b, c, _, _ = factory
    role = custom(client, admin_h, **{"api.use": "dept", "task.view": "all"})
    local = person(a.team, role)
    h = bearer(issue(local.h))
    assert [d["id"] for d in query(client, h, "me")["departments"]] == [a.dept]
    assert client.get(EXT + "/tasks", headers=at(h, b)).status_code == 403
    with SessionLocal.begin() as db:
        db.get(Role, role).permissions = {"api.use": "plant", "task.view": "all"}
    assert query(client, at(h, b), "me")["department_id"] == b.dept
    assert client.get(EXT + "/me", headers=at(h, c)).status_code == 403
    direct = person(role=custom(client, admin_h, **{"api.use": "all"}))
    with SessionLocal.begin() as db:
        db.add(AreaAdmin(user_id=direct.uid, workshop_id=b.shop))
    other = bearer(issue(direct.h))
    me = query(client, other, "me")
    assert me["department_id"] is None and [d["id"] for d in me["departments"]] == [b.dept]
    assert client.get(EXT + "/on-duty", headers=other).status_code == 403
    query(client, at(other, b), "on-duty")
    root = bearer(issue())
    first = query(client, root, "me")["department_id"]
    with SessionLocal.begin() as db:
        db.get(Plant, db.get(Department, first).plant_id).enabled = False
    assert query(client, root, "me")["department_id"] not in {None, first}


def device(db, dept, code, title="Motor manual", filename="demo.txt", content="motor"):
    e = Equipment(department_id=dept, code=code, name_zh="泵", source_lang="zh", created_by=1, updated_by=1)
    db.add(e)
    db.flush()
    doc = EquipmentDoc(equipment_id=e.id, title=title, filename=filename, path="demo.txt", content_type="text/plain",
                       text_status="ok", size=len(content), created_by=1)
    db.add(doc)
    db.flush()
    db.add(EquipmentDocChunk(doc_id=doc.id, seq=0, page=1, text=content))
    return e.id


def test_web_scopes_for_tasks_documents_history_and_spares(client, factory, admin_h, issue):
    a, b, c, manager, _ = factory
    with SessionLocal.begin() as db:
        for unit, tag in ((a, "ONE"), (b, "TWO"), (c, "THREE")):
            eid = device(db, unit.dept, tag, title=tag)
            _task(db, unit.team, [], equipment_id=eid, content=tag)
            db.add(SparePart(code=tag, name_zh="motor", department_id=unit.dept, created_by=1, updated_by=1))
            unit.eid = eid
    restricted = person(a.team, custom(client, admin_h, **{"api.use": "dept", "equipment.view": "none"}))
    h = bearer(issue(restricted.h))
    assert client.get(f"/api/equipment/{a.eid}/docs", headers=restricted.h).status_code == 403
    assert query(client, h, "documents", query="motor")["results"] == []
    assert query(client, h, "tasks")["items"] and "equipment" not in query(client, h, "tasks")["items"][0]
    for url, path in ((f"/api/equipment-stats/{a.eid}/timeline", "equipment-history?equipment=ONE"),
                      ("/api/spares", "spares?keyword=motor")):
        assert client.get(url, headers=restricted.h).status_code == client.get(EXT + "/" + path, headers=h).status_code == 403
    # 仅凭本人参与能看这一台设备的资料，仍不能看时间线，不能扩展到其他设备。
    with SessionLocal.begin() as db:
        _task(db, a.team, [db.get(Worker, restricted.id)], equipment_id=a.eid)
    assert client.get(f"/api/equipment/{a.eid}/docs", headers=restricted.h).status_code == 200
    assert [r["doc"] for r in query(client, h, "documents", query="motor")["results"]] == ["ONE"]
    assert client.get(EXT + "/equipment-history?equipment=ONE", headers=h).status_code == 403

    local = person(a.team, custom(client, admin_h, **{"api.use": "all", "task.view": "dept"}))
    key = bearer(issue(local.h))
    assert {r["doc"] for r in query(client, key, "documents", query="motor")["results"]} == {"ONE", "TWO"}
    assert client.get(f"/api/equipment-stats/{b.eid}/timeline", headers=local.h).status_code == 403
    assert client.get(EXT + "/equipment-history?equipment=TWO", headers=key).status_code == 403
    assert "equipment" not in query(client, key, "equipment-history", equipment="THREE")
    assert query(client, key, "equipment-history", equipment="ONE")["equipment"][0]["tasks_total"] == 2
    assert query(client, key, "tasks", keyword="TWO")["total"] == 0

    key = bearer(issue(manager.h))
    for unit in (a, b):
        data = query(client, at(key, unit), "tasks")
        web = ok(client.get("/api/tasks", headers=at(manager.h, unit)))
        assert {x["id"] for x in data["items"]} == {x["id"] for x in web["items"]}
        stock = query(client, at(key, unit), "spares", keyword="motor")
        web = ok(client.get("/api/spares", headers=at(manager.h, unit)))
        assert [x["code"] for x in stock["items"]] == [x["code"] for x in web["items"]]
    # 看任务可以切换到 B，备件权限只有 A。仅检查 has("spare.view") 会放过这个请求。
    stock = person(a.team, custom(client, admin_h, **{"api.use": "plant", "task.view": "plant", "spare.view": "dept"}))
    other = at(bearer(issue(stock.h)), b)
    assert client.get("/api/spares", headers=at(stock.h, b)).status_code == 403
    assert client.get(EXT + "/spares?keyword=motor", headers=other).status_code == 403


def test_shared_device_does_not_share_foreign_timeline(client, factory, issue):
    _, _, c, manager, _ = factory
    with SessionLocal.begin() as db:
        eid = device(db, c.dept, "SHARED")
        e = db.get(Equipment, eid)
        e.department_id, e.company_shared = None, True
    key = bearer(issue(manager.h))
    assert client.get(f"/api/equipment/{eid}/docs", headers=manager.h).status_code == 200
    assert query(client, key, "documents", query="motor", equipment="SHARED")["results"]
    assert client.get(f"/api/equipment-stats/{eid}/timeline", headers=manager.h).status_code == 403
    assert client.get(EXT + "/equipment-history?equipment=SHARED", headers=key).status_code == 403


def test_loan_grants_shift_work_only(client, admin_h, pair, issue):
    a, c = pair
    guest = person(c.team, custom(client, admin_h, **{"api.use": "all"}))
    with SessionLocal.begin() as db:
        d, k = load_schedule(db).for_team(a.team).shift_at(local_now())
        db.get(Team, a.team).pattern = [k]
        name = db.get(Worker, guest.id).name
    cid = ok(call(client, a, "/loan", **loan(c, a, d, kind=k)))["id"]
    approve(client, c, cid, [guest.id])
    with SessionLocal.begin() as db:
        _task(db, a.team, [db.get(Worker, guest.id)], content="guest repair", days_ago=0)
    h = bearer(issue(guest.h))
    assert query(client, h, "tasks", keyword="guest repair")["total"] == 1
    assert client.get(EXT + "/on-duty", headers=at(h, a)).status_code == 403
    host = bearer(issue(a.access))
    people = query(client, host, "on-duty")["people"]
    worker = query(client, host, "tasks", keyword="guest repair")["items"][0]["workers"][0]
    assert worker.startswith("NAME_") and name not in str(people)
    assert worker in {p["name"] for p in people}
    assert worker not in {p["name"] for p in query(client, host, "on-duty", which="next")["people"]}


def test_personal_data_and_codes(client, leader_h, issue):
    grant(**{"api.use": "dept"})
    with SessionLocal.begin() as db:
        user = db.scalar(select(User).filter_by(username="t1_leader1"))
        worker = db.get(Worker, user.worker_id)
        worker.name, worker.employee_no = "王测试", "EMP-7788"
        # 避免把碰巧与账号同名的枚举和字段名也改掉。
        db.add_all([Worker(name=x) for x in ("done", "fault", "workers", "piece")])
        body = ("王测试 Wang Ceshi Ceshi Wang 王 测\n试 Wang Ce Shi Ce_Shi_Wang EMP-7788 t1_leader1 PU-101 地址10.1.2.3 2001:db8::2 "
                "AA:BB:CC:DD:EE:FF 13812345678 +381 64 123 4567 demo@example.test 12345678901234567X")
        eid = device(db, worker.department_id, "PU-101", title="王测试图纸", filename="PU-101_Wang.Ceshi_EMP-7788.txt",
                     content="motor | " + body)
        part = EquipmentPart(equipment_id=eid, name_zh="王测试轴承", model="t1_leader1")
        db.add(part)
        t = _task(db, worker.team_id, [worker], equipment_id=eid, content=body)
        t.lead_worker_id, t.leftover_zh = worker.id, "工号EMP-7788, WANG CESHI"
        db.get(TaskEquipment, (t.id, eid)).equipment_part_id = part.id
        db.add(SparePart(department_id=worker.department_id, name_zh="电机王测试", code="DEMO_SP",
                         manufacturer="t1_leader1", model="EMP-7788", created_by=1, updated_by=1))
    key, same, other = bearer(issue()), bearer(issue()), bearer(issue(leader_h))
    first = query(client, key, "tasks")["items"][0]
    code = first["lead"]
    assert re.fullmatch(r"NAME_[a-f0-9]{16,}", code) and first["workers"] == [code]
    assert code in first["leftover"] and first["content"].count(code) >= 6
    assert first["status"] == "done" and first["kind"] == "fault"
    assert query(client, key, "tasks")["items"][0]["lead"] == query(client, same, "tasks", lang="en")["items"][0]["lead"] == code
    assert query(client, other, "tasks")["items"][0]["lead"] != code
    history = query(client, key, "equipment-history", equipment="PU-101")["equipment"][0]
    assert history["code"] == "PU-101" and history["faults_by_part"] == {code + "轴承": 1}
    doc = query(client, key, "documents", query="motor", equipment="PU-101")["results"][0]
    assert code in doc["filename"] and code in doc["text"] and "PU-101" in doc["equipment"]
    spare = query(client, key, "spares", keyword="DEMO_SP")["items"][0]
    assert spare["unit"] == "piece" and code in spare["name"]
    output = str([first, doc, history, spare]).replace(code, "").casefold()
    for secret in ("王测试", "wang", "ceshi", "7788", "t1_leader1", "10.1.2.3", "2001:db8", "aa:bb",
                   "138123", "381 64", "demo@", "12345678901234567"):
        assert secret not in output
    for path, field, word in (("tasks", "keyword", "查王测试的"), ("tasks", "team", "WANG CESHI"),
                              ("equipment-history", "equipment", "EMP-7788"), ("documents", "query", "t1_leader1"),
                              ("spares", "keyword", "Ceshi Wang"), ("tasks", "keyword", "WangCeshi"),
                              ("tasks", "keyword", "王 测 试"), ("documents", "query", "Ce_Shi_Wang"),
                              ("spares", "keyword", "Wang.Ceshi"), ("tasks", "keyword", "Wang Ce Shi")):
        r = client.get(EXT + "/" + path, headers=key, params={field: word})
        assert r.status_code == 422 and r.json() == {"detail": "names are hidden in this api"}
    assert not query(client, key, "tasks", keyword="王%试")["items"]
    assert not query(client, key, "tasks", keyword="王_试")["items"]
    assert not query(client, key, "documents", query="王_试")["results"]


def test_latin_name_parts_and_search(client, issue):
    with SessionLocal.begin() as db:
        user = db.scalar(select(User).filter_by(username="t1_leader1"))
        w = db.get(Worker, user.worker_id)
        w.name = user.full_name = "Probni Petrović"  # 同一人在名册和账号里各出现一次
        eid = device(db, w.department_id, "PU-101", filename="Petrovic_Probni.pdf",
                     content="motor: PETROVIĆ PROBNI / probni petrovic / Petrović")
        task = _task(db, w.team_id, [w], equipment_id=eid,
                     content="由Petrović检修，Probni / PETROVIC / petrovic / probni / Probnica")
        task.leftover_zh = "x " * 98 + "Petrović"  # 摘录上限 200 字，不能只截出姓名的一部分。
    h = bearer(issue())
    for path, field, term in (("tasks", "keyword", "Petrović"), ("tasks", "keyword", "查pEtROvic的任务"),
                              ("tasks", "keyword", "popravio PROBNI"), ("tasks", "team", "petrović probni"),
                              ("documents", "query", "petrovic"), ("equipment-history", "equipment", "PROBNI"),
                              ("spares", "keyword", "Petrovic Probni")):
        r = client.get(EXT + "/" + path, headers=h, params={field: term})
        assert r.status_code == 422 and r.json() == {"detail": "names are hidden in this api"}, term
    item = query(client, h, "tasks")["items"][0]
    code, = item["workers"]
    assert item["content"] == f"由{code}检修，{code} / {code} / petrovic / probni / Probnica"
    assert item["leftover"] == "x " * 98 + code
    doc = query(client, h, "documents", query="motor")["results"][0]
    assert doc["filename"] == f"{code}.pdf"
    assert doc["text"] == f"motor: {code} / {code} / {code}"


def test_shared_parts_and_serbian_spellings(rollback_case):
    with SessionLocal.begin() as db:
        a, b, c = Worker(name="Đorđe Šarić"), Worker(name="Čeda Šarić"), Worker(name="Ana De Žutić")
        db.add_all([a, b, c])
        db.flush()
        mask = api_privacy.Mask(db, 1)
        first, second = mask.worker(a.id), mask.worker(b.id)
        for word in ("Đorđe", "Djordje", "Dorde", "DJORDJE SARIC", "saric dorde", "Šarić Đorđe"):
            assert mask.forbidden(word.lower())
            assert mask.text(word) == first
        for sep in ("", " \n", ".", "_", "-"):
            assert mask.text(f"saric{sep}djordje") == first
        assert mask.text("Čeda / Ceda / Saric Ceda") == f"{second} / {second} / {second}"
        assert mask.text("Šarić / SARIC / šarić / saric") == "［人名］ / ［人名］ / šarić / saric"
        for word in ("stanica", "kanal", "analiza"):  # 里面有 Ana，不是人名
            assert not mask.forbidden(word) and mask.text(word) == word
        for word in ("ŠARIĆ", "saric", "ceda", "Ana", "Žutić", "zutic"):
            assert mask.forbidden(word)
        assert mask.text("Ana / Zutic Ana De") == f"{mask.worker(c.id)} / {mask.worker(c.id)}"
        assert not mask.forbidden("De") and mask.text("De") == "De"


def test_latin_parts_with_initials_and_alias_collisions(rollback_case):
    with SessionLocal.begin() as db:
        w = Worker(name="Iva-Mira T. Đukić")
        db.add(w)
        u = db.scalar(select(User).filter_by(username="t1_leader1"))
        u.full_name, u.username = "Vera Djukic", "vera"
        other = db.scalar(select(User).filter_by(username="t2_leader1"))
        other.username = "veradjukic-"  # 比另一个人连写的姓名多一个字符，长的优先。
        db.flush()
        mask = api_privacy.Mask(db, 1)
        a, b = mask.worker(w.id), mask.worker(u.worker_id)
        assert mask.text("Iva / Mira / Đukić / Dukic") == f"{a} / {a} / {a} / {a}"
        assert mask.text("Djukic / Djukic Vera / vera") == f"［人名］ / {b} / {b}"
        assert mask.text("veradjukic / veradjukic-") == f"{b} / {mask.worker(other.worker_id)}"
        assert mask.text("dukic iva-mira t.") == a
        for word in ("iva", "MIRA", "đukić", "dukic", "Djukic"):
            assert mask.forbidden(word)
        assert not mask.forbidden("T")


def test_generic_short_names_and_numeric_logins(rollback_case):
    with SessionLocal.begin() as db:
        short = Worker(name="李", employee_no="9")
        db.add_all([short, Worker(name="X"), Worker(name="ß"), Worker(name=" ADMINISTRATOR "), Worker(name="系统管理员")])
        for i, login in enumerate(("7", "12", "34567"), start=1):
            u = db.scalar(select(User).filter_by(username=f"t{i}_leader1"))
            u.username = login
            if login == "12":
                u.full_name = login
            db.get(Worker, u.worker_id).employee_no = f"NEW-{i}"  # 已改工号，登录名还是旧的
        db.flush()
        mask = api_privacy.Mask(db, 1)
        assert mask.worker(short.id).startswith("NAME_")
        for word in ("Admin", "administrator", "管理员", "系统管理员", "李", "X", "ß"):
            assert not mask.forbidden(word) and mask.text(word) == word
        assert mask.text("7 台、9 台、12 台，PU-34567") == "7 台、9 台、12 台，PU-34567"
        assert mask.text("工号7、工号：9、工号: 12、34567") == "工号［工号］、工号：［工号］、工号: ［工号］、［工号］"
        assert mask.forbidden("34567") and mask.forbidden("工号12")


def test_latin_parts_keep_chinese_names_device_codes_and_enums(client, issue):
    with SessionLocal.begin() as db:
        w, zh = Worker(name="Pump Fault Done"), Worker(name="王测试")
        db.add_all([w, zh])
        eid = device(db, 1, "PUMP-101")
        e = db.get(Equipment, eid)
        e.name_zh, e.model = "Pump 泵", "PUMP M1"
        task = _task(db, 1, [w, zh], equipment_id=eid, content="王测试 / Wang Ceshi / 测试 / Wang / Ceshi / pump")
        task.lead_worker_id = zh.id
    h = bearer(issue())
    eq = query(client, h, "equipment-history", equipment="101")["equipment"][0]
    item, = eq["recent"]
    cn = item["lead"]
    assert cn in item["workers"] and item["content"] == f"{cn} / {cn} / 测试 / Wang / Ceshi / pump"
    other, = set(item["workers"]) - {cn}
    assert eq["code"] == "PUMP-101" and item["equipment"] == f"PUMP-101 {other} 泵"
    assert eq["name"] == f"{other} 泵" and eq["model"] == f"{other} M1"
    assert item["kind"] == "fault" and item["status"] == "done" and eq["by_kind"] == {"fault": 1}
    assert query(client, h, "tasks", keyword="测试")["total"] == 1


def test_full_json(client, issue, monkeypatch):
    monkeypatch.setattr(assistant, "run_tool", lambda *_: pytest.fail("外部接口不能走模型的字符串出口"))
    with SessionLocal.begin() as db:
        for _ in range(40):
            _task(db, 1, [], content="Demo " * 60)
    data = query(client, bearer(issue()), "tasks", limit=40)
    assert len(data["items"]) == 40 and len(str(data)) > assistant.RESULT_CHARS


def limited(response):
    assert response.status_code == 429 and 0 < int(response.headers["Retry-After"]) <= 60


def test_rate_limits(client, issue, monkeypatch):
    monkeypatch.setattr(wincc_out, "_requests", OrderedDict())
    monkeypatch.setattr(wincc_out, "_failures", OrderedDict())
    route = EXT + "/me"
    h = bearer(issue())
    for _ in range(30):
        invalid(client, {})
    limited(client.get(route, headers={"X-Forwarded-For": "192.0.2.1"}))
    for _ in range(60):
        query(client, h, "me")
    limited(client.get(EXT + "/tasks", headers=h))
    query(client, bearer(issue()), "me")
    assert not wincc_out._requests and not wincc_out._failures
    # 上一分钟的请求不再占额度。
    for table in (ext._requests, ext._failures):
        for times in table.values():
            for i in range(len(times)):
                times[i] -= 60
    invalid(client, {})
    query(client, h, "me")


def test_heavy_queries_share_two_slots(client, issue):
    h = bearer(issue())
    with ext._heavy:
        for path in (ROUTES[1], ROUTES[3]):
            assert client.get(EXT + "/" + path, headers=h).status_code == 200
            assert client.get(EXT + "/" + path + "&extra=x", headers=h).status_code == 422
        with ext._heavy:
            for path in (ROUTES[1], ROUTES[3]):
                limited(client.get(EXT + "/" + path, headers=h))
            query(client, h, "tasks")


def test_last_used_and_trusted_proxy(client, issue):
    row = issue()
    h = bearer(row) | {"X-Forwarded-For": "192.0.2.17"}
    query(client, h, "me")
    with SessionLocal() as db:
        key = db.get(ApiKey, row["id"])
        first = key.last_used_at
        assert first and key.last_ip == "testclient"
    proxy = TestClient(ProxyHeadersMiddleware(app, trusted_hosts=["testclient"]))
    query(proxy, h, "tasks")
    with SessionLocal.begin() as db:
        key = db.get(ApiKey, row["id"])
        assert key.last_used_at == first and key.last_ip == "testclient"
        key.last_used_at -= timedelta(minutes=1)
    query(proxy, h, "tasks")
    with SessionLocal() as db:
        key = db.get(ApiKey, row["id"])
        assert key.last_used_at >= first and key.last_ip == "192.0.2.17"


def test_relink_and_account_deletion(client, admin_h, factory, issue):
    a, _, _, manager, role = factory
    first, second = issue(manager.h), issue(manager.h)
    other = person(a.team, role)
    url = f"/api/users/{manager.uid}/worker"
    ok(client.put(url, headers=admin_h, json={"worker_id": manager.id}))
    query(client, bearer(first), "me")
    used = issue(other.h)
    assert client.put(url, headers=admin_h, json={"worker_id": other.id}).status_code == 409
    deleted = client.delete(f"/api/workers/{other.id}", headers=a.h)
    assert deleted.status_code == 409 and "api_keys" in deleted.json()["detail"]
    with SessionLocal.begin() as db:
        new = Worker(name="示例甲", team_id=a.team, role_id=role)
        db.add(new)
        db.flush()
        wid = new.id
    ok(client.put(url, headers=admin_h, json={"worker_id": wid}))
    for item in (first, second):
        invalid(client, bearer(item))
    query(client, bearer(used), "me")
    with SessionLocal() as db:
        revoked = db.scalars(select(AuditLog).filter_by(entity="api_key", action="delete")).all()
        assert {int(r.entity_id) for r in revoked if r.extra["reason"] == "relink"} == {first["id"], second["id"]}
        assert all(r.user_id and first["token"] not in r.old_value for r in revoked)
    biz = account("admin_example", False, True)
    issue(biz.h)
    deleted = client.delete(f"/api/users/{biz.id}", headers=admin_h)
    assert deleted.status_code == 409 and "api_keys" in deleted.json()["detail"]


def test_plant_moves_revoke(client, factory, issue):
    a, b, c, manager, role = factory
    h = bearer(issue(manager.h))
    with SessionLocal.begin() as db:
        db.get(Worker, manager.id).team_id = b.team
        db.get(User, manager.uid).team_id = b.team
    query(client, h, "me")
    with SessionLocal.begin() as db:
        db.get(Worker, manager.id).team_id = c.team
        db.get(User, manager.uid).team_id = c.team
    invalid(client, h)
    inactive = person(a.team, role)
    direct = person(None, role, workshop_id=b.shop)
    keys = [issue(user.h) for user in (inactive, direct, manager)]
    with SessionLocal.begin() as db:
        db.get(Worker, inactive.id).is_active = False
        db.get(Worker, manager.id).team_id = db.get(Worker, manager.id).department_id = None
        db.get(User, manager.uid).team_id = None
    with SessionLocal.begin() as db:
        db.get(Department, a.dept).workshop_id = c.shop
        db.get(Workshop, b.shop).plant = "market"
    with SessionLocal() as db:
        assert not db.scalar(select(ApiKey))
        assert len(db.scalars(select(AuditLog).filter_by(entity="api_key", action="delete")).all()) == 4
    for row in keys:
        invalid(client, bearer(row))


def test_restore_rejects_old_tokens(client, admin_h, monkeypatch, rollback_case):
    # 模拟普通重启和 restore.ps1 重建 public 时的目录变化。
    def boot(identity):
        monkeypatch.setattr(api_keys, "_table_identity", lambda db: identity)
        with SessionLocal.begin() as db:
            api_keys.check_restore(db)

    boot([10, 20])
    ok(switch(client, admin_h))
    row = ok(client.post(KEYS, headers=admin_h, json=BODY))
    boot([10, 20])
    query(client, bearer(row), "me")
    boot([30, 40])
    info = ok(client.get(KEYS, headers=admin_h))
    assert not info["enabled"] and not info["items"]
    ok(switch(client, admin_h))
    invalid(client, bearer(row))
    boot([30, 40])
    assert ok(client.get(KEYS, headers=admin_h))["enabled"]
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).filter_by(user_id=None))
        assert {r.entity for r in logs if (r.extra or {}).get("reason") == "database restored"} == {"api_key", "setting"}


def test_clipped_text_filenames_and_duplicates(client, issue):
    with SessionLocal.begin() as db:
        a, b = Worker(name="示例同名"), Worker(name="示例同名")
        w = Worker(name="测试员工", employee_no="101")
        db.add_all([a, b, w])
        db.flush()
        filename = "PU-101_13812345678_aa:bb:cc:dd:ee:ff_2001:db8::1_101.txt"
        # 摘录开头恰好落在一个姓名中间，结尾落在手机号中间。
        chunk = "测试员工" + " " * 298 + "motor" + " " * 590 + "13812345678"
        eid = device(db, 1, "PU-101", filename=filename, content=chunk)
        task = _task(db, 1, [a, b, w], content="a" * 298 + "测试员工", equipment_id=eid)
        task.lead_worker_id, task.leftover_zh = w.id, "x " * 98 + "13812345678"
    h = bearer(issue())
    data = query(client, h, "tasks", equipment="PU-101")["items"][0]
    assert len(set(data["workers"])) == 3 and all(v.startswith("NAME_") for v in data["workers"])
    assert "PU-101" in data["equipment"] and data["lead"] in data["content"]
    assert "1381" not in data["leftover"]
    result = query(client, h, "documents", query="motor")["results"][0]
    assert result["filename"].startswith("PU-101_") and "101.txt" not in result["filename"]
    assert result["text"].startswith(data["lead"])
    for value in ("1381", "aa:bb", "2001:db8", "员工"):
        assert value not in str(result)


def test_code_collision_order_independent(monkeypatch, rollback_case):
    digest = api_privacy.hmac.digest

    def collide(*args):
        return bytes(8) + digest(*args)[8:]

    monkeypatch.setattr(api_privacy, "hmac", SimpleNamespace(digest=collide))
    with SessionLocal() as db:
        mask = api_privacy.Mask(db, 1)
        assert len(mask.codes) == len(set(mask.codes.values())) > 1
        assert all(len(code) > 21 for code in mask.codes.values())
        assert mask.codes == api_privacy.Mask(db, 1).codes


def test_device_label_and_latin_filename(client, issue):
    with SessionLocal.begin() as db:
        w = Worker(name="Iva Primer", employee_no="34567")
        db.add(w)
        eid = device(db, 1, "34567", filename="Iva_Primer_34567.txt", content="motor Iva Primer")
        db.get(Equipment, eid).name_zh = "Iva Primer"
        _task(db, 1, [w], equipment_id=eid)
    h = bearer(issue())
    item = query(client, h, "tasks")["items"][0]
    hit = query(client, h, "documents", query="motor")["results"][0]
    code, = item["workers"]
    assert item["equipment"] == hit["equipment"] == "34567 " + code
    assert code in hit["filename"] and code in hit["text"] and "34567" not in hit["filename"]


def test_concurrent_limits(client, admin_h, _db_snapshot, monkeypatch):
    # 用独立连接，不能在 rollback_case 的同一事务里模拟并发。
    def create():
        return client.post(KEYS, headers=admin_h, json=BODY)

    entered, release = Barrier(3), Event()

    def heavy(*args, **kwargs):
        entered.wait(10)
        assert release.wait(10)
        return {}

    try:
        ok(switch(client, admin_h))
        keys = [bearer(ok(create())) for _ in range(9)]
        assert sorted(r.status_code for r in race(create, create)) == [200, 409]
        assert len(ok(client.get(KEYS, headers=admin_h))["items"]) == 10
        monkeypatch.setattr(assistant, "tool_equipment_history", heavy)
        monkeypatch.setattr(assistant, "tool_search_documents", heavy)
        with ThreadPoolExecutor(2) as pool:
            work = [pool.submit(client.get, EXT + "/" + route, headers=h)
                    for h, route in zip(keys, (ROUTES[1], ROUTES[3]))]
            try:
                entered.wait(10)
                for path in (ROUTES[1], ROUTES[3]):
                    limited(client.get(EXT + "/" + path, headers=keys[2]))
                query(client, keys[2], "tasks")
            finally:
                release.set()
            assert all(r.result().status_code == 200 for r in work)
    finally:
        _db_snapshot()


def test_relink_while_issuing(client, admin_h, _db_snapshot, monkeypatch):
    waiting, release = Event(), Event()
    original = key_routes._lock_account

    def wait_for_relink(db, user):
        waiting.set()
        assert release.wait(10)
        original(db, user)

    try:
        ok(switch(client, admin_h))
        role = custom(client, admin_h, **{"api.use": "dept"})
        owner = person(1, role)
        with SessionLocal.begin() as db:
            new = Worker(name="示例乙", team_id=1, role_id=role)
            db.add(new)
            db.flush()
            wid = new.id
        monkeypatch.setattr(key_routes, "_lock_account", wait_for_relink)
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(client.post, KEYS, headers=owner.h, json=BODY)
            try:
                assert waiting.wait(10)
                ok(client.put(f"/api/users/{owner.uid}/worker", headers=admin_h, json={"worker_id": wid}))
            finally:
                release.set()
            assert pending.result().status_code == 403
        assert ok(client.get(KEYS + "/all", headers=admin_h)) == []
    finally:
        _db_snapshot()


def test_document_format_has_no_page_links(client, issue):
    """AI 问答网页用的资料链接不带到外部接口，原来的格式不变。"""
    with SessionLocal.begin() as db:
        device(db, db.scalar(select(Department.id).order_by(Department.id)), "LINK-77", content="linkdemo")
    h = bearer(issue())
    hits = query(client, h, "documents", query="linkdemo")["results"]
    assert hits and all("link" not in x for x in hits)
    row = query(client, h, "equipment-history", equipment="LINK-77")["equipment"][0]
    assert row["documents"] == ["Motor manual"]
