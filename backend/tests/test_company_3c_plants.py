"""准备、启用和运营总览。所有名称和业务均为虚构。"""

from datetime import date, timedelta
from uuid import uuid4

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from app import analysis, inspection_service, report_schedule, worker_history
from app.db import SessionLocal
from app.models import (
    Attendance, AuditLog, Department, InspectionRun, InspectionTemplate, Overtime, Plant, Project, SpareBalance,
    SpareMovement, SparePart, Task, User, WinccOutPush, WinccReport, WinccSource, Worker, utcnow,
)
from app.wincc import push, reports
from app.wincc.receiver import Receiver
from .test_account_limits import DAY, custom, names, ok, site
from .test_company_2b import equipment
from .test_plant_scope import at, denied, factory, person, task


@pytest.fixture
def preparing(client, admin_h, rollback_case):
    p = ok(client.post("/api/plants", headers=admin_h, json=names("试验厂")))
    assert p["enabled"] is False
    shop = ok(client.post("/api/workshops", headers=admin_h, json=names("模拟车间", plant=p["code"])))
    dept = ok(client.post("/api/departments", headers=admin_h, json=names("模拟单位", workshop_id=shop["id"])))
    h = admin_h | {"X-Department": str(dept["id"])}
    team = ok(client.post("/api/teams", headers=h, json=names(
        "示范班", kind="cycle", pattern=["day"], cycle_start=DAY, is_main=True)))
    w = ok(client.post("/api/workers", headers=h, json={"name": "甲", "employee_no": "DEMO", "team_id": team["id"]}))
    ok(client.put(f"/api/workers/{w['id']}/account", headers=h, json={"username": "demo99", "password": "demo1234"}))
    return p["id"], dept["id"], team["id"], w["id"], h


def test_checklist_and_enable(client, admin_h, leader_h, preparing):
    pid, _, _, _, h = preparing
    path = f"/api/plants/{pid}"
    for method, url in [("get", "/checklist"), ("post", "/enable")]:
        denied(client.request(method, path + url, headers=leader_h))
    assert client.put(path, headers=h, json=names("模拟厂", enabled=True)).status_code == 409
    role = custom(client, admin_h, **{"overview.view": "all"})

    def checklist():
        return ok(client.get(path + "/checklist", headers=h))

    info = checklist()
    assert (info["departments"], info["teams"], info["shift_reviewed"]) == (1, 1, False)
    assert role in [r["role_id"] for r in info["roles"]]
    reviews = ok(client.get("/api/roles/wide-review", headers=h))
    item = next(r for r in reviews if r["role_id"] == role)
    ok(client.post(f"/api/roles/{role}/wide-review", headers=h, json={"revision": item["revision"]}))
    assert role not in [r["role_id"] for r in checklist()["roles"]]
    cfg = ok(client.get("/api/shifts/config", headers=h))
    assert info["shifts"] == [cfg[k][:5] for k in ("day_start", "middle_start", "night_start")]
    review = f"/api/shifts/config/review?plant_id={pid}"
    denied(client.post(review, headers=leader_h))
    assert client.post(review, headers=admin_h).status_code == 409
    ok(client.post(review, headers=h))
    assert checklist()["shift_reviewed"]
    ok(client.put(f"/api/shifts/config?plant_id={pid}", headers=h, json={
        "day_start": "06:00", "middle_start": "14:00", "night_start": "22:00"}))
    assert checklist()["shifts"] == ["06:00", "14:00", "22:00"]
    for _ in range(2):
        assert ok(client.post(path + "/enable", headers=h))["enabled"]
    ok(client.post("/api/tasks", headers=h, json=task(preparing[2])))
    with SessionLocal() as db:
        home = db.scalar(select(Plant.id).filter_by(code="concentrator"))
        logs = db.scalars(select(AuditLog).filter_by(entity="plant", field="enabled", entity_id=str(pid))).all()
        assert len(logs) == 1 and logs[0].old_value == "false" and logs[0].new_value == "true"
    for ident in (pid, home):
        assert client.put(f"/api/plants/{ident}", headers=h, json=names("改名", enabled=False)).status_code == 409
    empty = ok(client.post("/api/plants", headers=admin_h, json=names("空厂")))
    info = ok(client.get(f"/api/plants/{empty['id']}/checklist", headers=admin_h))
    assert not info["shift_reviewed"] and not info["departments"] and not info["teams"]
    assert ok(client.post(f"/api/plants/{empty['id']}/enable", headers=admin_h))["enabled"]


