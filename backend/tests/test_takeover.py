"""示例排班：11 月 21 日夜班 T4，07:00 交给白班 T1。"""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import selectinload

from app import project_service, schedule_service, task_service
from app.db import SessionLocal
from app.models import Task, TaskHandover, User, WorkPlan
from app.routers import handover, spares, task_logs, tasks
from app.task_service import to_utc

from .conftest import login

END = datetime(2026, 11, 21, 7)


@pytest.fixture
def clock(monkeypatch):
    def set_time(minutes):
        local = END + timedelta(minutes=minutes)
        for module in (schedule_service, project_service, handover, tasks):
            monkeypatch.setattr(module, "local_now", lambda: local)
        for module in (task_service, project_service, handover, tasks, task_logs, spares):
            monkeypatch.setattr(module, "utcnow", lambda: to_utc(local))
        return local

    set_time(-120)
    return set_time


@pytest.fixture
def teams(client, admin_h):
    return {t["code"]: t["id"] for t in client.get("/api/teams", headers=admin_h).json()}


@pytest.fixture
def source(client, admin_h, teams, clock):
    r = client.post("/api/projects", headers=admin_h, json={
        "name": "Takeover", "lang": "en", "team_id": teams["T4"], "transferable": True,
        "subs": [{"content": "Night job", "team_id": teams["T4"]}],
    })
    assert r.status_code == 201, r.text
    task, = r.json()["subs"]
    assert task["shift_kind"] == "night"
    return task["id"]


def board(client, headers, team):
    r = client.get("/api/board", headers=headers, params={"team_id": team})
    assert r.status_code == 200, r.text
    return r.json()


def ids(rows):
    return {t["id"] for t in rows}


def test_boundaries(client, source, clock, teams, leader_h, admin_h):
    url = f"/api/tasks/{source}"
    for minutes, phase in [(-16, None), (-15, "preview"), (0, "ready"), (29, "ready"), (30, "ready"), (32, None)]:
        now = clock(minutes)
        data = board(client, leader_h, teams["T1"])
        assert source not in ids(data["received"] + data["todo"])
        assert (source in ids(data["incoming"])) == bool(phase)
        task = client.get(url, headers=leader_h).json()
        rows = client.get("/api/tasks", headers=admin_h, params={"q": "Night job", "limit": 200}).json()["items"]
        assert next(t for t in rows if t["id"] == source)["takeover"] == task["takeover"]
        assert task["perms"]["takeover"] == (phase == "ready")
        if phase:
            row = next(t for t in data["incoming"] if t["id"] == source)
            info = task["takeover"]
            assert row["takeover"] == info and info["phase"] == phase
            assert (info["to_team_id"], info["shift_date"], info["shift_kind"]) == (teams["T1"], "2026-11-21", "day")
            assert datetime.fromisoformat(info["auto_at"]) == to_utc(END) + timedelta(minutes=30)
            assert source not in ids(board(client, admin_h, teams["T4"])["incoming"])
        else:
            assert task["takeover"] is None
        if phase != "ready":
            r = client.post(url + "/takeover", headers=leader_h, json={})
            assert r.status_code == 409 and r.json()["detail"] == "task is not ready for takeover"
    with SessionLocal() as db:
        assert not project_service.auto_handover(db, clock(29))
        now = clock(30)  # 定时任务照旧满 30 分钟就转走
        created = project_service.auto_handover(db, now)
        assert any(t.source_task_id == source and t.team_id == teams["T1"] for t in created)
        db.commit()
    r = client.post(url + "/takeover", headers=leader_h, json={})
    assert r.status_code == 409 and r.json()["detail"] == "task is handed_over"


