"""不可移交的巡查留到后面的班：派工看有效班次，首次开始才落库。"""

from dataclasses import replace
from datetime import datetime, timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app import analysis, assistant, dispatch, inspection_service, permissions, project_service, schedule_service, task_service
from app.db import SessionLocal
from app.models import Attendance, InspectionTemplate, Task, Team, User, Worker, WorkPlan
from app.routers import assistant as assistant_router, duty, projects, tasks
from app.task_service import to_utc
from .conftest import login

NIGHT = datetime(2026, 12, 20, 4)
DAY = datetime(2026, 12, 26, 9)
ORIGINAL = ("2026-12-20", "night")
TODAY = ("2026-12-26", "day")


def slot(row):
    return row["shift_date"], row["shift_kind"]


@pytest.fixture
def clock(monkeypatch):
    def at(local):
        for module in (schedule_service, projects, project_service, tasks, duty, assistant_router):
            monkeypatch.setattr(module, "local_now", lambda: local)
        for module in (inspection_service, project_service, tasks, task_service, duty):
            monkeypatch.setattr(module, "utcnow", lambda: to_utc(local))
    at(NIGHT)
    return at


@pytest.fixture
def team(client, monkeypatch):
    with SessionLocal() as db:
        tid = db.scalar(select(Team.id).where(Team.code == "T4"))
    # 示例循环 20 日原为中班。模拟当天调成夜班，不改变其他用例的排班。
    base = schedule_service._load_base

    def schedule(db):
        sched = base(db)
        return replace(sched, overrides=sched.overrides | {(tid, NIGHT.date()): "night"})

    monkeypatch.setattr(schedule_service, "_load_base", schedule)
    return tid


@pytest.fixture
def inspection(client, admin_h, team, clock):
    def issue(**options):
        clock(NIGHT)
        r = client.post("/api/inspections", headers=admin_h, json={
            "name": "4 班巡检", "content": "配电室巡检", "kind": "daily", "at_time": "04:00",
            "start_date": str(NIGHT.date()), "assign": "fixed", "team_id": team,
            "transferable": False, "enabled": False, **options,
        })
        assert r.status_code == 201, r.text
        with SessionLocal() as db:
            template = db.get(InspectionTemplate, r.json()["id"])
            run = inspection_service.create_task(db, template, NIGHT)
            db.commit()
            tid = run.task_id or db.scalar(select(Task.id).where(Task.project_id == run.project_id))
        clock(DAY)
        return tid
    return issue


@pytest.fixture
def people(team):
    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.role == "admin"))
        new, old = (Worker(name=f"巡检 {uuid4().hex[:8]}", team_id=team) for _ in range(2))
        db.add_all([new, old])
        db.flush()
        for person, day in ((new, NIGHT.date()), (old, DAY.date())):
            db.add(Attendance(worker_id=person.id, day=day, status="leave", source="manual", updated_by=admin.id))
        db.commit()
        return new.id, old.id


