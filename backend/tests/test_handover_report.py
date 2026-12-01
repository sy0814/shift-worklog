from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Role, Task, User, Worker
from app.routers import handover, handover_report, task_logs, tasks
from app.schedule_service import load_schedule
from app.task_service import to_utc

DAY = datetime(2026, 12, 1).date()
HOUR = timedelta(hours=1)
URL = "/api/handover-report"


def api_json(client, method, path, headers, status=200, **kw):
    response = client.request(method, path, headers=headers, **kw)
    assert response.status_code == status, response.text
    return response.json() if response.content else None


def test_shift_report(client, admin_h, monkeypatch):
    with SessionLocal() as db:
        sched = load_schedule(db)
        main = sched.main_team_on(DAY, "day")
        main_id = main.id
        group = {t.id for t in sched.group_of(main, DAY, "day")}
        merged = (group - {main_id}).pop()
        other = next(t.id for t in sched.teams if t.id not in group)
        start, end = sched.shift_window(DAY, "day")
        admin = db.scalar(select(User).where(User.username == "admin")).id

    clock = start - 2 * HOUR
    for module in (tasks, task_logs, handover):
        monkeypatch.setattr(module, "utcnow", lambda: to_utc(clock))
    monkeypatch.setattr(handover_report, "local_now", lambda: clock)

    def make(team_id, content, **fields):
        return api_json(client, "POST", "/api/tasks", admin_h, 201, json={
            "client_id": str(uuid4()), "content": content, "lang": "en", "team_id": team_id, **fields,
        })["id"]

    source = make(other, "Received and completed")
    clock = start + timedelta(minutes=5)
    with SessionLocal() as db:
        received = handover.perform_handover(db, [db.get(Task, source)], main_id, "Check the belt", "en",
                                             admin, now_local=clock)[0].id
        db.commit()

    lead, member, away, manager = [row["id"] for row in api_json(
        client, "POST", "/api/workers/bulk", admin_h, 201,
        json={"names": ["Report Lead", "Report Member", "Report Leave", "Report Manager"], "team_id": merged},
    )]
    helper = api_json(client, "POST", "/api/workers", admin_h, 201,
                      json={"name": "Report Support", "team_id": other})["id"]
    with SessionLocal() as db:
        db.get(Worker, manager).role_id = db.scalar(select(Role.id).where(Role.code == "dept_admin"))
        db.commit()
    api_json(client, "PUT", "/api/attendance", admin_h, json={
        "worker_id": away, "day": str(DAY), "status": "leave", "note": "Approved",
    })
    api_json(client, "PUT", "/api/attendance", admin_h, json={
        "worker_id": helper, "day": str(DAY), "status": "present", "shift_kind": "day", "team_id": merged,
    })

    clock = start + HOUR
    api_json(client, "PATCH", f"/api/tasks/{received}", admin_h, json={"lead_worker_id": lead, "worker_ids": [member]})
    api_json(client, "POST", f"/api/tasks/{received}/status", admin_h, json={"status": "in_progress"})
    logged = api_json(client, "POST", f"/api/tasks/{received}/logs", admin_h, 201,
                      json={"content": "Belt inspected", "lang": "en"})
    deleted = api_json(client, "POST", f"/api/tasks/{received}/logs", admin_h, 201,
                       json={"content": "Duplicate", "lang": "en"})
    api_json(client, "DELETE", f"/api/task-logs/{deleted['id']}", admin_h, 204)
    sending = make(merged, "Automatic transfer", status="in_progress")
    still_open = make(main_id, "Still waiting")
    discard = make(merged, "Cancelled")

    clock = start + 4 * HOUR
    api_json(client, "POST", f"/api/tasks/{received}/status", admin_h, json={"status": "done"})
    api_json(client, "PUT", f"/api/tasks/{received}/segment", admin_h, json={
        "start_at": to_utc(start + HOUR).isoformat(), "end_at": to_utc(clock).isoformat(),
        "lead_worker_id": lead, "worker_ids": [member],
        "periods": {str(member): [{"start_at": to_utc(start + 2 * HOUR).isoformat(), "end_at": None}]},
    })
    api_json(client, "POST", f"/api/tasks/{discard}/discard", admin_h,
             json={"reason": "Work cancelled", "lang": "en"})
    api_json(client, "POST", "/api/overtime", admin_h, 201, json={
        "worker_ids": [lead], "day": str(DAY), "shift_kind": "day", "until": "16:00", "note": "Cleanup",
    })

    clock = end + timedelta(minutes=30)
    with SessionLocal() as db:
        handover.perform_handover(db, [db.get(Task, sending)], other, "Finish testing", "en", admin,
                                  auto=True, now_local=clock)
        db.commit()

    report = api_json(client, "GET", URL, admin_h, params={"team_id": merged})
    assert (report["shift_date"], report["shift_kind"]) == (str(DAY), "day")
    assert report["team_ids"][0] == main_id and set(report["team_ids"]) == group
    assert datetime.fromisoformat(report["window_end"]) == to_utc(end)
    assert [row["id"] for row in report["done"]] == [received]
    done = report["done"][0]
    assert done["received"] is True and done["handover_in"]["team_id"] == other
    assert done["handover_in"]["note"] == "Check the belt"
    assert [row["id"] for row in report["handed_over"]] == [sending]
    outgoing = report["handed_over"][0]
    assert outgoing["auto"] is True and outgoing["handover_out"]["team_id"] == other
    assert outgoing["handover_out"]["note"] == "Finish testing"
    assert datetime.fromisoformat(outgoing["handover_out"]["at"]) == to_utc(clock)
    assert datetime.fromisoformat(outgoing["end_at"]) == to_utc(end)
    assert [row["id"] for row in report["still_open"]] == [still_open]
    assert [row["id"] for row in report["discarded"]] == [discard]
    assert report["discarded"][0]["discard_reason"]["en"] == "Work cancelled"
    assert [row["id"] for row in report["logs"]] == [logged["id"]]
    assert report["logs"][0]["author"] == logged["author"]
    assert report["logs"][0]["task_content"]["en"] == "Received and completed"
    people = {row["worker_id"]: row for row in report["people"]}
    assert people[lead]["hours"] == 3 and people[lead]["lead_count"] == 1
    assert people[member]["hours"] == 2 and people[member]["task_count"] == 1
    assert people[helper]["support"] and manager not in people
    assert report["absent"] == [{"worker_id": away, "team_id": merged, "name": "Report Leave",
                                "status": "leave", "note": "Approved"}]
    assert report["overtime"][0]["worker_id"] == lead and report["overtime"][0]["hours"] == 1
    assert report["summary"]["received"] == 1 and report["summary"]["hours"] == 5
    assert report["next_shift"]["shift_kind"] == "middle"