@pytest.mark.parametrize("paused", [False, True])
def test_takeover(client, source, clock, teams, leader_h, admin_h, paused):
    old = login(client, "t4_leader1", "t4_leader1")
    url = f"/api/tasks/{source}"
    assert client.post(url + "/status", headers=old, json={"status": "in_progress"}).status_code == 200
    if paused:
        clock(-60)
        assert client.post(url + "/pause", headers=old, json={}).status_code == 200
    now = clock(10)
    if paused:
        r = client.post(url + "/pause", headers=old, json={"action": "resume"})
        assert r.status_code == 409 and r.json()["detail"] == "shift is over; take over the task instead"
    for minute in (30, 10):  # 满 30 分钟、定时任务还没跑到时也一样
        now = clock(minute)
        r = client.post(url + "/continue", headers=old, json={})  # 不能用「接着干」绕过
        assert r.status_code == 409 and r.json()["detail"] == "shift is over; take over the task instead"
        if paused:  # 也不能在编辑里清掉结束时间来取消暂停
            r = client.patch(url, headers=old, json={"end_at": None})
            assert r.status_code == 409 and r.json()["detail"] == "shift is over; take over the task instead"
    assert client.post(url + "/takeover", headers=old, json={}).status_code == 403
    start = END + timedelta(minutes=60 if paused else -60)
    r = client.post(url + "/takeover", headers=leader_h, json={"start_at": start.isoformat(), "lang": "sr"})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["status"] == "in_progress" and new["source_task_id"] == source and new["handover_count"] == 1
    assert (new["team_id"], new["shift_date"], new["shift_kind"]) == (teams["T1"], "2026-11-21", "day")
    assert new["workers"] == [] and new["lead"] is None and new["takeover"] is None
    assert datetime.fromisoformat(new["start_at"]) == to_utc(now if paused else END)
    data = board(client, leader_h, teams["T1"])
    assert source not in ids(data["incoming"]) and new["id"] in ids(data["received"])
    assert client.post(url + "/takeover", headers=leader_h, json={}).status_code == 409
    first, second = client.get(url + "/segments", headers=admin_h).json()["segments"]
    assert first["hours"] == (1 if paused else 2) and second["kind"] == "handover"
    assert datetime.fromisoformat(first["end_at"]) == to_utc(END) - timedelta(hours=int(paused))
    uid = client.get("/api/auth/me", headers=leader_h).json()["id"]
    for tid, actions in [(source, {"handover"}), (new["id"], {"receive", "status"})]:
        history = client.get(f"/api/tasks/{tid}/history", headers=admin_h).json()
        assert actions <= {h["action"] for h in history if h["user_id"] == uid}
    with SessionLocal() as db:
        assert not any(t.source_task_id in (source, new["id"]) for t in project_service.auto_handover(db, clock(30)))
        edge, = db.scalars(select(TaskHandover).where(TaskHandover.from_task_id == source))
        assert edge.to_task_id == new["id"] and edge.by_user_id == uid


def test_offline_start_and_finish(client, source, clock, teams, leader_h):
    old = login(client, "t4_leader1", "t4_leader1")
    url = f"/api/tasks/{source}"
    clock(1)
    for body in ({}, {"at": END.isoformat()}, {"start_at": (END - timedelta(minutes=5)).isoformat()},
                 {"at": (END - timedelta(minutes=1)).isoformat(), "start_at": END.isoformat()}):
        r = client.post(url + "/status", headers=old, json={"status": "in_progress", **body})
        assert r.status_code == 409 and r.json()["detail"] == "shift is over; take over the task instead"
    at = END - timedelta(minutes=1)
    r = client.post(url + "/status", headers=old, json={"status": "in_progress", "at": at.isoformat()})
    assert r.status_code == 200 and datetime.fromisoformat(r.json()["start_at"]) == to_utc(at)
    assert source in ids(board(client, leader_h, teams["T1"])["incoming"])
    assert client.post(url + "/status", headers=old, json={"status": "not_started"}).status_code == 200
    assert client.post(url + "/status", headers=old, json={"status": "done"}).status_code == 200
    assert source not in ids(board(client, leader_h, teams["T1"])["incoming"])
    r = client.post(url + "/takeover", headers=leader_h, json={})
    assert r.status_code == 409 and r.json()["detail"] == "task is done"


