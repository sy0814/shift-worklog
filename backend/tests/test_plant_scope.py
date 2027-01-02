"""两个厂，本厂有两个单位。"""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy import event, select

from app import areas, assistant, departments, permissions as p
from app.db import SessionLocal
from app.models import Attendance, Task, AiReport, AreaAdmin, AuditLog, Department, Role, User, Worker, Workshop
from app.routers.equipment_docs import _can_download
from app.routers.roles import presets
from app.schedule_service import local_now
from app.security import create_token
from .test_account_limits import DAY, custom, names, ok, role_id, site
from .test_exam_bank import CHOICE


def test_scopes_and_defaults():
    assert p.SCOPES == ("none", "self", "team", "dept", "plant", "all")
    for key, scopes in p.PERMS.items():
        assert ("plant" in scopes) == (key in ("equipment.view", "overview.view") or key in p.GROUPS["topology"]
                                      or key in p.GROUPS["wincc"] or ("dept" in scopes and "all" in scopes))
        assert tuple(sorted(scopes, key=p.RANK.get)) == scopes
    assert p.PERMS["equipment.view"] == ("none", "plant", "all")
    defaults = [dict(x) for x in (p.DEPT_ADMIN_PERMS, p.LEADER_PERMS, p.MEMBER_PERMS)]
    for x in defaults:
        assert x.pop("equipment.view") == "plant"
        assert x.pop("api.use") == "none"
    options = presets()
    for option in options["ai"]:
        assert option["permissions"].pop("api.use", "none") == "none"
    for option in options["equipment"]:
        assert option["permissions"].pop("equipment.view") == ("none" if option["key"] == "off" else "plant")
    # 其余权限表和快捷档逐项不变。
    assert [hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()
            for x in [*defaults, options]] == [
        "194d7e64681b3a605a04e9539ace1ab35ece796b153e5ec63080d59d6e7cf420",
        "7bc3e66a086f2a4300334eceafee7a3fd0292a2282b9b5c6a689d4fd5197b765",
        "0ea9fb14b2ebae728ad5ac782cd960a65f0350b329b0a0e687331f61a070b30e",
        "0c5d1d8ad2e65a14d64c9b4935be8679b3663d736de3cda7c7b9da832ca68de0",
    ]


def person(team=None, role=None, **place):
    with SessionLocal.begin() as db:
        name = uuid4().hex[:10]
        w = Worker(name=name, employee_no=name, team_id=team, role_id=role, **place)
        db.add(w)
        db.flush()
        u = User(username=name, full_name=name, worker_id=w.id, team_id=team, password_hash="-", role="staff")
        db.add(u)
        db.flush()
        return SimpleNamespace(id=w.id, uid=u.id, h={"Authorization": "Bearer " + create_token(u)})


def at(h, unit):
    return h | {"X-Department": str(unit.dept)}


@pytest.fixture
def factory(client, admin_h, rollback_case):
    a, b, c = [site(client, admin_h, code) for code in ("mining", "mining", "market")]
    with SessionLocal() as db:
        for unit in (a, b, c):
            row = db.get(Department, unit.dept)
            unit.shop, unit.plant = row.workshop_id, row.plant_id
    perms = {k: "plant" for k, scopes in p.PERMS.items() if "plant" in scopes}
    role = custom(client, admin_h, **perms, **{"role.manage": "dept"})
    return a, b, c, person(a.team, role), role


def task(team, **kw):
    return dict(content="检修", lang="zh", client_id=str(uuid4()), team_id=team, team_chosen=True, **kw)


def blocked(r):
    assert r.status_code == 409 and r.json()["detail"] == "cross-plant changes need the other plant's approval", r.text


def denied(r):
    assert r.status_code in (403, 404), (r.request.url, r.status_code, r.text[:200])