def test_preparing_blocks_records_and_dispatch(client, admin_h, preparing):
    pid, dept, team, wid, h = preparing
    template = ok(client.post("/api/inspections", headers=h, json=dict(
        name="检查项", content="检查", kind="daily", assign="fixed", team_id=team, start_date=DAY)))
    tid = template["id"]
    with SessionLocal.begin() as db:
        db.get(InspectionTemplate, tid).next_run_at = utcnow() - timedelta(hours=1)
        # 模拟旧目录，单独验证流水入口。前台也不能新建备件。
        spare = SparePart(code="DEMO", department_id=dept, created_by=1, updated_by=1, source_lang="zh")
        db.add(spare)
        db.flush()
        sid = spare.id
    assert inspection_service.run_due() == 0
    future = str(date.today() + timedelta(days=3))
    cases = [
        ("post", "tasks", task(team)), ("post", "projects", dict(name="示范项目", team_id=team, lang="zh")),
        ("post", f"inspections/{tid}/run-now", None),
        ("post", "work-planning/windows", dict(start_date=future, end_date=future)),
        ("post", "equipment", dict(code="P99", name={"zh": "模拟泵"})),
        ("post", "spares", dict(name={"zh": "模拟轴承"})),
        ("post", f"spares/{sid}/receive", dict(quantity=5, client_id=str(uuid4()))),
        ("put", "attendance", dict(worker_id=wid, day=DAY, status="leave")),
        ("put", "attendance/batch", dict(worker_ids=[wid], start=DAY, end=DAY, status="sick")),
        ("post", "overtime", dict(day=DAY, shift_kind="day", worker_ids=[wid], until="16:00")),
    ]
    for method, url, body in cases:
        res = client.request(method, "/api/" + url, headers=h, json=body)
        assert res.status_code == 409 and res.json()["detail"] == "plant is not enabled for business records", (url, res.text)
    # 管理员换成已启用单位头，也不能给准备中的人员写入出勤。
    assert client.put("/api/attendance", headers=admin_h, json=cases[-3][2]).status_code == 409
    with SessionLocal() as db:
        assert dept not in report_schedule.departments_with_teams(db)
        day = date.fromisoformat(DAY)
        stats = analysis.build_stats(db, day, day, None, "zh", company=True)
        assert not any("试验厂" in t["team"] for t in stats["teams"])
        for model, col, value in [(Task, Task.team_id, team), (Project, Project.team_id, team),
                                  (InspectionRun, InspectionRun.template_id, tid), (Attendance, Attendance.worker_id, wid),
                                  (Overtime, Overtime.worker_id, wid), (SpareBalance, SpareBalance.spare_id, sid),
                                  (SpareMovement, SpareMovement.spare_id, sid)]:
            assert db.scalar(select(model).where(col == value)) is None
    ok(client.post(f"/api/plants/{pid}/enable", headers=admin_h))
    assert inspection_service.run_due() == 0
    with SessionLocal() as db:
        stats = analysis.build_stats(db, day, day, None, "zh", company=True)
        assert any("试验厂" in t["team"] for t in stats["teams"])
    for method, url, body in cases:
        ok(client.request(method, "/api/" + url, headers=h, json=body))


def test_department_move_to_preparing_plant(client, admin_h, preparing):
    pid, dept, _, _, _ = preparing
    with SessionLocal() as db:
        dest = db.get(Department, dept).workshop_id
        code = db.get(Plant, pid).code
    empty, busy, present = (site(client, admin_h, "concentrator") for _ in range(3))
    ok(client.post("/api/tasks", headers=busy.h, json=task(busy.team)))
    worker = person(present.team)
    ok(client.put("/api/attendance", headers=present.h, json=dict(worker_id=worker.id, day=DAY, status="leave")))
    with SessionLocal() as db:
        shop = db.get(Department, present.dept).workshop_id
    move = names("模拟单位", workshop_id=dest)
    team_move = names("模拟班组", department_id=dept, kind="manual")
    for url, body in [(f"departments/{busy.dept}", move), (f"workshops/{shop}", names("模拟车间", plant=code)),
                      (f"teams/{busy.team}", team_move), (f"teams/{present.team}", team_move)]:
        r = client.put("/api/" + url, headers=admin_h, json=body)
        assert r.status_code == 409 and r.json()["detail"] == "plant is not enabled for business records"
    assert ok(client.put(f"/api/teams/{empty.team}", headers=admin_h, json=team_move))["department_id"] == dept
    ok(client.put(f"/api/departments/{empty.dept}", headers=admin_h, json=move))
    with SessionLocal() as db:
        assert db.get(Department, empty.dept).plant_id == pid
        assert all(db.get(Department, u.dept).plant_id != pid for u in (busy, present))