def status(client, h, tid, new, **kw):
    r = client.post(f"/api/tasks/{tid}/status", headers=h, json={"status": new, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def worker_row(client, h, wid):
    data = client.get("/api/duty", headers=h).json()
    return next(w for group in data["teams"] for w in group["workers"] if w["worker"]["id"] == wid)


@pytest.mark.parametrize("project", [False, True])
def test_inspection_assignment_and_start(client, admin_h, inspection, people, team, project):
    new, old = people
    tid = inspection(sub_items=[{"content": "检查电表"}] if project else [])
    h = login(client, "t4_leader1", "t4_leader1")
    url = f"/api/tasks/{tid}"
    task = client.get(url, headers=h).json()
    assert task["kind"] == "inspection" and task["inspection_id"] and not task["transferable"]
    assert slot(task) == ORIGINAL and slot(task["current_shift"]) == TODAY
    choices = client.get("/api/assignable", headers=h, params={"task_id": tid}).json()
    assert choices["restricted"] and slot(choices) == TODAY
    assert new in choices["worker_ids"] and old not in choices["worker_ids"]
    assert slot(client.get("/api/dispatch/recommend", headers=h, params={"task_id": tid}).json()) == TODAY

    def assign(wid):
        if project:
            return client.post(f"/api/projects/{task['project']['id']}/subs/{tid}/assign",
                               headers=h, json={"worker_id": wid})
        return client.patch(url, headers=h, json={"lead_worker_id": wid})

    assert assign(old).status_code == 400
    assert client.patch(url, headers=h, json={"worker_ids": [old]}).status_code == 400
    saved = assign(new).json()
    assert saved["lead"]["id"] == new and slot(saved) == ORIGINAL
    row = worker_row(client, h, new)
    assert row["status"] == "assigned" and row["leftover_count"] == 0
    assert [t["id"] for t in row["tasks"]] == [tid]
    with SessionLocal() as db:
        assert dispatch.recommend(db, {new}, today=DAY.date(), now=to_utc(DAY))[0]["assigned"] == 1
        user = db.get(User, db.get(Task, tid).created_by)
        ctx = assistant.Ctx(db, user, permissions.who(db, user), db.get(Team, team).department_id, "zh", now=DAY)
        assert assistant._busy(ctx, {new}) == {new: "assigned"}

    started = status(client, h, tid, "in_progress")
    assert slot(started) == TODAY and started["current_shift"] is None
    assert worker_row(client, h, new)["status"] == "busy"
    history = client.get(url + "/history", headers=admin_h).json()
    changes = {r["field"]: (r["old_value"], r["new_value"]) for r in history if r["action"] == "status"}
    assert changes["status"] == ("not_started", "in_progress")
    assert changes["shift_date"] == ('"2026-12-20"', '"2026-12-26"')
    assert changes["shift_kind"] == ("night", "day")

    def exported(day):
        r = client.get("/api/export/tasks", headers=admin_h, params={"start": day, "end": day, "team_id": team})
        assert r.status_code == 200
        return [row for row in load_workbook(BytesIO(r.content)).worksheets[0].values if row[0] == tid]

    assert not exported(ORIGINAL[0])
    line, = exported(TODAY[0])
    assert line[1].date() == DAY.date() and line[2] == "白班"
    with SessionLocal() as db:
        stats = analysis.build_stats(db, DAY.date(), DAY.date(), team, "zh")
        name = db.get(Worker, new).name
        assert next(p for p in stats["people"] if p["name"] == name)["tasks"] == 1
    status(client, h, tid, "done")


def test_carried_sub_assign_person(client, admin_h, inspection, team):
    tid = inspection(sub_items=[{"content": "检查电表"}])
    with SessionLocal() as db:
        pid = db.get(Task, tid).project_id
        mine = db.scalar(select(Worker.id).where(Worker.team_id == team, Worker.is_active.is_(True)))
        other = db.scalar(select(Worker).join(Team).where(Team.code == "T2", Worker.is_active.is_(True)))
        wid, other_team = other.id, other.team_id
    url = f"/api/projects/{pid}/subs/{tid}/assign"
    own = client.post(url, headers=admin_h, json={"worker_id": mine}).json()
    assert own["lead"]["id"] == mine and own["team_id"] == team and slot(own) == ORIGINAL
    person = client.post(url, headers=admin_h, json={"worker_id": wid}).json()  # 别班的人：跟着转到他的班组
    assert person["lead"]["id"] == wid and person["team_id"] == other_team and slot(person) != ORIGINAL


def test_started_sub_keeps_shift_on_reassign(client, admin_h, inspection, clock, team):
    tid = inspection(sub_items=[{"content": "检查电表"}])
    clock(DAY - timedelta(days=1))
    started = status(client, admin_h, tid, "in_progress")
    clock(DAY)
    with SessionLocal() as db:
        pid = db.get(Task, tid).project_id
        wid = db.scalar(select(Worker.id).where(Worker.team_id == team, Worker.is_active.is_(True)))
    r = client.post(f"/api/projects/{pid}/subs/{tid}/assign", headers=admin_h, json={"worker_id": wid}).json()
    assert r["lead"]["id"] == wid and slot(r) == slot(started) == ("2026-12-25", "day")


def test_carried_sub_assign_team(client, admin_h, inspection):
    tid = inspection(sub_items=[{"content": "检查电表"}])
    with SessionLocal() as db:
        pid = db.get(Task, tid).project_id
        other_team = db.scalar(select(Team.id).where(Team.code == "T2"))
    moved = client.post(f"/api/projects/{pid}/subs/{tid}/assign", headers=admin_h, json={"team_id": other_team}).json()
    assert moved["team_id"] == other_team and moved["lead"] is None and slot(moved) != ORIGINAL


@pytest.mark.parametrize("at, shown, actual", [
    (DAY, TODAY, TODAY),
    (DAY.replace(hour=17), TODAY, TODAY),  # 下班整两小时
    (DAY.replace(hour=17, minute=1), ("2026-12-27", "middle"), TODAY),
    (datetime(2026, 12, 24, 12), ("2026-12-25", "day"), ("2026-12-23", "night")),  # 休息日
    (datetime(2026, 12, 22, 23, 30), ("2026-12-23", "night"), ("2026-12-23", "night")),
])
def test_direct_done(client, admin_h, inspection, clock, at, shown, actual):
    tid = inspection()
    clock(at)
    assert slot(client.get("/api/assignable", headers=admin_h, params={"task_id": tid}).json()) == shown
    done = status(client, admin_h, tid, "done")
    assert slot(done) == actual and done["current_shift"] is None
    assert datetime.fromisoformat(done["start_at"]) == to_utc(at)


@pytest.mark.parametrize("target", ["in_progress", "done"])
def test_offline_click_and_retry(client, admin_h, inspection, target):
    tid = inspection()
    clicked = DAY - timedelta(days=1)
    for _ in range(2):
        result = status(client, admin_h, tid, target, expect="not_started", at=clicked.isoformat())
        assert slot(result) == ("2026-12-25", "day")
    if target == "in_progress":
        assert slot(result["current_shift"]) == TODAY
        assert slot(client.get("/api/assignable", headers=admin_h, params={"task_id": tid}).json()) == slot(result)
        assert slot(status(client, admin_h, tid, "done")) == slot(result)


def test_prefilled_times_undo_and_no_backdating(client, admin_h, inspection):
    tid = inspection()
    url = f"/api/tasks/{tid}"
    start = DAY - timedelta(days=1)
    r = client.patch(url, headers=admin_h, json={"start_at": start.isoformat()}).json()
    assert r["status"] == "not_started" and slot(r) == ORIGINAL
    yesterday = ("2026-12-25", "day")
    assert slot(status(client, admin_h, tid, "in_progress")) == yesterday
    assert slot(status(client, admin_h, tid, "not_started")) == yesterday
    assert slot(status(client, admin_h, tid, "done", start_at=NIGHT.isoformat())) == yesterday
    assert slot(status(client, admin_h, inspection(), "done", end_at=start.isoformat())) == yesterday


def test_transferable_and_ineligible(client, admin_h, inspection):
    tid = inspection(transferable=True)
    assert slot(client.get("/api/assignable", headers=admin_h, params={"task_id": tid}).json()) == ORIGINAL
    assert slot(status(client, admin_h, tid, "in_progress")) == ORIGINAL
    with SessionLocal() as db:
        task = db.get(Task, tid)
        task.transferable = False
        task.status = "not_started"
        now = to_utc(DAY)
        sched = schedule_service.load_schedule(db)
        assert not task_service.effective_shifts([task], replace(sched, teams=()), now)
        task.visible_from = now + timedelta(minutes=1)
        assert not task_service.effective_shifts([task], sched, now)
        task.visible_from = None
        task.work_plan = WorkPlan(mode="monthly")
        assert not task_service.effective_shifts([task], sched, now)
        task.work_plan = None
        task.shift_date, task.shift_kind = DAY.date(), "middle"
        assert not task_service.effective_shifts([task], sched, now)


def test_started_stays_leftover_and_batch_reuses_schedule(client, inspection, people, clock, monkeypatch):
    new, _ = people
    h = login(client, "t4_leader1", "t4_leader1")
    tid = inspection(worker_ids=[new])
    start = DAY - timedelta(days=1)
    clock(start)
    started = status(client, h, tid, "in_progress")
    assert slot(started) == ("2026-12-25", "day")
    clock(DAY)
    url = f"/api/tasks/{tid}"
    assert slot(client.get(url, headers=h).json()["current_shift"]) == TODAY
    assert client.put(url + "/segment", headers=h, json={
        "start_at": DAY.isoformat(), "worker_ids": [new],
    }).status_code == 200
    row = worker_row(client, h, new)
    assert row["status"] == "idle" and [t["id"] for t in row["leftover"]] == [tid]
    assert slot(status(client, h, tid, "done")) == slot(started)

    pending = [inspection(sub_items=[{"content": "检查电表"}]) for _ in range(3)]
    for task_id in pending:
        assert client.patch(f"/api/tasks/{task_id}", headers=h, json={"worker_ids": [new]}).status_code == 200
    loads = []
    base = schedule_service._load_base

    def counted(db):
        loads.append(db)
        return base(db)

    monkeypatch.setattr(schedule_service, "_load_base", counted)
    row = worker_row(client, h, new)
    assert [t["id"] for t in row["tasks"]] == pending and not row["leftover"]
    assert len(loads) == 1
    r = client.get("/api/dispatch/recommend", headers=h, params={"task_id": pending[0]})
    assert r.status_code == 200 and len(loads) == 2
    for task_id in pending:
        status(client, h, task_id, "done")