def test_business(client, factory, monkeypatch):
    a, b, c, manager, _ = factory
    h = at(manager.h, b)
    fake = at(manager.h, c)
    today = date.today() + timedelta(days=10)
    window = dict(start_date=str(today), end_date=str(today))
    monkeypatch.setattr("app.routers.analysis.llm_config", SimpleNamespace(current=lambda: SimpleNamespace(
        configured=True, use=lambda _: ("test", False))))
    monkeypatch.setattr("app.routers.analysis.analysis.start_in_background", lambda _: None)

    def post(url, headers, **kw):
        return ok(client.post("/api/" + url, headers=headers, json=kw))

    def data(unit, headers):
        w = person(unit.team)
        t = post("tasks", headers, **task(unit.team))
        e = post("equipment", headers, code=str(unit.team), lang="zh", name={"zh": "泵"})
        done = post("tasks", headers, **task(unit.team, status="done", kind="fault", equipment_id=e["id"]))
        card = post("experience-cards", headers, task_id=done["id"], equipment_id=e["id"])
        return SimpleNamespace(w=w.id, task=t["id"], done=done["id"], card=card, eq=e["id"],
            project=post("projects", headers, name="计划", lang="zh", team_id=unit.team)["id"],
            spare=post("spares", headers, code="S1", name={"zh": "轴承"}, unit="piece", lang="zh")["id"],
            inspection=post("inspections", headers, name="巡查", content="检查", kind="daily", assign="fixed",
                            team_id=unit.team, start_date=DAY)["id"],
            window=post("work-planning/windows", headers, **window)["id"],
            question=post("exams/questions", headers, **CHOICE)["id"])

    other = data(c, c.h)
    mine = data(b, h)
    with SessionLocal.begin() as db:
        outside = AiReport(start=today, end=today, team_id=c.team, department_id=c.dept, lang="zh", status="done")
        db.add(outside)
    denied(client.get(f"/api/analysis/{outside.id}", headers=fake))
    report = post("analysis", h, team_id=b.team, start=DAY, end=DAY)
    assert ok(client.get(f"/api/analysis/{report['id']}", headers=h))["department_id"] == b.dept
    denied(client.post("/api/analysis", headers=fake, json=dict(team_id=c.team, start=DAY, end=DAY)))
    denied(client.post("/api/assistant/ask", headers=h, json=dict(company=True, question="test", lang="zh")))
    assert {x["id"] for x in ok(client.get("/api/tasks?all_departments=true", headers=fake))["items"]} == {mine.task, mine.done}
    assert {x["id"] for x in ok(client.get("/api/experience-cards/pending", headers=h))["items"]} == {mine.card["id"]}
    assert {x["id"] for x in ok(client.get("/api/work-planning/windows", headers=h))} == {mine.window}
    assert not ok(client.get("/api/work-planning/windows", headers=fake))
    denied(client.post("/api/exams/questions", headers=fake, json=CHOICE))
    blocked(client.post("/api/tasks", headers=fake, json=task(c.team)))
    blocked(client.post("/api/projects", headers=fake, json=dict(team_id=c.team, lang="zh", name="项目")))
    assert client.post("/api/tasks", headers=h, json=task(b.team, equipment_id=other.eq)).status_code == 400
    blocked(client.post("/api/inspections", headers=h, json=dict(name="巡查", content="检查", kind="daily",
        assign="fixed", team_id=b.team, worker_ids=[other.w])))
    blocked(client.post("/api/handover", headers=h, json=dict(task_ids=[mine.task], to_team_id=c.team)))
    blocked(client.put("/api/attendance/batch", headers=h, json=dict(start=DAY, end=DAY,
        status="present", team_id=b.team, worker_ids=[other.w])))
    blocked(client.put("/api/attendance", headers=h, json=dict(day=DAY, status="present", team_id=c.team, worker_id=mine.w)))
    for unit, row, headers in [(c, other, fake), (b, mine, h)]:
        days = f"team_id={unit.team}&start={DAY}&end={DAY}"
        calls = [
            ("GET", f"tasks/{row.task}", None),
            ("PATCH", f"tasks/{row.task}", dict(content="改", lang="zh")),
            ("PUT", f"tasks/{row.task}/translation", dict(field="content", lang="en", text="fix")),
            ("GET", f"projects/{row.project}", None),
            ("PATCH", f"projects/{row.project}", dict(name="改", lang="zh")),
            ("GET", f"workers/{row.w}/schedule", None),
            ("PATCH", f"workers/{row.w}", dict(name="新名字")),
            ("GET", f"workers/{row.w}/account", None),
            ("PUT", f"workers/{row.w}/account", dict(password="12345678")),
            ("GET", "attendance?" + days, None),
            ("PUT", "attendance", dict(worker_id=row.w, day=DAY, status="present", shift_kind="day")),
            ("POST", "overtime", dict(worker_ids=[row.w], day=DAY, until="16:00")),
            ("GET", "overtime?" + days, None),
            ("PUT", "team-shifts", dict(team_id=unit.team, start=DAY, end=DAY, shift_kind="off")),
            ("GET", "team-shifts/unaffected?" + days, None),
            ("GET", f"equipment/{row.eq}", None),
            ("GET", f"equipment-stats/{row.eq}/timeline", None),
            ("PATCH", f"equipment/{row.eq}", dict(model="q", lang="zh")),
            ("GET", f"spares/{row.spare}", None),
            ("GET", f"exams/questions/{row.question}", None),
            ("GET", f"experience-cards?task_id={row.done}", None),
            ("PUT", f"experience-cards/{row.card['id']}", dict(action="save", rev=row.card["rev"], fields={"action": "改"}, lang="zh")),
            ("GET", f"inspections/{row.inspection}/runs", None),
            ("POST", f"inspections/{row.inspection}/run-now", None),
            ("PUT", f"work-planning/windows/{row.window}", window),
            ("GET", "export/tasks?" + days, None),
            ("DELETE", f"spares/{row.spare}", None),
        ]
        for method, path, body in calls:
            r = client.request(method, "/api/" + path, headers=headers, json=body)
            if unit is c:
                denied(r)
            else:
                assert r.is_success, (method, path, r.status_code, r.text[:200])
                if path.startswith("export"):
                    assert load_workbook(BytesIO(r.content)).worksheets