def test_member_read_only(client, source, clock, teams, admin_h, leader_h):
    worker = client.post("/api/workers", headers=admin_h, json={"name": "Incoming member", "team_id": teams["T1"]}).json()
    acc = client.put(f"/api/workers/{worker['id']}/account", headers=admin_h, json={"password": "1234"}).json()
    token = client.post("/api/auth/pin", json={"user_id": acc["user_id"], "pin": "1234"}).json()
    member = {"Authorization": "Bearer " + token["access_token"]}
    assert client.post("/api/auth/change-password", headers=member,
                       json={"old_password": "1234", "new_password": "8765"}).status_code == 204
    url = f"/api/tasks/{source}"
    assert client.get(url, headers=member).status_code == 403
    for minute in (-15, 1):
        clock(minute)
        incoming = board(client, member, teams["T1"])["incoming"]
        row = next(t for t in incoming if t["id"] == source)
        assert not any(row["perms"].values())
        for suffix in ("", "/segments", "/history", "/logs"):
            assert client.get(url + suffix, headers=member).status_code == 200
        assert client.get("/api/spares/usages", headers=member, params={"task_id": source}).status_code == 200
        assert client.post(url + "/status", headers=member, json={"status": "done"}).status_code == 403
        assert client.post(url + "/continue", headers=member, json={}).status_code == 403
    r = client.post(url + "/takeover", headers=member, json={})
    assert r.status_code == 403 and r.json()["detail"] == "not your team's task"
    new = client.post(url + "/takeover", headers=leader_h, json={}).json()
    assert datetime.fromisoformat(new["start_at"]) == to_utc(END + timedelta(minutes=1))
    assert client.get(url, headers=member).status_code == 403


@pytest.mark.parametrize("case", ["ordinary", "project", "task", "future", "monthly"])
def test_excluded(client, source, clock, teams, admin_h, case):
    now = to_utc(clock(5))
    with SessionLocal() as db:
        t = db.get(Task, source)
        if case == "ordinary":
            t.project_id = None
        elif case == "project":
            t.project.transferable = False
        elif case == "task":
            t.transferable = False
        elif case == "future":
            t.visible_from = now + timedelta(hours=1)
        else:
            dept = schedule_service.load_schedule(db).team(t.team_id).dept
            t.work_plan = WorkPlan(mode="monthly", department_id=dept)
        db.commit()
    url = f"/api/tasks/{source}"
    task = client.get(url, headers=admin_h).json()
    assert task["takeover"] is None and not task["perms"]["takeover"]
    assert source not in ids(board(client, admin_h, teams["T1"])["incoming"])
    assert client.post(url + "/takeover", headers=admin_h, json={}).status_code == 409
    if case in ("ordinary", "project", "task"):
        assert client.post(url + "/status", headers=admin_h, json={"status": "in_progress"}).status_code == 200


def test_same_department_and_off_duty(source, teams, clock):
    with SessionLocal() as db:
        t = db.get(Task, source)
        sched = schedule_service.load_schedule(db)
        old, new = sched.team(teams["T4"]), sched.team(teams["T1"])
        other = replace(new, id=-1, dept=-1)
        for minute in (-15, 10, 30):
            now = to_utc(clock(minute))

            def target(*group):
                return project_service.handover_target(t, replace(sched, teams=group), now, auto=minute == 30)

            assert target(other, old, new).team_id == new.id
            assert target(other, old) is None
            assert target(new, replace(old, cycle=new.cycle)) is None
            assert target(replace(old, cycle=new.cycle)) is None


@pytest.mark.parametrize("end, hours", [(datetime(2026, 3, 29, 7), 7), (datetime(2026, 10, 25, 7), 9)])
def test_dst_night(source, teams, end, hours):
    with SessionLocal() as db:
        task = db.get(Task, source)
        sched = replace(schedule_service.load_schedule(db), overrides={
            (teams["T4"], end.date()): "night", (teams["T1"], end.date()): "day",
        })
        task.shift_date = end.date()
        task.status = "in_progress"
        task.start_at = to_utc(sched.shift_start(end.date(), "night"))
        now = to_utc(end) + timedelta(minutes=10)
        target = project_service.handover_target(task, sched, now)
        assert target.phase == "ready" and target.info().auto_at == to_utc(end) + timedelta(minutes=30)
        task.end_at = task_service.segment_end(sched, task, now)
        assert task_service.segment_hours(task) == hours


