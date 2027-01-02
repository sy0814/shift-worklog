"""两个厂，A/B 是同厂两个车间，C 在外厂。"""
import json
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4

import sqlalchemy as sa
from alembic import command
from openpyxl import load_workbook
from sqlalchemy import select

from app import assistant, departments, migrate, permissions, plant_scope, task_equipment, task_service
from app.db import SessionLocal
from app.models import AreaAdmin, Attendance, AuditLog, Department, Equipment, Task, Team, User, Worker
from app.schedule_service import load_schedule
from app.security import create_token
from .test_account_limits import DAY, custom, names, ok, role_id, site
from .test_migrations import _seed, engine
from .test_plant_scope import at, blocked, denied, factory, person, task
from .test_spares_excel import commit, preview


def test_migration_0096(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0095")
        _seed(db)
        db.execute(sa.text("""INSERT INTO equipment (id, code, source_lang, translation_status,
            created_by, updated_by, created_at, updated_at, plant_id)
            SELECT 1,'EQ95','zh','done',1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,id
            FROM plants WHERE code='concentrator'"""))
        roles = sa.Table("roles", sa.MetaData(), autoload_with=db)
        for i, key in enumerate(["task.view", *permissions.GROUPS["equipment"], "camera.view", "legacy"]):
            if key != "equipment.view":
                db.execute(roles.insert().values(code=f"test{i}", **names("测试"), login_mode="password",
                           sort_order=10, permissions={key: "all", "worker.manage": "dept"}))

        def snapshot():
            return dict(db.execute(select(roles.c.code, roles.c.permissions)).all())

        before = snapshot()
        command.upgrade(cfg, "0096")
        for code, perms in snapshot().items():
            old = before[code]
            wide = any(v == "all" and k in {"task.view", *permissions.GROUPS["equipment"]} for k, v in old.items())
            assert perms == old | {"equipment.view": "all" if wide else "plant"}
        assert not db.scalar(sa.text("SELECT company_shared FROM equipment WHERE code='EQ95'"))
        db.execute(sa.text("UPDATE equipment SET company_shared=true"))
        command.downgrade(cfg, "0095")
        assert snapshot() == before
        assert "company_shared" not in {c["name"] for c in sa.inspect(db).get_columns("equipment")}
        assert db.scalar(sa.text("SELECT code FROM equipment")) == "EQ95"
        command.upgrade(cfg, "0096")
        assert db.scalar(sa.text("SELECT count(*) FROM equipment WHERE NOT company_shared")) == 1


def equipment(client, unit, **kw):
    return ok(client.post("/api/equipment", headers=unit.h, json=dict(
        code=uuid4().hex[:10], name={"zh": "试验泵"}, **kw)))


def test_visibility(client, admin_h, factory):
    a, b, c, manager, _ = factory
    h = manager.h
    local = equipment(client, b)
    foreign = equipment(client, c)
    shared = equipment(client, c, company_shared=True)
    root = f"/api/equipment/{foreign['id']}"
    assert foreign["plant_id"] == c.plant and not foreign["company_shared"]
    ok(client.post(root + "/parts", headers=c.h, json=dict(name={"zh": "部件"})))
    doc = ok(client.post(root + "/docs", headers=c.h, files={"file": ("sample.dwg", b"sample")}))
    url = f"/api/equipment/docs/{doc['id']}"
    ok(client.put(url + "/cad-text", headers=c.h, json={"items": [["Unique95", ""]]}))
    for path in (root, root + "/parts", root + "/docs", root + "/docs/search?q=Unique95",
                 root + "/wincc-points", url + "/file", url + "/file?lang=en", url + "/translation?lang=en",
                 f"/api/equipment-stats/{foreign['id']}/timeline", f"/api/equipment-stats/{foreign['id']}/breakdown"):
        denied(client.get(path, headers=h))
    for suffix, data in (("/preview", {}), ("/texts", dict(lang="en", items=[])), ("/translation", dict(lang="en"))):
        denied(client.post(url + suffix, headers=h, json=data))
    denied(client.put(url + "/cad-text", headers=h, json=dict(items=[])))
    denied(client.delete(url, headers=h))
    denied(client.post(root + "/docs", headers=h, files={"file": ("bad.txt", b"bad")}))
    denied(client.patch(root, headers=h, json={"company_shared": True}))
    denied(client.patch(f"/api/equipment/{local['id']}", headers=h, json={"company_shared": True}))
    denied(client.post("/api/equipment", headers=h, json=dict(code="test", name={"zh": "泵"}, company_shared=True)))
    assert client.post("/api/tasks", headers=h, json=task(a.team, equipment_ids=[foreign["id"]])).status_code == 400
    assert client.post("/api/equipment", headers=h, json=dict(code=shared["code"], name={"zh": "泵"})).status_code == 409

    def listed(headers):
        return {e["id"] for e in ok(client.get("/api/equipment?all_departments=true", headers=headers))}

    assert listed(at(h, c)) == {local["id"], shared["id"]}
    assert listed(c.h) == {local["id"], shared["id"], foreign["id"]}
    expert = person(a.team, custom(client, admin_h, **{"equipment.view": "all"}))
    assert foreign["id"] in listed(expert.h)
    hidden = person(a.team, custom(client, admin_h, **{"equipment.view": "none"}))
    assert not listed(hidden.h)
    denied(client.get(f"/api/equipment/{local['id']}", headers=hidden.h))
    denied(client.get(f"/api/equipment/{shared['id']}", headers=hidden.h))
    assert not ok(client.get(root, headers=expert.h))["can_manage"]
    linker = person(a.team, custom(client, admin_h, **{"wincc.link": "all", "equipment.manage": "all"}))
    denied(client.get(root + "/wincc-points", headers=linker.h))
    ok(client.get(f"/api/equipment/{local['id']}/wincc-points", headers=linker.h))
    editor = person(a.team, custom(client, admin_h, **{"equipment.manage": "all", "equipment.view": "all"}))
    assert ok(client.patch(root, headers=editor.h, json={"company_shared": False}))["can_share"]
    denied(client.get(url + "/file", headers=expert.h))
    with SessionLocal() as db:
        u = db.get(User, manager.uid)
        ctx = assistant.Ctx(db, u, permissions.who(db, u), a.dept, "zh")
        assert not assistant._equipment_ids(ctx, foreign["code"])
        assert not assistant.tool_search_documents(ctx, "Unique95")["results"]
        for q in ("", foreign["code"], "Unique95"):  # 看不到的设备也列不出资料
            assert assistant.tool_search_documents(ctx, q, foreign["code"]) == {
                "note": f"no equipment matches '{foreign['code']}'"}
        assert not ctx.sources

    ok(client.patch(root, headers=editor.h, json={"company_shared": True}))
    before = ok(client.post(url + "/preview", headers=h))
    assert not before["can_download"]
    assert ok(client.get(root + "/parts", headers=h))
    assert ok(client.get(root + "/docs/search?q=Unique95", headers=h))["items"]
    assert not ok(client.get(root + "/docs", headers=h))["can_upload"]
    denied(client.post(root + "/parts", headers=h, json=dict(name={"zh": "越权"})))
    denied(client.patch(root, headers=h, json={"model": "bad"}))
    denied(client.delete(root, headers=h))
    denied(client.delete(url, headers=h))
    denied(client.get(url + "/file", headers=h))
    with SessionLocal() as db:
        u = db.get(User, manager.uid)
        ctx = assistant.Ctx(db, u, permissions.who(db, u), a.dept, "zh")
        assert assistant.tool_search_documents(ctx, "Unique95")["results"]
    ok(client.patch(root, headers=c.h, json={"company_shared": False}))
    denied(client.post(url + "/preview", headers=h))
    assert client.get(before["url"]).content == b"sample"
    with SessionLocal() as db:
        assert len(db.scalars(select(AuditLog).where(AuditLog.entity == "equipment",
            AuditLog.entity_id == str(foreign["id"]), AuditLog.field == "company_shared")).all()) == 2


def test_no_department_and_exports(client, factory):
    a, b, c, manager, _ = factory
    local, other = equipment(client, b), equipment(client, c)
    for unit, eq in ((b, local), (c, other)):
        ok(client.post("/api/tasks", headers=unit.h, json=task(unit.team, equipment_id=eq["id"])))
        with SessionLocal.begin() as db:
            db.get(Equipment, eq["id"]).department_id = None
    h = manager.h
    rows = ok(client.get("/api/equipment", headers=h))
    assert [e["id"] for e in rows] == [local["id"]] and rows[0]["can_manage"]
    denied(client.get(f"/api/equipment/{other['id']}", headers=h))
    denied(client.patch(f"/api/equipment/{other['id']}", headers=h, json={"model": "bad"}))
    assert [x["equipment"]["id"] for x in ok(client.get("/api/equipment-stats", headers=h))["items"]] == [local["id"]]
    for path in ("equipment/export/xlsx", "equipment-stats/xlsx"):
        result = client.get("/api/" + path, headers=h)
        assert result.status_code == 200
        data = str(list(load_workbook(BytesIO(result.content)).active.values))
        assert local["code"] in data and other["code"] not in data


def test_shared_equipment_task_scope(client, admin_h, factory):
    a, b, c, _, _ = factory
    viewer = person(a.team, custom(client, admin_h, **{
        "equipment.manage": "dept", "equipment.export": "dept", "task.view": "team"}))
    h = viewer.h
    eid = equipment(client, a, company_shared=True)["id"]
    local, mine, foreign = [ok(client.post("/api/tasks", headers=u.h, json=task(
        u.team, equipment_id=eid, kind="fault"))) for u in (b, c, c)]
    with SessionLocal.begin() as db:
        db.get(Task, mine["id"]).workers = [db.get(Worker, viewer.id)]
    denied(client.get(f"/api/tasks/{local['id']}", headers=h))
    ok(client.post(f"/api/tasks/{foreign['id']}/logs", headers=c.h, json=dict(content="外厂日志", lang="zh")))
    path = f"/api/equipment/{eid}"
    assert ok(client.get(path, headers=a.h))["tasks_total"] == 3
    assert ok(client.get(path, headers=h))["tasks_total"] == 2
    assert ok(client.get("/api/equipment", headers=h))[0]["tasks_open"] == 2
    stats = "/api/equipment-stats"
    params = {"start": local["shift_date"], "end": local["shift_date"]}
    summary = ok(client.get(stats, headers=h, params=params))
    assert summary["unique_faults"] == 2 and summary["items"][0]["logs"] == 0
    allowed = {local["id"], mine["id"]}
    timeline = ok(client.get(f"{stats}/{eid}/timeline", headers=h, params=params))
    assert {x["task_id"] for x in timeline} == allowed
    assert all(not x["logs"] for x in timeline)
    breakdown = ok(client.get(f"{stats}/{eid}/breakdown", headers=h, params=params))
    assert breakdown["categories"]["unclassified"] == 2
    data = client.get(stats + "/xlsx", headers=h, params=params)
    sheet = load_workbook(BytesIO(data.content)).worksheets[1]
    assert {r[1] for r in sheet.iter_rows(min_row=2, values_only=True)} == allowed


def test_equipment_timeline_only_visible_handover_segments(client, factory):
    a, b, c, manager, _ = factory
    eid = equipment(client, a, company_shared=True)["id"]
    source = ok(client.post("/api/tasks", headers=a.h, json=task(a.team, equipment_id=eid)))
    received, = ok(client.post("/api/handover", headers=a.h, json=dict(task_ids=[source["id"]], to_team_id=b.team)))
    path = f"/api/equipment-stats/{eid}/timeline"
    for hidden, visible, team in [(source, received, b.team), (received, source, a.team)]:
        with SessionLocal.begin() as db:
            db.get(Task, hidden["id"]).team_id = c.team
            db.get(Task, visible["id"]).team_id = team
        row, = ok(client.get(path, headers=manager.h, params=dict(start=source["shift_date"], end=source["shift_date"])))
        assert row["task_id"] == row["last_task_id"] == visible["id"]
        assert row["team_ids"] == [team]


def test_people_and_existing_loan(client, admin_h, factory, monkeypatch):
    a, b, c, manager, _ = factory
    monkeypatch.setattr("app.schedule_service.local_now", lambda: datetime.fromisoformat(DAY + "T10:00"))
    here, there = person(b.team), person(c.team)
    member = person(a.team)
    h = member.h

    def ids(path, headers=h):
        return {x["id"] for x in ok(client.get("/api/" + path, headers=headers))}

    assert ids("teams") == {a.team, b.team}
    assert here.id in ids("workers") and there.id not in ids("workers?include_inactive=true")
    assert there.id in ids("workers", admin_h)
    assert ids("teams?for_assignment=true", a.h) == {a.team, b.team}
    assert here.id in ids("workers?for_assignment=true", a.h)
    assert there.id not in ids("workers?for_assignment=true", a.h)
    options = ok(client.get(f"/api/assignable?team_id={a.team}&team_chosen=true", headers=a.h))
    assert options["restricted"] and here.id in options["worker_ids"] and there.id not in options["worker_ids"]
    boss = person(role=custom(client, admin_h, **{"task.view": "all"}))
    assert there.id in ids("workers", boss.h) and c.team in ids("teams", boss.h)
    denied(client.get(f"/api/workers/{there.id}/day?day={DAY}", headers=h))
    denied(client.get(f"/api/attendance?team_id={c.team}&start={DAY}&end={DAY}", headers=h))
    denied(client.get(f"/api/workers/{there.id}/schedule", headers=h))
    denied(client.delete(f"/api/workers/{there.id}/avatar", headers=h))
    equip = [equipment(client, c)["id"] for _ in range(3)]
    linked = ok(client.post("/api/tasks", headers=c.h, json=task(c.team, equipment_ids=equip[:2])))
    with SessionLocal.begin() as db:
        db.add(Attendance(day=date.fromisoformat(DAY), worker_id=member.id, team_id=c.team,
                          status="present", shift_kind="day", updated_by=member.uid, source="manual"))
    assert ids("equipment?all_departments=true") == set(equip[:2])
    ok(client.get(f"/api/equipment/{equip[1]}/docs", headers=h))
    denied(client.get(f"/api/equipment/{equip[2]}", headers=h))
    guest = ok(client.get(f"/api/attendance?team_id={c.team}&start={DAY}&end={DAY}", headers=c.h))
    assert any(w["id"] == member.id and w["name"] for w in guest["workers"])
    ok(client.put("/api/attendance", headers=manager.h, json=dict(day=DAY, worker_id=member.id, team_id=c.team,
        status="present", shift_kind="day", note="补记")))
    ok(client.put("/api/attendance", headers=admin_h, json=dict(day=DAY, worker_id=member.id, status="default")))
    assert not ids("equipment?all_departments=true")
    with SessionLocal.begin() as db:
        db.get(Task, linked["id"]).workers = [db.get(Worker, member.id)]
    path = f"/api/tasks/{linked['id']}"
    assert ok(client.get(path, headers=h))["workers"][0]["name"]
    ok(client.patch(path, headers=c.h, json={"content": "继续", "lang": "zh"}))
    ok(client.post(path + "/status", headers=c.h, json={"status": "done"}))
    assert ids("equipment?all_departments=true") == set(equip[:2])


def test_assignable_on_duty(client, factory):
    a, b, c, manager, _ = factory
    here, elsewhere, foreign = person(a.team), person(b.team), person(c.team)
    params = dict(team_id=a.team, team_chosen=True)
    for headers in (a.h, manager.h, here.h):
        options = ok(client.get("/api/assignable", headers=headers, params=params))
        assert here.id in options["on_duty_ids"]
        assert elsewhere.id not in options["on_duty_ids"]
        assert foreign.id not in options["worker_ids"]
        if headers == here.h:
            assert options["on_duty_ids"] == options["worker_ids"]
        else:
            assert elsewhere.id in options["worker_ids"]
    rec = ok(client.get("/api/dispatch/recommend", headers=a.h, params=params))
    assert {r["worker_id"] for r in rec["items"]} == set(options["on_duty_ids"])


def test_inactive_plant_does_not_expand_assignment(client, admin_h, rollback_case):
    a = site(client, admin_h, "concentrator")
    b = site(client, admin_h, "mining")
    company = person()
    for active in (True, False):
        with SessionLocal.begin() as db:
            db.get(Department, b.dept).is_active = active
            db.flush()
            assert db.scalar(select(plant_scope.multiple_plants())) is active
            assert (company.id in db.scalars(plant_scope.local_workers(a.dept))) is not active
        options = ok(client.get(f"/api/assignable?team_id={a.team}&team_chosen=true", headers=a.h))
        assert options["restricted"] is active
        if not active:
            assert options["on_duty_ids"] == options["worker_ids"]


def test_admin_cross_plant_changes(client, factory):
    a, b, c, _, _ = factory
    here, there = person(b.team), person(c.team)
    h = a.h
    initial = ok(client.post("/api/tasks", headers=h, json=task(a.team, status="in_progress")))
    tid = initial["id"]
    assert c.team not in initial["continuation_teams"] and b.team in initial["continuation_teams"]
    other = ok(client.post("/api/tasks", headers=h, json=task(a.team, worker_ids=[here.id])))["id"]
    blocked(client.post("/api/handover", headers=h, json=dict(task_ids=[other, tid], to_team_id=c.team)))
    blocked(client.get(f"/api/handover/default?team_id={c.team}", headers=h))
    blocked(client.get(f"/api/handover/default?team_id={c.team}&task_ids={tid}", headers=h))
    blocked(client.post(f"/api/tasks/{tid}/continue", headers=h, json={"team_id": c.team}))
    for change in (dict(lead_worker_id=there.id), dict(worker_ids=[there.id])):
        blocked(client.patch(f"/api/tasks/{tid}", headers=h, json=change))
        blocked(client.post("/api/tasks", headers=h, json=task(a.team, **change)))
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    blocked(client.post("/api/tasks", headers=h, json=task(c.team, planned_at=future)))
    blocked(client.post("/api/tasks", headers=h | {"X-Pinned-Department": "1"}, json=task(c.team)))
    blocked(client.put("/api/attendance", headers=h, json=dict(day=DAY, worker_id=here.id, team_id=c.team,
        status="present", shift_kind="day")))
    blocked(client.put("/api/attendance/batch", headers=h, json=dict(start=DAY, end=DAY, team_id=a.team,
        worker_ids=[here.id, there.id], status="present", shift_kind="day")))
    swap = dict(team_a=a.team, team_b=c.team, start=DAY, end=DAY)
    for endpoint in ("swap", "preview"):
        blocked(client.post("/api/team-shifts/" + endpoint, headers=h, json=swap))
    blocked(client.post("/api/team-shifts/confirm", headers=h, json={"change": swap, "revision": "old"}))
    temporary = ok(client.post("/api/teams", headers=c.h, json=names("临时", kind="manual", active_from=DAY)))
    blocked(client.patch(f"/api/workers/{here.id}", headers=h, json={"team_id": temporary["id"]}))
    blocked(client.put(f"/api/workers/{here.id}/schedule", headers=h, json=dict(team_id=c.team, effective_from=DAY)))
    proj = dict(name="检修", team_id=a.team, lang="zh")
    for change in (dict(team_id=c.team), dict(worker_id=there.id)):
        blocked(client.post("/api/projects", headers=h, json=proj | {"subs": [dict(content="检查", **change)]}))
    project = ok(client.post("/api/projects", headers=h, json=proj | {
        "subs": [dict(content="拆", team_id=b.team)]}))
    path = f"/api/projects/{project['id']}/subs"
    for change in (dict(team_id=c.team), dict(worker_id=there.id)):
        blocked(client.post(path, headers=h, json=dict(lang="zh", subs=[dict(content="修", **change)])))
        blocked(client.post(f"{path}/{project['subs'][0]['id']}/assign", headers=h, json=change))
    inspect = dict(name="检查", content="巡查", kind="daily", assign="fixed", team_id=a.team)
    for change in (dict(team_id=c.team), dict(worker_ids=[there.id]), dict(sub_items=[dict(content="查", team_id=c.team)])):
        blocked(client.post("/api/inspections", headers=h, json=inspect | change))
    template = ok(client.post("/api/inspections", headers=h, json=inspect | dict(worker_ids=[here.id])))
    ok(client.put("/api/attendance", headers=h, json=dict(day=DAY, worker_id=here.id, team_id=a.team,
        status="present", shift_kind="day")))
    ok(client.post("/api/handover", headers=h, json=dict(task_ids=[other], to_team_id=b.team)))
    ok(client.patch(f"/api/workers/{here.id}", headers=h, json={"team_id": c.team}))
    ok(client.put(f"/api/inspections/{template['id']}", headers=h,
                  json=inspect | dict(worker_ids=[here.id], name="改名")))
    blocked(client.post(f"/api/inspections/{template['id']}/run-now", headers=h))


def test_role_and_offline(client, factory, admin_h):
    a, b, c, manager, _ = factory
    role = ok(client.post("/api/roles", headers=a.h, json=names("本单位角色", department_id=a.dept)))
    path = f"/api/roles/{role['id']}"
    assert role["permissions"]["equipment.view"] == "plant"
    saved = ok(client.patch(path, headers=manager.h, json=names("改名", revision=role["revision"],
                                                              permissions=role["permissions"])))
    change = dict(revision=saved["revision"], permissions={"equipment.view": "all"})
    denied(client.patch(path, headers=manager.h, json=change))
    ok(client.patch(path, headers=a.h, json=change))
    reviews = ok(client.get("/api/roles/wide-review", headers=admin_h))
    review = next(x for x in reviews if x["role_id"] == role["id"])
    assert "equipment.view" in review["can_plant"] and not review["reviewed"]
    pinned = manager.h | {"X-Pinned-Department": "1"}
    blocked(client.post("/api/tasks", headers=at(pinned, c), json=task(c.team)))
    ok(client.post("/api/tasks", headers=at(pinned, b), json=task(b.team)))


def test_existing_handover(client, factory):
    a, b, c, manager, _ = factory
    source = ok(client.post("/api/tasks", headers=a.h, json=task(a.team)))
    received, = ok(client.post("/api/handover", headers=a.h, json=dict(task_ids=[source["id"]], to_team_id=b.team)))
    # 模拟升级前已有一条跨厂移交，保留真实移交链和接班记录。
    with SessionLocal.begin() as db:
        db.get(Task, received["id"]).team_id = c.team
    path = f"/api/tasks/{received['id']}"
    assert ok(client.get(path, headers=c.h))["team_id"] == c.team
    ok(client.patch(path, headers=c.h, json=dict(content="接着做", lang="zh")))
    ok(client.post(path + "/status", headers=c.h, json={"status": "done"}))
    assert ok(client.get(f"/api/tasks/{source['id']}", headers=manager.h))["status"] == "handed_over"


def legacy_headers(team):
    with SessionLocal.begin() as db:
        user = User(username=uuid4().hex, team_id=team, role="staff", full_name="旧班组账号", password_hash="-")
        db.add(user)
        db.flush()
        return {"Authorization": "Bearer " + create_token(user)}


def listed(client, h, path="equipment?all_departments=true"):
    return {row["id"] for row in ok(client.get("/api/" + path, headers=h))}


def test_company_and_legacy_accounts(client, admin_h, factory):
    a, b, c, _, role = factory
    local, foreign = equipment(client, b), equipment(client, c)
    root = f"/api/equipment/{foreign['id']}"
    doc = ok(client.post(root + "/docs", headers=c.h, files={"file": ("demo.dwg", b"test")}))
    there = person(c.team)
    for account in (person(), person(role=role)):
        h = account.h
        assert listed(client, h) == {local["id"], foreign["id"]}
        assert there.id in listed(client, h, "workers") and c.team in listed(client, h, "teams")
        assert not ok(client.get(root, headers=h))["can_manage"]
        assert ok(client.get(root + "/docs", headers=h))["items"][0]["id"] == doc["id"]
        ok(client.post(f"/api/equipment/docs/{doc['id']}/preview", headers=h))
        denied(client.patch(root, headers=h, json={"model": "不能改"}))
        with SessionLocal() as db:
            w = permissions.who(db, db.get(User, account.uid))
            assert w.company_direct and w.has("equipment.view")
            assert not w.has("equipment.manage") and not w.has("worker.manage")
    explicit_none = person(role=custom(client, admin_h, **{"equipment.view": "none"}))
    assert not listed(client, explicit_none.h)
    denied(client.get(root + "/docs", headers=explicit_none.h))
    h = legacy_headers(a.team)
    assert ok(client.get("/api/auth/me", headers=h))["home_plant"] == "mining"
    assert listed(client, h) == {local["id"]}
    assert listed(client, h, "teams") == {a.team, b.team}
    assert there.id not in listed(client, h, "workers")
    ok(client.get(f"/api/equipment/{local['id']}/docs", headers=h))
    denied(client.get(root, headers=h))
    denied(client.get(root + "/docs", headers=h))


def test_acting_equipment(client, factory):
    a, b, c, _, _ = factory
    target, sibling, common, home = [equipment(client, unit)["id"] for unit in (a, b, a, c)]
    away, company = person(plant_id=c.plant), person()
    with SessionLocal.begin() as db:
        db.get(Equipment, common).department_id = None
        db.add(AreaAdmin(user_id=away.uid, workshop_id=a.shop))
        db.add(AreaAdmin(user_id=company.uid, plant_id=a.plant))
    root = f"/api/equipment/{target}"
    assert listed(client, away.h) == {home}
    denied(client.get(root, headers=away.h))
    for account in (away, company):
        h = at(account.h, a)
        assert {home, common, target, sibling} <= listed(client, h)
        assert ok(client.get(root, headers=h))["can_manage"]
        ok(client.patch(root, headers=h, json={"model": str(account.uid)}))
        ok(client.post(root + "/docs", headers=h, files={"file": ("demo.dwg", str(account.uid).encode())}))
        new = ok(client.post("/api/equipment", headers=h, json=dict(code=uuid4().hex, name={"zh": "新泵"})))
        assert new["plant_id"] == a.plant and new["can_manage"]
        for eid in (common, sibling, home):
            path = f"/api/equipment/{eid}"
            assert not ok(client.get(path, headers=h))["can_manage"]
            denied(client.patch(path, headers=h, json={"model": "不允许"}))
            assert not ok(client.get(path + "/docs", headers=h))["can_upload"]
        denied(client.patch(root, headers=account.h, json={"model": "已退出代管"}))
    # 本人的厂不改变，切到未获任命的车间也不能借用上次的代管。
    assert listed(client, at(away.h, b)) == {home}
    denied(client.get(root + "/docs", headers=away.h))


def test_default_department_unchanged(client, factory):
    a, _, c, _, _ = factory
    for account in (person(plant_id=a.plant), person(workshop_id=a.shop)):
        with SessionLocal() as db:
            user = db.get(User, account.uid)
            assert permissions.who(db, user).home_plant == a.plant
            assert departments.dept_of_user(db, user) is None
            default = departments.default_id(db)
            assert default != a.dept
            assert departments.current(db, user, None) == default
            assert departments.current(db, user, str(c.dept)) == default


def test_preserve_hidden_task_devices(client, admin_h, factory):
    a, b, c, _, role = factory
    manager = person(b.team, role)  # 能编辑 A 单位的任务，但不属于当前负责班组
    hidden, middle, last, extra = [equipment(client, unit)["id"] for unit in (c, a, c, a)]
    part = ok(client.post(f"/api/equipment/{hidden}/parts", headers=c.h, json={"name": {"zh": "电机"}}))[0]
    devices = [dict(equipment_id=hidden, result="fixed", part_id=part["id"], fault_category="electrical"),
               dict(equipment_id=middle, result="normal"),
               dict(equipment_id=last, result="pending", fault_category="mechanical"),
               dict(equipment_id=extra)]
    t = ok(client.post("/api/tasks", headers=a.h, json=task(a.team, kind="fault", devices=devices)))
    url = f"/api/tasks/{t['id']}"
    h = manager.h
    with SessionLocal.begin() as db:
        rows = task_equipment.rows(db, [db.get(Task, t["id"])])[t["id"]]
        rows[0].classify_source = "ai"
    out = ok(client.get(url, headers=h))
    assert out["equipment_ids"] == [middle, extra] and out["equipment"]["id"] == middle
    ok(client.patch(url, headers=h, json=dict(content="改内容", lang="zh", equipment_id=middle)))
    assert ok(client.get(url, headers=admin_h))["equipment_ids"] == [hidden, middle, last, extra]
    added = equipment(client, a)["id"]
    ok(client.patch(url, headers=h, json={"equipment_ids": [added, middle, extra]}))
    assert ok(client.get(url, headers=admin_h))["equipment_ids"] == [hidden, added, middle, last, extra]
    ok(client.patch(url, headers=h, json=dict(kind="maintenance", devices=[
        dict(equipment_id=extra, result="normal"), dict(equipment_id=middle, result="fixed")])))
    assert ok(client.get(url, headers=admin_h))["equipment_ids"] == [hidden, extra, last, middle]
    assert client.put(url + "/devices", headers=h, json={"devices": [
        dict(equipment_id=hidden, result="normal")]}).status_code == 400
    ok(client.patch(url, headers=h, json={"equipment_ids": []}))
    ok(client.patch(url, headers=h, json=dict(equipment_id=None, equipment_part_id=None, fault_category=None)))
    assert not ok(client.get(url, headers=h))["devices"]
    final = ok(client.get(url, headers=admin_h))
    assert final["equipment_ids"] == [hidden, last] and final["equipment"]["id"] == hidden
    first, second = final["devices"]
    assert (first["part_id"], first["result"], first["fault_category"], first["classify_source"]) == (
        part["id"], "fixed", "electrical", "ai")
    assert (second["result"], second["fault_category"]) == ("pending", "mechanical")


def test_task_history_filters_device_values(client, factory):
    a, b, c, _, role = factory
    h = person(b.team, role).h
    hidden, local = equipment(client, c), equipment(client, a)
    part = ok(client.post(f"/api/equipment/{hidden['id']}/parts", headers=c.h, json={"name": {"zh": "外厂部件"}}))[0]
    devices = [dict(equipment_id=hidden["id"], part_id=part["id"], result="pending", fault_category="mechanical"),
               dict(equipment_id=local["id"], result="normal")]
    t = ok(client.post("/api/tasks", headers=a.h, json=task(a.team, devices=devices)))
    url = f"/api/tasks/{t['id']}"
    ok(client.patch(url, headers=a.h, json={"devices": devices[1:]}))
    history = ok(client.get(url + "/history", headers=h))
    rows = {row["field"]: row for row in history}
    created = json.loads(rows[None]["new_value"])
    assert created["equipment_id"] == local["id"] and created["equipment_ids"] == [local["id"]]
    assert rows["equipment_id"]["old_value"] is None
    assert json.loads(rows["equipment_ids"]["old_value"]) == [local["id"]]
    assert created["devices"] == json.loads(rows["devices"]["old_value"]) == json.loads(rows["devices"]["new_value"])
    assert [d["equipment_id"] for d in created["devices"]] == [local["id"]]
    assert all(not r["part_names"] and hidden["code"] not in r["equipment_codes"].values() for r in history)
    original = ok(client.get(url + "/history", headers=a.h))
    assert json.loads(original[0]["new_value"])["devices"][0]["part_id"] == part["id"]


def test_preserve_hidden_project_and_spare(client, admin_h, factory):
    a, _, _, _, _ = factory
    role = custom(client, admin_h, **{"equipment.view": "none", "project.manage": "dept",
                                      "spare.view": "dept", "spare.manage": "dept", "task.view": "dept"})
    h = person(role=role, department_id=a.dept).h
    machine = equipment(client, a)["id"]
    p = ok(client.post("/api/projects", headers=a.h, json=dict(name="检修", team_id=a.team, lang="zh",
        equipment_id=machine, subs=[dict(content="检查", team_id=a.team)])))
    url = f"/api/projects/{p['id']}"
    assert ok(client.get(url, headers=h))["equipment_id"] is None
    ok(client.patch(url, headers=h, json=dict(equipment_id=None, name="检修二", lang="zh")))
    after = ok(client.get(url, headers=a.h))
    assert after["equipment_id"] == machine and after["subs"][0]["equipment_ids"] == [machine]
    s = ok(client.post("/api/spares", headers=a.h, json=dict(name={"zh": "备件"}, equipment_ids=[machine])))
    url = f"/api/spares/{s['id']}"
    assert not ok(client.get(url, headers=h))["equipment_ids"]
    ok(client.patch(url, headers=h, json=dict(model="改型号", equipment_ids=[])))
    # 防止互相覆盖：窗口里没显示的设备不算别人改过
    ok(client.patch(url, headers=h, json=dict(equipment_ids=[], expected=dict(equipment_ids=[]))))
    assert ok(client.get(url, headers=a.h))["equipment_ids"] == [machine]
    ok(client.patch(url, headers=a.h, json={"equipment_ids": []}))
    assert not ok(client.get(url, headers=a.h))["equipment_ids"]


def test_spare_issue_equipment_scope(client, admin_h, factory):
    a, _, _, _, _ = factory
    h = person(a.team, custom(client, admin_h, **{
        "equipment.view": "none", "spare.view": "dept", "spare.manage": "dept", "spare.adjust": "dept"})).h
    hidden, stopped = equipment(client, a), equipment(client, a)
    ok(client.post(f"/api/equipment/{hidden['id']}/parts", headers=a.h,
                   json=dict(name={"zh": "隐藏部件"}, model="ABC1234")))
    base = "/api/spares"
    body = dict(name={"zh": "轴承"}, model="ABC123")
    spare = ok(client.post(base, headers=a.h, json=dict(**body, equipment_ids=[hidden["id"], stopped["id"]])))
    ok(client.post(base, headers=a.h, json=body))
    ok(client.patch(f"/api/equipment/{stopped['id']}", headers=a.h, json={"is_active": False}))
    ok(client.post(base + "/self-check", headers=a.h))
    url = f"{base}/{spare['id']}"
    assert not ok(client.get(url + "/equipment-links", headers=h))
    issues = base + "/issues"
    rows = ok(client.get(issues, headers=h))["items"]
    mapping = next(r for r in rows if r["raw"]["check_code"] == "equipment_mapping")
    assert not mapping["invalid_equipment"] and not mapping["raw"]["equipment_ids"]
    assert not ok(client.get(issues, headers=h, params={"q": "隐藏部件"}))["total"]
    for row in rows:
        if row["spare_id"] == spare["id"] and row["raw"]["check_code"] in ("no_part", "equipment_mapping"):
            detail = ok(client.get(f"{issues}/{row['id']}/explain", headers=h))
            assert not detail["equipment"] and not detail.get("candidates")
    duplicate = next(r for r in rows if r["raw"]["check_code"] == "duplicate")
    merge = dict(issue_id=duplicate["id"], keep_id=spare["id"])
    for path, data in [(url + "/unlink", dict(note="核对")), (base + "/merge/preview", merge),
                       (issues + "/batch", dict(ids=[mapping["id"]], action="unlink", note="核对"))]:
        r = client.post(path, headers=h, json=data)
        assert r.status_code == 409 and hidden["code"] not in r.text and stopped["code"] not in r.text
    assert set(ok(client.get(url, headers=a.h))["equipment_ids"]) == {hidden["id"], stopped["id"]}


def test_spare_undo_rechecks_changed_equipment(client, admin_h, factory):
    a, _, _, _, _ = factory
    h = person(a.team, custom(client, admin_h, **{
        "equipment.view": "none", "spare.view": "dept", "spare.manage": "dept"})).h
    old, new, hidden = [equipment(client, a)["id"] for _ in range(3)]
    t = ok(client.post("/api/tasks", headers=a.h, json=task(a.team, equipment_ids=[old, new])))
    spare = ok(client.post("/api/spares", headers=a.h, json=dict(name={"zh": "轴承"}, equipment_ids=[old, hidden])))
    url = f"/api/spares/{spare['id']}"
    change = client.patch(url, headers=h, json={"equipment_ids": [new]})
    ok(change)
    undo = f"/api/undo/spare/{spare['id']}/{change.headers['X-Change-Id']}"
    ok(client.get(undo, headers=h))
    for visible in ([old], [new]):
        ok(client.patch(f"/api/tasks/{t['id']}", headers=a.h, json={"equipment_ids": visible}))
        for method in (client.get, client.post):
            r = method(undo, headers=h)
            assert r.status_code == 409 and r.json() == {"detail": "record changed by others"}
        assert set(ok(client.get(url, headers=a.h))["equipment_ids"]) == {new, hidden}
    ok(client.patch(f"/api/tasks/{t['id']}", headers=a.h, json={"equipment_ids": [old, new]}))
    ok(client.post(undo, headers=h))
    assert set(ok(client.get(url, headers=a.h))["equipment_ids"]) == {old, hidden}


def test_concentrator_only_before_0096(client, admin_h, rollback_case):
    """单厂对照 0094 的范围：全名册、全部班组和设备，派工返回当班名单，管理员另可选未当班者。"""
    a, b = [site(client, admin_h, "concentrator") for _ in range(2)]
    with SessionLocal() as db:
        plant = db.get(Department, a.dept).plant_id
        assert set(db.scalars(select(Department.plant_id))) == {plant}
    head = person(plant_id=plant)
    with SessionLocal.begin() as db:
        db.add(AreaAdmin(user_id=head.uid, plant_id=plant))
    member = person(a.team)
    leader = person(a.team, role_id(client, admin_h, "leader"))
    unit_admin = person(a.team, role_id(client, admin_h, "dept_admin"))
    company = person()
    person(b.team)
    cases = [(member.h, True), (leader.h, True), (unit_admin.h, False), (at(head.h, a), False),
             (company.h, True), (legacy_headers(a.team), True)]
    local, other = equipment(client, a), equipment(client, b)
    root = f"/api/equipment/{other['id']}"
    doc = ok(client.post(root + "/docs", headers=b.h, files={"file": ("single.dwg", b"one")}))
    t = ok(client.post("/api/tasks", headers=a.h, json=task(a.team)))
    support = person()
    with SessionLocal.begin() as db:
        db.add(Attendance(day=date.fromisoformat(t["shift_date"]), worker_id=support.id, team_id=a.team,
                          status="present", shift_kind=t["shift_kind"], updated_by=head.uid, source="manual"))
    with SessionLocal() as db:
        workers = set(db.scalars(select(Worker.id).where(Worker.is_active.is_(True))))
        teams = set(db.scalars(select(Team.id)))
        machines = set(db.scalars(select(Equipment.id).where(Equipment.is_active.is_(True))))
        sched = load_schedule(db)
        on_duty = task_service.assignable_ids(db, sched, a.team, date.fromisoformat(t["shift_date"]), t["shift_kind"])
        assert {member.id, support.id} <= on_duty
    for h, restricted in cases:
        assert listed(client, h) == machines
        assert ok(client.get(f"/api/equipment/{local['id']}", headers=h))["id"] == local["id"]
        assert ok(client.get(root + "/docs", headers=h))["items"][0]["id"] == doc["id"]
        ok(client.post(f"/api/equipment/docs/{doc['id']}/preview", headers=h))
        assert listed(client, h, "workers") == workers
        assert listed(client, h, "teams") == teams
        options = ok(client.get(f"/api/assignable?task_id={t['id']}", headers=h))
        assert options["restricted"] is restricted
        assert set(options["worker_ids"]) == on_duty
        assert options["on_duty_ids"] == options["worker_ids"]


def test_spare_replace_only_visible_links(client, admin_h, factory):
    a, _, _, _, _ = factory
    role = custom(client, admin_h, **{"equipment.view": "none", "spare.view": "dept", "spare.manage": "dept",
                                      "spare.import": "dept"})
    h = person(a.team, role).h
    hidden, local, new = [equipment(client, a) for _ in range(3)]
    # 班组只通过在办任务看得到其中两台。
    t = ok(client.post("/api/tasks", headers=a.h, json=task(a.team, equipment_ids=[local["id"], new["id"]])))
    part = ok(client.post("/api/spares", headers=a.h, json=dict(code="SP95", name={"zh": "电机"},
        model="M95", equipment_ids=[hidden["id"], local["id"]])))
    path = f"/api/spares/{part['id']}"
    assert ok(client.get(path, headers=h))["equipment_ids"] == [local["id"]]
    changed = preview(client, {"h": h}, [["备件编码", "适用设备编号"], ["SP95", new["code"]]],
                      equipment_mode="replace")
    assert changed["valid"] and changed["rows"][0]["removed"] == [local["code"]]
    for ids in ([local["id"]], [new["id"]], [hidden["id"], local["id"], new["id"]]):
        ok(client.patch(f"/api/tasks/{t['id']}", headers=a.h, json={"equipment_ids": ids}))
        refused = commit(client, {"h": h}, changed)
        assert refused.status_code == 409 and refused.json()["detail"] == "spare import changed; preview again"
        assert set(ok(client.get(path, headers=a.h))["equipment_ids"]) == {hidden["id"], local["id"]}
    ok(client.patch(f"/api/tasks/{t['id']}", headers=a.h, json={"equipment_ids": [local["id"], new["id"]]}))
    ok(commit(client, {"h": h}, changed))
    assert set(ok(client.get(path, headers=a.h))["equipment_ids"]) == {hidden["id"], new["id"]}


def test_wincc_anomalies_equipment_scope(client, admin_h, factory):
    """异常预警跟设备走：别的厂的设备不列、不能标，标了全公司共用才看得到。"""
    from app.models import WinccAnomaly
    a, _, c, _, _ = factory
    viewer = person(a.team, custom(client, admin_h, **{"equipment.view": "plant", "wincc.view": "all", "wincc.edit": "all"}))
    mine, other = equipment(client, a)["id"], equipment(client, c)["id"]
    with SessionLocal.begin() as db:
        rows = [WinccAnomaly(plant_id=plant, equipment_id=eid, kind="stop", start=3600, end=7200)
                for plant, eid in ((a.plant, mine), (c.plant, other))]
        db.add_all(rows)
        db.flush()
        ids = [r.id for r in rows]

    def seen(h):
        return {i["id"] for pid in (a.plant, c.plant)
                for i in ok(client.get("/api/wincc/anomalies", headers=h, params={"plant_id": pid}))["items"]} & set(ids)

    assert seen(viewer.h) == {ids[0]} and seen(admin_h) == set(ids)
    ok(client.post(f"/api/wincc/anomalies/{ids[0]}?plant_id={a.plant}", headers=viewer.h, json={"verdict": "real"}))
    denied(client.post(f"/api/wincc/anomalies/{ids[1]}?plant_id={c.plant}", headers=viewer.h, json={"verdict": "real"}))
    with SessionLocal.begin() as db:
        db.get(Equipment, other).company_shared = True
    assert seen(viewer.h) == set(ids)