def test_current_unit(client, factory):
    a, b, c, manager, _ = factory
    for unit in (a, b, c):
        person(unit.team)
        unit.task = ok(client.post("/api/tasks", headers=unit.h, json=task(unit.team)))["id"]
        unit.project = ok(client.post("/api/projects", headers=unit.h,
            json=dict(name="检修", lang="zh", team_id=unit.team)))["id"]
        unit.code = f"S{unit.team}"
        ok(client.post("/api/spares", headers=unit.h, json=dict(code=unit.code, name={"zh": "轴承"},
            unit="piece", lang="zh")))

    def ids(items):
        return {x["id"] for x in items}

    for unit, h in [(a, manager.h), (b, at(manager.h, b)), (a, at(manager.h, c))]:
        assert ids(ok(client.get("/api/tasks", headers=h))["items"]) == {unit.task}
        assert ids(ok(client.get("/api/projects", headers=h))) == {unit.project}
        board = ok(client.get("/api/board", headers=h))
        assert board["team_id"] == unit.team and ids(board["todo"]) == {unit.task}
        assert ids(ok(client.get("/api/tasks?all_departments=true", headers=h))["items"]) == {a.task, b.task}
        with SessionLocal() as db:
            user = db.get(User, manager.uid)
            dept = departments.current(db, user, h.get("X-Department"))
            ctx = assistant.Ctx(db, user, p.who(db, user), dept, "zh")
            assert ids(assistant.tool_search_tasks(ctx)["items"]) == {unit.task}
            assert {w.department_id for w in assistant._workers(ctx, "")} == {unit.dept}
            assert [x["code"] for x in assistant.tool_search_spares(ctx, "")["items"]] == [unit.code]
            ctx.dept = c.dept
            assert not assistant.tool_search_tasks(ctx)["items"]
            assert not assistant._workers(ctx, "")
            assert not assistant.tool_search_spares(ctx, "")["items"]
    assert ids(ok(client.get(f"/api/tasks?team_id={b.team}", headers=manager.h))["items"]) == {b.task}
    denied(client.get(f"/api/board?team_id={c.team}", headers=manager.h))