def test_report_defaults_and_limits(client, admin_h, monkeypatch):
    with SessionLocal() as db:
        sched = load_schedule(db)
        main = sched.main_team_on(DAY, "day")
        start, _ = sched.shift_window(DAY, "day")
        now = start + HOUR
        expected = sched.prev_shift(DAY, "day")
        while not sched.is_on(main, *expected):
            expected = sched.prev_shift(*expected)
    monkeypatch.setattr(handover_report, "local_now", lambda: now)
    report = api_json(client, "GET", URL, admin_h)
    assert report["team_id"] == main.id
    assert (report["shift_date"], report["shift_kind"]) == (str(expected[0]), expected[1])
    params = {"team_id": main.id, "shift_date": str(DAY), "shift_kind": "day"}
    current = api_json(client, "GET", URL, admin_h, params=params)
    assert current["next_shift"] is None
    assert api_json(client, "GET", URL, admin_h, 400, params=params | {"shift_kind": "middle"}) == {
        "detail": "shift has not started",
    }
    api_json(client, "GET", URL, admin_h, 400, params=params | {"shift_date": "2024-11-30"})
    api_json(client, "GET", URL, admin_h, 422, params=params | {"shift_kind": "off"})

    # 成员默认只看本班组与其合并组；挑一个当前权限范围之外的班组。
    worker = api_json(client, "POST", "/api/workers", admin_h, 201,
                      json={"name": "Report permissions member", "team_id": main.id})
    account = api_json(client, "PUT", f"/api/workers/{worker['id']}/account", admin_h, json={"password": "1111"})
    token = api_json(client, "POST", "/api/auth/pin", {}, json={"user_id": account["user_id"], "pin": "1111"})
    team_user = {"Authorization": f"Bearer {token['access_token']}"}
    api_json(client, "POST", "/api/auth/change-password", team_user, 204,
             json={"old_password": "1111", "new_password": "2222"})
    identity = api_json(client, "GET", "/api/auth/me", team_user)
    own = api_json(client, "GET", URL, team_user)
    assert own["team_id"] == main.id
    other = next(t.id for t in sched.teams if t.id not in identity["group_team_ids"])
    assert api_json(client, "GET", URL, team_user, 403, params=params | {"team_id": other}) == {
        "detail": "not your team",
    }


def test_default_for_manual_team_uses_member_schedule(client, admin_h, monkeypatch):
    team = api_json(client, "POST", "/api/teams", admin_h, 201, json={
        "name_zh": "报告临时组", "kind": "manual", "is_main": False,
    })
    worker = api_json(client, "POST", "/api/workers", admin_h, 201,
                      json={"name": "Report manual shift", "team_id": team["id"]})
    worked_day = DAY - timedelta(days=21)
    api_json(client, "PUT", "/api/attendance", admin_h, json={
        "worker_id": worker["id"], "day": str(worked_day), "status": "present", "shift_kind": "night",
    })
    monkeypatch.setattr(handover_report, "local_now", lambda: datetime.combine(DAY, datetime.min.time()))
    report = api_json(client, "GET", URL, admin_h, params={"team_id": team["id"]})
    assert (report["shift_date"], report["shift_kind"]) == (str(worked_day), "night")
    assert report["team_ids"][-1] == team["id"]
    assert any(row["worker_id"] == worker["id"] for row in report["people"])
