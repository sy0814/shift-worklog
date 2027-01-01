"""各厂日历、未闭环警示和设备编号。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from threading import Barrier

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import select, text

from app import analysis, assistant, attendance_service, audit_read, explain, inspection_service, migrate, permissions, roster, task_service
from app.db import SessionLocal
from app.models import (Attendance, AuditLog, Department, Equipment, Holiday, InspectionTemplate, PlantSetting,
                        ShiftConfig, Task, Team, User, Worker, WorkerSchedule, utcnow)
from app.routers.export import build_workbook
from app.schedule_service import load_schedule
from .test_account_limits import names, ok, site
from .test_migrations import _seed, engine
from .test_plant_scope import task
from .test_spares_excel import commit, find_part, preview, workbook

STARTS = dict(day_start="06:00", middle_start="14:00", night_start="22:00")
NOW = datetime(2030, 4, 1, 22, 30)
DAY = date(2030, 4, 2)


def test_0097_data_roundtrip(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0096")
        _seed(db)
        db.execute(text("INSERT INTO shift_config (id, day_start, middle_start, night_start) "
                        "VALUES (1, '08:00:00', '16:00:00', '23:30:00')"))
        db.execute(text("INSERT INTO holidays (day, kind, name) VALUES ('2030-04-01', 'workday', '补班')"))
        db.execute(text("INSERT INTO app_settings (key, value) VALUES ('overdue_hours', '17')"))
        db.execute(text("""INSERT INTO equipment (code, source_lang, translation_status, created_by,
            updated_by, created_at, updated_at, plant_id)
            SELECT 'E97','zh','done',1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,id
            FROM plants WHERE code='concentrator'"""))
        home = db.scalar(text("SELECT id FROM plants WHERE code='concentrator'"))
        n = db.scalar(text("SELECT count(*) FROM plants"))
        # 模型对应最新迁移，核对后回到 0097 测这一版本的降级保护。
        command.upgrade(cfg, "head")
        assert migrate.schema_diff(db) == []
        command.downgrade(cfg, "0097")
        assert db.scalar(text("SELECT plant_id FROM shift_config WHERE id=1")) == home
        assert db.scalar(text("SELECT count(*) FROM shift_config WHERE day_start='08:00:00'")) == n
        assert db.scalar(text("SELECT count(*) FROM holidays WHERE kind='workday' AND name='补班'")) == n
        assert db.scalar(text("SELECT count(*) FROM plant_settings")) == n
        assert db.scalar(select(PlantSetting.value).limit(1)) == 17
        db.execute(PlantSetting.__table__.update().where(PlantSetting.plant_id == home).values(value=19))
        assert str(db.scalar(text("SELECT value FROM app_settings WHERE key='overdue_hours'"))) == "17"
        db.execute(text("UPDATE holidays SET name='选矿' WHERE plant_id=:pid"), dict(pid=home))
        command.downgrade(cfg, "0097")  # 在被测版本造跨厂重码，避免先触发 0099 的退回保护。
        db.execute(text("""INSERT INTO equipment (code, source_lang, translation_status, created_by,
            updated_by, created_at, updated_at, plant_id)
            SELECT 'E97','zh','done',1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,id FROM plants WHERE code='mining'"""))
        with pytest.raises(RuntimeError, match="duplicate equipment codes"):
            command.downgrade(cfg, "0096")
        assert migrate.current_revision(db) == "0097"
        assert db.scalar(text("SELECT count(*) FROM equipment")) == 2
        assert db.scalar(text("SELECT count(*) FROM plant_settings")) == n
        db.execute(text("UPDATE equipment SET code='M97' WHERE plant_id<>:pid"), dict(pid=home))
        command.downgrade(cfg, "0096")
        assert db.execute(text("SELECT id FROM shift_config")).scalar_one() == 1
        assert db.execute(text("SELECT name FROM holidays")).scalar_one() == "选矿"
        assert str(db.scalar(text("SELECT value FROM app_settings WHERE key='overdue_hours'"))) == "19"
        command.upgrade(cfg, "head")
        assert migrate.schema_diff(db) == []
        assert db.scalar(text("SELECT count(*) FROM holidays WHERE name='选矿'")) == n
        assert db.scalar(text("SELECT count(*) FROM equipment")) == 2
        assert sa.inspect(db).get_pk_constraint("holidays")["name"] == "pk_holidays"
        assert {c["name"] for c in sa.inspect(db).get_unique_constraints("equipment")} == {"uq_equipment_plant_id"}


def test_single_plant(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0096")
        _seed(db)
        db.execute(text("DELETE FROM plants WHERE code <> 'concentrator'"))
        db.execute(text("INSERT INTO shift_config (id, day_start, middle_start, night_start) "
                        "VALUES (1, '07:00:00', '15:00:00', '23:00:00')"))
        command.upgrade(cfg, "0097")
        with sa.orm.Session(db) as session:
            sched = load_schedule(session)
            assert len(sched.calendars) == 1
            assert sched.shift_at(NOW) == (NOW.date(), "middle")
            assert sched.shift_window(DAY, "night") == (NOW.replace(hour=23, minute=0), datetime(2030, 4, 2, 7))
            assert sched.entry_kind("22:00-22:50") == "middle"


@pytest.fixture
def mine(client, admin_h, rollback_case):
    unit = site(client, admin_h, "mining")
    unit.plant = ok(client.put("/api/shifts/config", headers=unit.h, json=STARTS))["plant_id"]
    return unit


def device(client, h, code, **kw):
    return client.post("/api/equipment", headers=h, json=dict(code=code, name={"zh": "试验泵"}, **kw))


def test_equipment_concurrent(client, admin_h):
    # 独立事务，不能用 rollback_case 的共享连接。
    other = site(client, admin_h, "mining")
    for code, headers in (("RACE1", admin_h), ("RACE2", other.h)):
        ready = Barrier(2)

        def create(shared):
            ready.wait(timeout=10)
            return device(client, admin_h if shared else headers, code, company_shared=shared)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(create, [True, False]))
        assert sorted(r.status_code for r in responses) == [201, 409]
        assert next(r for r in responses if r.status_code == 409).json()["detail"] == "equipment code already exists"


def test_codes_and_moves(client, admin_h, mine):
    a = ok(device(client, admin_h, "X97"))
    b = ok(device(client, mine.h, "X97"))
    assert a["plant_id"] != b["plant_id"]
    assert device(client, mine.h, "X97").status_code == 409
    assert device(client, mine.h, "X97", company_shared=True).status_code == 409
    x = ok(device(client, admin_h, "Y97", company_shared=True))
    assert device(client, mine.h, "Y97").status_code == 409
    root = f"/api/equipment/{a['id']}"
    for change in (dict(company_shared=True), dict(code="Y97")):
        assert client.patch(root, headers=admin_h, json=change).status_code == 409
    ok(client.patch(root, headers=admin_h, json={"is_active": False}))
    assert device(client, admin_h, "X97").status_code == 409
    ok(client.patch(root, headers=admin_h, json={"is_active": True}))
    assert client.put(f"/api/departments/{mine.dept}", headers=admin_h,
                      json=names("换厂", workshop_id=None)).status_code == 409
    with SessionLocal() as db:
        shop = db.get(Department, mine.dept).workshop_id
    assert client.put(f"/api/workshops/{shop}", headers=admin_h,
                      json=names("换厂", plant="concentrator")).status_code == 409
    candidates = ok(client.get("/api/assistant/imports", headers=mine.h))["equipment"]
    assert {e["id"] for e in candidates if e["code"] in ("X97", "Y97")} == {b["id"], x["id"]}
    rows = ok(client.get("/api/equipment?q=X97&all_departments=true", headers=admin_h))
    assert {r["plant_id"] for r in rows} == {a["plant_id"], mine.plant}
    data = workbook([["设备编号", "型号"], ["X97", "M123"]])
    result = ok(client.post("/api/equipment/import/xlsx", headers=mine.h, files={"file": ("a.xlsx", data)},
                            data={"dry_run": "false"}))
    assert result["updated"] == 1
    with SessionLocal() as db:
        assert db.get(Equipment, b["id"]).model == "M123"
        assert not db.get(Equipment, a["id"]).model
        u = db.get(User, 1)
        ctx = assistant.Ctx(db, u, permissions.who(db, u), mine.dept, "zh")
        assert [e.id for e in assistant._equipment_ids(ctx, "X97")] == [b["id"]]
        company = assistant.Ctx(db, u, ctx.who, None, "zh", company=True)
        matches = assistant.tool_recommend_workers(company, equipment="X97")["equipment"]
        assert {e["plant_id"] for e in matches} == {a["plant_id"], mine.plant}
    w = {"h": mine.h}
    plan = preview(client, w, [["备件编码", "名称", "规格型号", "适用设备编号"], ["P97", "泵", "M", "X97,Y97"]])
    assert plan["valid"]
    ok(commit(client, w, plan))
    assert set(find_part(client, w, "P97")["equipment_ids"]) == {x["id"], b["id"]}


def test_settings_copy_and_trace(client, mine, admin_h, leader_h):
    home = ok(client.get("/api/shifts/config", headers=admin_h))
    assert home["plant_id"] != mine.plant and home["day_start"] == "07:00:00"
    url = f"/api/holidays/{DAY}"
    for h, title in ((admin_h, "假日甲"), (mine.h, "假日乙")):
        row = ok(client.put(url, headers=h, json=dict(day=str(DAY), name=title)))
        assert row["plant_id"] == ok(client.get("/api/settings", headers=h))["plant_id"]
    assert client.put("/api/shifts/config", headers=leader_h, json=STARTS).status_code == 403
    ok(client.put("/api/settings", headers=admin_h, json=dict(overdue_hours=42, overdue_handovers=2)))
    assert ok(client.get("/api/settings", headers=mine.h))["overdue_hours"] == 24
    ok(client.put("/api/shifts/config", headers=admin_h, json=STARTS | {"night_start": "21:00"}))
    assert ok(client.get("/api/shifts/config", headers=mine.h))["night_start"] == "22:00:00"
    plant = ok(client.post("/api/plants", headers=admin_h, json=names("试验厂")))
    assert "timezone" not in plant
    pid = plant["id"]
    ok(client.delete(url, headers=admin_h))
    with SessionLocal.begin() as db:
        assert db.scalar(select(ShiftConfig).where(ShiftConfig.plant_id == pid)).night_start.hour == 21
        assert db.get(Holiday, (pid, DAY)).name == "假日甲"
        assert db.get(PlantSetting, (pid, "overdue_hours")).value == 42
        assert db.get(Holiday, (mine.plant, DAY)).name == "假日乙"
        team = db.get(Team, mine.team)
        team.holiday_off = True
        db.flush()
        why = explain.team_day(db, team, DAY)
        assert why["result"]["kind"] == "off" and why["steps"][-1]["name"] == "假日乙"
        rows = db.scalars(select(AuditLog).where(AuditLog.entity.in_(["shift_config", "holiday", "setting"]))).all()
        labels = audit_read.labels(db, rows, "zh")
        assert all(labels[r.id] for r in rows)
        assert {r.extra["plant_id"] for r in rows} == {home["plant_id"], mine.plant}
    ok(client.delete(f"/api/plants/{pid}", headers=admin_h))
    with SessionLocal() as db:
        for model in (ShiftConfig, PlantSetting, Holiday):
            assert not db.scalar(select(model).where(model.plant_id == pid))


def test_night_booking_continue_inspection(client, mine, admin_h, monkeypatch):
    for module in ("schedule", "departments", "tasks", "duty", "handover", "dashboard"):
        monkeypatch.setattr(f"app.routers.{module}.local_now", lambda: NOW)
    with SessionLocal.begin() as db:
        team = db.get(Team, mine.team)
        team.pattern = ["night"]
        db.flush()
        sched = load_schedule(db)
        with pytest.raises(ValueError, match="department required"):
            sched.shift_at(NOW)
        assert sched.receiving_slot(sched.team(mine.team), NOW) == (DAY, "night")
        assert sched.for_dept(1).shift_at(NOW) == (NOW.date(), "middle")
    for h, kind in ((admin_h, "middle"), (mine.h, "night")):
        assert ok(client.get("/api/shifts/now", headers=h))["current"]["kind"] == kind
        assert ok(client.get("/api/duty", headers=h))["shift_kind"] == kind
        plan = ok(client.get("/api/tasks/plan-preview", headers=h, params={"at": task_service.to_utc(NOW).isoformat()}))
        assert plan["shift_kind"] == kind
        if h == mine.h:
            assert plan["shift_date"] == str(DAY) and plan["team_id"] == mine.team
    portal = ok(client.get("/api/departments"))
    assert portal["shift_kind"] == "middle"
    assert next(x for x in portal["departments"] if x["id"] == mine.dept)["on_duty_team_ids"] == [mine.team]
    assert ok(client.get("/api/dashboard", headers=mine.h))["shift_kind"] == "middle"
    ok(client.get(f"/api/board?team_id={mine.team}", headers=admin_h))
    t = ok(client.post("/api/tasks", headers=mine.h, json=task(mine.team, status="in_progress")))
    continued = ok(client.post(f"/api/tasks/{t['id']}/continue", headers=mine.h, json={"team_id": mine.team}))
    assert (continued["shift_date"], continued["shift_kind"]) == (str(DAY), "night")
    monkeypatch.setattr("app.routers.inspections.utcnow", lambda: task_service.to_utc(NOW))
    monkeypatch.setattr(inspection_service, "utcnow", lambda: task_service.to_utc(NOW))
    rule = dict(name="巡查", content="试验", kind="shift", shift_kinds=["night"], assign="on_duty", start_date=str(DAY))
    previewed = ok(client.post("/api/inspections/preview", headers=mine.h, json=rule))
    assert previewed[0]["at"].endswith("22:00:00")
    template = ok(client.post("/api/inspections", headers=mine.h, json=rule))
    with SessionLocal.begin() as db:
        run = inspection_service.create_task(db, db.get(InspectionTemplate, template["id"]), NOW)
        created = db.get(Task, run.task_id)
        assert (created.team_id, created.shift_date, created.shift_kind) == (mine.team, DAY, "night")


def test_personal_hours_loan_and_export(client, mine, admin_h):
    with SessionLocal.begin() as db:
        team = db.get(Team, mine.team)
        team.pattern = ["22:00-22:50"]
        team.holiday_off = True
        loan = Worker(name="测试支援", team_id=5)
        member = Worker(name="测试成员", team_id=mine.team)
        db.add_all([loan, member])
        db.flush()
        db.add(Attendance(worker_id=loan.id, team_id=5, day=NOW.date(), status="present",
                          shift_kind="middle", source="manual", updated_by=1))
        db.add(Attendance(worker_id=loan.id, team_id=mine.team, day=DAY, status="present",
                          source="manual", updated_by=1))
    with SessionLocal() as db:
        sched = load_schedule(db)
        assert sched.shift_of(sched.team(mine.team), DAY) == "night"
        assert sched.for_dept(1).entry_kind("22:00-22:50") == "middle"
        w = db.get(Worker, loan.id)
        assert roster.current(db, sched, w, NOW)[:2] == (DAY, "night")
        assert roster.entry_slot(db, sched, w, sched.team(5), NOW) == (mine.team, DAY, "night")
        assert explain.worker_day(db, w, DAY)["result"]["shift_kind"] == "night"
    row = ok(client.put("/api/attendance", headers=admin_h, json=dict(
        worker_id=member.id, day=str(DAY), status="present", hours="22:00-22:50,06:00-06:30")))
    assert row["shift_kind"] == "night"
    ok(client.put("/api/attendance/batch", headers=admin_h, json=dict(
        worker_ids=[loan.id, member.id], start=str(NOW.date()), end=str(NOW.date()),
        status="present", hours="22:00-22:50")))
    with SessionLocal() as db:
        assert dict(db.execute(select(Attendance.worker_id, Attendance.shift_kind).where(
            Attendance.day == NOW.date())).all()) == {loan.id: "middle", member.id: "night"}
    ot = ok(client.post("/api/overtime", headers=mine.h,
                        json=dict(day=str(DAY), team_id=mine.team, until="08:00")))
    assert ot[0]["hours"] == 2
    holiday = DAY + timedelta(days=1)
    ok(client.put(f"/api/holidays/{holiday}", headers=mine.h, json=dict(day=str(holiday))))
    with SessionLocal() as db:
        wb = build_workbook(db, DAY, holiday, mine.team, None, "zh")
        load = next(row for row in wb.worksheets[1].values if row[0] == member.name)
        assert load[3:5] == (1, 1)
        assert load[12] == 1.5
        assert explain.worker_day(db, db.get(Worker, member.id), holiday)["result"]["status"] == "off"


def test_personal_cycles_makeup_and_member_vote(client, mine, admin_h, monkeypatch):
    monkeypatch.setattr("app.routers.projects.local_now", lambda: NOW)
    saturday = DAY + timedelta(days=5 - DAY.weekday())
    ok(client.put(f"/api/holidays/{saturday}", headers=mine.h,
                  json=dict(day=str(saturday), kind="workday", name="调休补班")))
    with SessionLocal.begin() as db:
        team = db.get(Team, mine.team)
        team.is_main = False
        team.cycle_start = DAY
        team.pattern = ["off", "day"]
        team.holiday_off = True
        member = Worker(name="个人循环", team_id=mine.team, department_id=mine.dept)
        manager = Worker(name="无班组", department_id=mine.dept)
        db.add_all([member, manager])
        db.flush()
        for w in (member, manager):
            db.add(WorkerSchedule(worker_id=w.id, effective_from=DAY, team_id=w.team_id,
                                  pattern=["22:00-22:50", "off"], cycle_start=DAY, holiday_off=True))
        db.flush()
        sched = load_schedule(db)
        assert not sched.for_dept(1).is_workday(saturday)
        assert sched.for_dept(mine.dept).is_workday(saturday)
        t = sched.team(mine.team)
        assert sched.planned_shift_of(t, saturday) == "day"
        assert sched.planned_shift_of(t, DAY) == "off"
        assert sched.shift_of(t, DAY) == "night"
        eff = attendance_service.effective(db, [member, manager], DAY, saturday, sched)
        for w in (member, manager):
            assert eff[w.id][DAY].shift_kind == eff[w.id][saturday].shift_kind == "night"
    people = ok(client.get("/api/projects/people", headers=mine.h))
    assert {r["worker_id"] for r in people if r["on_now"]} == {member.id, manager.id}


def test_overdue_mixed_tasks(client, mine, admin_h):
    ok(client.put("/api/settings", headers=mine.h, json=dict(overdue_hours=5, overdue_handovers=2)))
    ids = [ok(client.post("/api/tasks", headers=h, json=task(tid)))["id"]
           for h, tid in ((admin_h, 1), (mine.h, mine.team))]
    with SessionLocal.begin() as db:
        tasks = [db.get(Task, i) for i in ids]
        for t in tasks:
            t.chain_started_at = utcnow() - timedelta(hours=6)
        db.flush()
        user = db.get(User, 1)
        ctx = assistant.Ctx(db, user, permissions.who(db, user), None, "zh", company=True)
        assert [x.get("overdue", False) for x in assistant._rows(ctx, tasks)] == [False, True]
        assert [x.overdue for x in task_service.tasks_out(db, tasks, user)] == [False, True]
        assert set(db.scalars(select(Task.id).where(task_service.overdue_clause(db, utcnow())))) == {ids[1]}
        stats = analysis.build_stats(db, min(t.shift_date for t in tasks), max(t.shift_date for t in tasks), None, "zh")
        assert sum(r["open_overdue"] for r in stats["teams"]) == 1
    assert [t["id"] for t in ok(client.get("/api/overdue", headers=mine.h))] == [ids[1]]
    assert not ok(client.get("/api/overdue", headers=admin_h))
    dashboard = ok(client.get("/api/dashboard", headers=admin_h))
    assert next(r for r in dashboard["units"] if r["id"] == mine.dept)["overdue"] == 1
    with SessionLocal.begin() as db:
        # 历史任务的厂不随班组迁移，仍按任务的厂和移交次数判定。
        tasks = [db.get(Task, i) for i in ids]
        tasks[0].plant_id, tasks[1].plant_id = tasks[1].plant_id, tasks[0].plant_id
        for t in tasks:
            t.chain_started_at, t.handover_count = utcnow(), 2
        db.flush()
        assert set(db.scalars(select(Task.id).where(task_service.overdue_clause(db, utcnow())))) == {ids[0]}
        assert [x.overdue for x in task_service.tasks_out(db, tasks, db.get(User, 1))] == [True, False]


def test_stale_page_keeps_other_plant(client, mine, admin_h):
    """页面打开后单位换了厂：带的 plant_id 对不上就不保存。导航页每个单位显示自己厂的班次。"""
    cfg = ok(client.get("/api/shifts/config", headers=mine.h))
    other = ok(client.get("/api/shifts/config", headers=admin_h))["plant_id"]
    assert other != cfg["plant_id"]
    body = {k: cfg[k] for k in ("day_start", "middle_start", "night_start")}
    day, alert = "2031-05-01", {"overdue_hours": 9, "overdue_handovers": 2}
    for pid, code in ((other, 409), (cfg["plant_id"], 200)):
        at = {"headers": mine.h, "params": {"plant_id": pid}}
        assert client.put("/api/shifts/config", json=body, **at).status_code == code
        assert client.put("/api/settings", json=alert, **at).status_code == code
        assert client.put(f"/api/holidays/{day}", json={"day": day, "name": "节", "kind": "holiday"}, **at).status_code == code
    assert client.delete(f"/api/holidays/{day}", headers=mine.h, params={"plant_id": other}).status_code == 409
    assert client.delete(f"/api/holidays/{day}", headers=mine.h, params={"plant_id": cfg["plant_id"]}).status_code == 204
    assert all(d["shift_kind"] in ("day", "middle", "night") for d in ok(client.get("/api/departments"))["departments"])