def test_borrowed_and_participating(client, admin_h, factory, monkeypatch):
    a, b, c, manager, role = factory
    monkeypatch.setattr("app.schedule_service.local_now", lambda: datetime.fromisoformat(DAY + "T10:00"))
    company = person(role=role)
    h = manager.h

    def create(unit, **kw):
        return ok(client.post("/api/tasks", headers=unit.h, json=task(unit.team, **kw)))["id"]

    home, other, borrowed = create(a), create(b), create(c)
    lead, member = create(c), create(c)
    # 模拟升级前的跨厂参与，不能再通过新接口构造。
    with SessionLocal.begin() as db:
        db.get(Task, lead).lead_worker_id = manager.id
        db.get(Task, lead).workers = [db.get(Worker, manager.id)]
        db.get(Task, member).workers = [db.get(Worker, manager.id), db.get(Worker, company.id)]
    assert [x["id"] for x in ok(client.get("/api/tasks", headers=company.h))["items"]] == [member]
    ok(client.get(f"/api/tasks/{member}", headers=company.h))
    with SessionLocal() as db:
        user = db.get(User, company.uid)
        ctx = assistant.Ctx(db, user, p.who(db, user), departments.current(db, user, None), "zh")
        assert [x["id"] for x in assistant.tool_search_tasks(ctx)["items"]] == [member]
    denied(client.patch(f"/api/tasks/{member}", headers=company.h, json=dict(content="改", lang="zh")))

    def check(scope, expected):
        with SessionLocal.begin() as db:
            r = db.get(Role, role)
            r.permissions = {k: scope if v in ("dept", "plant") and scope in p.PERMS[k] else v
                             for k, v in r.permissions.items()}
            db.flush()
            who = p.who(db, db.get(User, manager.uid))
            assert _can_download(who, SimpleNamespace(department_id=None, plant_id=a.plant))
        rows = ok(client.get("/api/tasks?all_departments=true", headers=h))["items"]
        assert {x["id"] for x in rows} == expected
        for tid in expected:
            ok(client.get(f"/api/tasks/{tid}", headers=h))
            ok(client.patch(f"/api/tasks/{tid}", headers=h, json=dict(content=scope, lang="zh")))

    check("dept", {home, lead, member})
    check("plant", {home, other, lead, member})
    ok(client.get(f"/api/assignable?task_id={member}", headers=h))
    denied(client.get(f"/api/assignable?task_id={borrowed}", headers=h))
    denied(client.get(f"/api/tasks/{borrowed}", headers=h))
    with SessionLocal.begin() as db:
        db.add(Attendance(day=date.fromisoformat(DAY), worker_id=manager.id, team_id=c.team,
                          status="present", shift_kind="day", updated_by=manager.uid, source="manual"))
    check("dept", {home, borrowed, lead, member})
    check("plant", {home, other, borrowed, lead, member})
    ok(client.get(f"/api/board?team_id={c.team}", headers=h))
    overtime = ok(client.post("/api/overtime", headers=h, json=dict(team_id=c.team, day=DAY, until="16:00")))[0]
    ok(client.put("/api/attendance", headers=admin_h, json=dict(day=DAY, worker_id=manager.id, status="default")))
    denied(client.get(f"/api/tasks/{borrowed}", headers=h))
    ok(client.delete(f"/api/overtime/{overtime['id']}", headers=h))


def test_dispatch(client, factory):
    a, b, c, manager, _ = factory
    h = at(manager.h, b)
    local, foreign = person(a.team), person(c.team)
    r = ok(client.get(f"/api/assignable?team_id={b.team}&team_chosen=true", headers=h))
    assert r["restricted"] and local.id in r["worker_ids"] and foreign.id not in r["worker_ids"]
    body = task(b.team, worker_ids=[local.id])
    t = ok(client.post("/api/tasks", headers=h, json=body))
    change = dict(worker_ids=[foreign.id])
    blocked(client.patch(f"/api/tasks/{t['id']}", headers=h, json=change))
    blocked(client.post("/api/tasks", headers=h, json=task(b.team, **change)))
    blocked(client.put("/api/attendance", headers=b.h, json=dict(worker_id=foreign.id, team_id=b.team,
        day=r["shift_date"], status="present", shift_kind=r["shift_kind"])))