def test_batch_uses_prefetched_projects(client, admin_h, source, clock, teams, monkeypatch):
    # 不同项目的子任务也只加载一次排班，逐条序列化不再查库。
    r = client.post("/api/projects", headers=admin_h, json={
        "name": "Batch", "lang": "en", "team_id": teams["T4"],
        "subs": [{"content": "Batch job", "team_id": teams["T4"]}],
    })
    other = r.json()["subs"][0]["id"]
    clock(5)
    with SessionLocal() as db:
        rows = list(db.scalars(select(Task).where(Task.id.in_([source, other]))
                               .options(selectinload(Task.workers), selectinload(Task.attachments))))
        user = db.get(User, rows[0].created_by)
        loads = []
        load = schedule_service.load_schedule

        def counted(session):
            loads.append(session)
            return load(session)

        monkeypatch.setattr(schedule_service, "load_schedule", counted)
        ctx = task_service.make_ctx(db, rows, user)
        assert loads == [db]
        queries = []
        event.listen(db.connection(), "before_cursor_execute", lambda *args: queries.append(args[2]))
        assert all(task_service.task_out(t, user, ctx).perms["takeover"] for t in rows)
        assert not queries
        for t in rows:
            t.transferable = False
        clock(121)  # 补录期过了才显示下一班
        ctx = task_service.make_ctx(db, rows, user)  # 不可移交的要排班算现在的班次，也只加载一次
        assert loads == [db, db] and not ctx.takeovers and set(ctx.current_shifts) == {source, other}
        for t in rows:
            t.status = "done"
        assert task_service.make_ctx(db, rows, user).sched is None
        assert loads == [db, db]


def test_no_continue_before_shift_change(client, source, clock, teams, monkeypatch):
    """接班班长提前到岗：换班前不能用「接着干」把上一班暂停的活接走，原班照常可以。"""
    old, new = login(client, "t4_leader1", "t4_leader1"), login(client, "t1_leader1", "t1_leader1")
    url = f"/api/tasks/{source}"
    assert client.post(url + "/status", headers=old, json={"status": "in_progress"}).status_code == 200
    clock(-20)
    assert client.post(url + "/pause", headers=old, json={}).status_code == 200
    monkeypatch.setattr(task_service, "can_continue", lambda *a: True)  # 当作已经到岗、能看本车间任务
    monkeypatch.setattr(task_service, "visible", lambda *a: True)
    clock(-10)
    assert client.get(url, headers=new).json()["can_continue"] is False
    r = client.post(url + "/continue", headers=new, json={})
    assert r.status_code == 409 and r.json()["detail"] == "task is not ready for takeover"
    assert client.get(url, headers=old).json()["can_continue"] is True


def test_auto_handover_not_running(client, source, clock):
    """定时任务坏了、一直没移交：不能两边都卡住，原班照常能开始。"""
    clock(33)
    r = client.post(f"/api/tasks/{source}/status", headers=login(client, "t4_leader1", "t4_leader1"), json={"status": "in_progress"})
    assert r.status_code == 200


@pytest.mark.parametrize("fixed", ["project", "task"])
def test_not_transferable_shows_current_shift(client, source, clock, teams, admin_h, fixed):
    """不可移交的留在原班组：以后上别的班时显示现在的班，不再一直显示派发时的夜班；库里的归属班次不变。"""
    url = f"/api/tasks/{source}"
    with SessionLocal() as db:
        t = db.get(Task, source)
        sched = schedule_service.load_schedule(db)
        team = sched.team(teams["T4"])
        original = (t.shift_date, t.shift_kind)
        d, k = sched.next_shift_of_team(team, *original)
        while k == "night":  # 找到它后面第一个不是夜班的班
            d, k = sched.next_shift_of_team(team, d, k)
        start = sched.shift_start(d, k)
    in_shift = (start - END).total_seconds() / 60 + 60
    clock(in_shift)
    assert client.get(url, headers=admin_h).json()["current_shift"] is None  # 可移交的照旧
    with SessionLocal() as db:
        t = db.get(Task, source)
        (t.project if fixed == "project" else t).transferable = False
        db.commit()
    clock(-60)  # 原来的夜班还没下班
    assert client.get(url, headers=admin_h).json()["current_shift"] is None
    clock(5)  # 补录期内仍是原班
    assert client.get(url, headers=admin_h).json()["current_shift"] is None
    clock(121)  # 超过两小时才显示下一班
    data = board(client, admin_h, teams["T4"])
    row = next(t for t in data["todo"] if t["id"] == source)
    assert row["current_shift"] == {"shift_date": data["shift_date"], "shift_kind": data["shift_kind"]}
    clock(in_shift)
    row = next(t for t in board(client, admin_h, teams["T4"])["todo"] if t["id"] == source)
    assert row["current_shift"] == {"shift_date": str(d), "shift_kind": k}
    assert (row["shift_date"], row["shift_kind"]) == (str(original[0]), original[1])
    assert client.post(url + "/status", headers=admin_h, json={"status": "done"}).status_code == 200
    assert client.get(url, headers=admin_h).json()["current_shift"] is None  # 做完了按归属班次显示