def test_preparing_skips_team_change(client, preparing):
    pid, _, team, wid, h = preparing
    other = ok(client.post("/api/teams", headers=h, json=names("下一班", kind="manual")))["id"]
    day = date.today() + timedelta(days=7)
    ok(client.put(f"/api/workers/{wid}/schedule", headers=h, json={"team_id": other, "effective_from": str(day)}))
    for expected in (team, other):
        if expected == other:
            ok(client.post(f"/api/plants/{pid}/enable", headers=h))
        with SessionLocal() as db:
            worker_history.sync_current(db, day)
            assert db.get(Worker, wid).team_id == expected
            assert db.scalar(select(User.team_id).filter_by(worker_id=wid)) == expected


def test_preparing_skips_wincc_jobs(client, preparing, monkeypatch):
    pid, _, _, _, h = preparing
    with SessionLocal.begin() as db:
        source = WinccSource(code="Q", plant_id=pid, name="Demo", allowed_ip="192.0.2.1", enabled=True)
        job = WinccOutPush(plant_id=pid, name="Demo", url_enc="", enabled=True)
        report = WinccReport(plant_id=pid, name="Demo", kind="daily", lang="en", point_ids=[1],
                             time="00:00", enabled=True, feishu=True)
        db.add_all([source, report, job])
    sent = []
    monkeypatch.setattr(push, "send", lambda *args: sent.append("push"))
    monkeypatch.setattr(reports, "send", lambda *args: sent.append("report"))
    receiver = Receiver()
    assert source.code not in receiver.registered
    for url in (f"reports/{report.id}/send", f"reports/{report.id}/ai", f"out/pushes/{job.id}/test"):
        response = client.post(f"/api/wincc/{url}", headers=h, params={"plant_id": pid})
        assert response.status_code == 409 and response.json()["detail"] == "plant is not enabled for business records"
    reports.run_due()
    assert push.run(job.id) == "missing" and not sent
    with SessionLocal() as db:
        assert db.get(WinccReport, report.id).last_period is None
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.start(paused=True)
    try:
        push.start(scheduler)
        assert not scheduler.get_jobs()
        push.refresh(job.id)
        assert not scheduler.get_jobs()
        ok(client.post(f"/api/plants/{pid}/enable", headers=h))
        assert [j.args for j in scheduler.get_jobs()] == [(job.id,)]
    finally:
        push.stop()
        scheduler.shutdown()
    receiver.reload()
    assert source.code in receiver.registered
    reports.run_due()
    assert push.run(job.id) is None and sent == ["report", "push"]


def test_overview_follows_home_plant(client, admin_h, factory, monkeypatch):
    from datetime import datetime
    a, b, other, manager, _ = factory
    monkeypatch.setattr("app.routers.dashboard.local_now", lambda: datetime(2030, 4, 1, 22, 30))
    ok(client.put("/api/shifts/config", headers=a.h,
                  json={"day_start": "06:00", "middle_start": "14:00", "night_start": "22:00"}))
    for unit in (a, b, other):
        ok(client.post("/api/tasks", headers=unit.h, json=task(unit.team, status="in_progress")))
    shared = equipment(client, other, company_shared=True)["id"]
    for unit in (a, other, other):
        tid = ok(client.post("/api/tasks", headers=unit.h, json=task(
            unit.team, kind="fault", status="done", equipment_id=shared)))["id"]
        with SessionLocal.begin() as db:
            db.get(Task, tid).shift_date = date(2030, 4, 1)
    other_manager = person(other.team, custom(client, admin_h, **{"overview.view": "plant"}))
    for headers, ids, shift in [(manager.h, {a.dept, b.dept}, "night"),
                                (at(manager.h, other), {a.dept, b.dept}, "night"),
                                (other_manager.h, {other.dept}, "middle")]:
        overview = ok(client.get("/api/dashboard", headers=headers))
        assert overview["shift_kind"] == shift
        assert {u["id"] for u in overview["units"]} == ids
        assert all(u["in_progress"] == 1 for u in overview["units"])
        assert sum(u["faults_month"] for u in overview["units"]) == (2 if other.dept in ids else 1)
    all_units = ok(client.get("/api/dashboard", headers=admin_h))
    assert {a.dept, b.dept, other.dept} <= {u["id"] for u in all_units["units"]}
    assert all_units["shift_kind"] == "middle"