def test_home_and_acting(client, admin_h, factory):
    a, b, c, manager, role = factory
    view = custom(client, admin_h, **{"task.view": "plant"})
    director = person(role=view, plant_id=a.plant)
    company = person(role=view)
    shop = person(role=view, workshop_id=a.shop)
    t = ok(client.post("/api/tasks", headers=b.h, json=task(b.team)))["id"]
    for staff in (director, shop):
        info = ok(client.get("/api/auth/me", headers=at(staff.h, c)))
        assert info["home_plant"] == "mining" and not info["can_switch_dept"]
        assert info["plant_view"]
        assert info["plant_departments"] == info["switch_departments"] == [a.dept, b.dept]
        ok(client.get(f"/api/tasks/{t}", headers=staff.h))
        denied(client.patch(f"/api/tasks/{t}", headers=staff.h, json=dict(content="改", lang="zh")))
        denied(client.post("/api/tasks", headers=staff.h, json=task(b.team)))
    assert not ok(client.get("/api/auth/me", headers=company.h))["plant_view"]
    denied(client.get(f"/api/tasks/{t}", headers=company.h))
    assert not ok(client.get("/api/tasks", headers=company.h))["items"]
    for path in ("attendance", "overtime", "team-shifts"):
        denied(client.get(f"/api/{path}?start={DAY}&end={DAY}", headers=company.h))
    denied(client.get("/api/attendance", params=dict(start=DAY, end=DAY, team_id=c.team), headers=at(director.h, c)))
    with SessionLocal.begin() as db:
        u = db.get(User, director.uid)
        assert departments.current(db, u, None) == departments.current(db, u, str(c.dept)) == a.dept
        db.get(Department, a.dept).is_active = False
        db.flush()
        assert departments.current(db, u, None) == b.dept
        assert not p.who(db, db.get(User, company.uid)).has("task.view")
        r = db.get(Role, role)
        r.permissions = r.permissions | {"worker.schedule": "all"}
        top = db.scalar(select(Role).where(Role.code == "dept_admin"))
        top.permissions = top.permissions | {"task.edit": "plant", "task.create": "none"}
        db.add_all(AreaAdmin(user_id=manager.uid, workshop_id=unit.shop) for unit in (b, c))
        db.flush()
        u = db.get(User, manager.uid)
        assert departments.switchable(db, u) == {a.dept, b.dept, c.dept}
        u.acting_header = str(b.dept)
        here = p.who(db, u)
        assert here.scope("task.create") == here.scope("task.edit") == "plant"
        assert here.teams_in("task.edit") == {a.team, b.team}
        assert not here.dept_ok("task.edit", None)
        mine = SimpleNamespace(team_id=c.team, lead_worker_id=manager.id)
        assert here.task_ok("task.edit", mine)
        here.own_perms["task.edit"] = "none"
        assert not here.task_ok("task.edit", mine)
        u.acting_header = str(c.dept)
        away = p.who(db, u)
        assert away.teams_in("worker.schedule") is None
        assert away.scope("task.edit") == "dept" and away.teams_in("task.edit") == {c.team}
        assert away.home_plant == a.plant and away.plant_teams == {a.team, b.team}
    info = ok(client.get("/api/auth/me", headers=at(manager.h, c)))
    assert info["plant_departments"] == [a.dept, b.dept]
    assert info["switch_departments"] == [a.dept, b.dept, c.dept]
    assert info["area_departments"] == [b.dept, c.dept]
    assert info["plant_view"]  # 正在代管别的厂，也按本人角色算


def test_role_limits(client, admin_h, factory):
    a, b, c, manager, role = factory
    local = person(b.team)
    foreign = person(c.team)
    small = person(b.team, role_id(client, admin_h, "dept_admin"))
    viewer = custom(client, admin_h, **{"task.view": "plant"})
    target = person(b.team, viewer)
    clerk = person(b.team, custom(client, admin_h, **{"worker.account": "plant", "worker.assign_role": "plant"}))
    boss = person(b.team, custom(client, admin_h, **{"worker.assign_role": "all"}))

    def assign(actor, worker, rid):
        return client.patch(f"/api/workers/{worker.id}", headers=actor.h, json=dict(role_id=rid))

    for actor in (small, manager):
        denied(client.post("/api/roles", headers=actor.h, json=names("越级", permissions={"task.view": "plant"})))
        denied(assign(actor, local, viewer))
    denied(assign(manager, foreign, role_id(client, admin_h, "leader")))
    denied(assign(clerk, local, role_id(client, admin_h, "leader")))
    denied(client.get(f"/api/workers/{target.id}/account", headers=small.h))
    denied(client.get(f"/api/workers/{target.id}/account", headers=clerk.h))
    ok(client.get(f"/api/workers/{target.id}/account", headers=manager.h))
    ok(assign(manager, local, role_id(client, admin_h, "leader")))
    ok(assign(boss, foreign, role))
    with SessionLocal.begin() as db:
        member = db.scalar(select(Role).where(Role.code == "member"))
        member.permissions = member.permissions | {"task.view": "plant"}
    denied(assign(manager, local, None))
    denied(client.get(f"/api/workers/{person(b.team).id}/account", headers=small.h))
    with SessionLocal() as db:
        assert not areas.role_within_limit(db, db.get(Role, viewer).permissions)
        assert not p.within(p.who(db, db.get(User, manager.uid)), db.get(Role, viewer).permissions)


def test_review(client, admin_h, leader_h):
    url = "/api/roles/wide-review"
    denied(client.get(url, headers=leader_h))
    one = custom(client, admin_h, **{"task.view": "all", "camera.view": "all"})
    two = role_id(client, admin_h, "member")
    narrow = custom(client, admin_h, **{"task.view": "plant"})

    def items():
        return {x["role_id"]: x for x in ok(client.get(url, headers=admin_h))}

    before = items()
    assert narrow not in before and not before[one]["reviewed"]
    assert before[one]["can_plant"] == ["task.view", "camera.view"] and "camera.view" in before[two]["keys"]

    def confirm(rid, h=admin_h):
        return client.post(f"/api/roles/{rid}/wide-review", headers=h, json=dict(revision=before[rid]["revision"]))

    denied(confirm(one, leader_h))
    with ThreadPoolExecutor(2) as pool:
        for response in pool.map(confirm, (one, two)):
            assert ok(response)["reviewed"]
    after = items()
    assert all(after[r]["reviewed"] and after[r]["reviewed_at"] and after[r]["reviewed_by"] for r in (one, two))
    for key, value, reviewed in [("camera.view", "none", True), ("task.create", "all", False)]:
        ok(client.patch(f"/api/roles/{one}", headers=admin_h,
                        json=dict(revision=items()[one]["revision"], permissions={key: value})))
        assert items()[one]["reviewed"] is reviewed
    old = confirm(one)
    assert old.status_code == 409 and old.json()["detail"] == "role changed by someone else"
    ok(client.delete(f"/api/roles/{one}", headers=admin_h))
    assert one not in items()
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.field == "wide_role_reviews"))
        member = db.get(Role, two)
        assert p.normalize(member.permissions) == p.MEMBER_PERMS


@pytest.mark.parametrize("move", ["team", "direct", "schedule"])
def test_move(client, admin_h, factory, move):
    a, b, c, manager, _ = factory
    for place in [dict(plant_id=a.plant), dict(workshop_id=b.shop), dict(workshop_id=c.shop)]:
        ok(client.post("/api/area-admins", headers=admin_h, json=dict(user_id=manager.uid, **place)))

    def manages(h, path="/api/workers"):
        rows = ok(client.get(path, headers=h))
        return next(w["manages"] for w in (rows if isinstance(rows, list) else rows["workers"]) if w["id"] == manager.id)

    assert manages(admin_h) == manages(admin_h, "/api/area-roster") == ["market", "mining"]
    assert manages(manager.h) == manages(manager.h, "/api/area-roster?plant=mining") == []
    path = f"/api/workers/{manager.id}"
    ok(client.patch(path, headers=admin_h, json=dict(team_id=b.team)))
    assert manages(admin_h) == ["market", "mining"]
    if move == "schedule":
        blocked(client.put(path + "/schedule", headers=admin_h, json=dict(team_id=c.team, effective_from=str(local_now().date()))))
        assert manages(admin_h) == ["market", "mining"]
        return
    else:
        body = dict(team_id=c.team) if move == "team" else dict(direct=True, workshop_id=c.shop)
        ok(client.patch(path, headers=admin_h, json=body))
    assert manages(admin_h) == ["market"]
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.entity == "area_admin", AuditLog.action == "delete")).all()
        assert len(logs) == 2 and all(x.extra["reason"] == "plant changed" for x in logs)


def test_no_move_for_unit_or_inactive(client, admin_h, factory):
    a, b, c, manager, _ = factory
    with SessionLocal.begin() as db:
        db.add(AreaAdmin(user_id=manager.uid, plant_id=a.plant))
        db.flush()
        db.get(Workshop, a.shop).plant = "market"
        db.flush()
        db.get(Department, a.dept).workshop_id = b.shop
        db.flush()
        w = db.get(Worker, manager.id)
        w.is_active, w.team_id = False, c.team
        db.flush()
        assert db.scalar(select(AreaAdmin.id).where(AreaAdmin.user_id == manager.uid)) is not None


def test_plant_queries(monkeypatch):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == "t1_leader1"))
        statements = []
        monkeypatch.setattr(p, "on_duty_group", lambda *args: set())
        monkeypatch.setattr(p, "group_ids", lambda *args: set())
        event.listen(db.connection(), "before_cursor_execute", lambda conn, cur, stmt, *rest: statements.append(stmt))
        w = p.who(db, u, sched=SimpleNamespace(teams=[]))
        assert w.dept_id in w.plant_depts and w.home_plant is not None
        assert len(statements) == 5  # 名册、角色、本人厂、本厂单位、本单位班组
        statements.clear()
        assert departments.current(db, u, None) == w.dept_id
        assert len(statements) == 1
