"""The previous-completed section follows time slots, factory time and read permissions."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.models import Project, Task, User
from app.schedule_service import load_schedule
from .conftest import login
from .test_work_planning import clock, current_team, make_task, workshop


def previous_slot(workshop, now):
    with SessionLocal() as db:
        sched = load_schedule(db)
        local = now.astimezone(get_settings().tz).replace(tzinfo=None)
        day, kind = sched.shift_at(local)
        previous_day, previous_kind = sched.prev_shift(day, kind)
        start, end = sched.shift_window(previous_day, previous_kind)
        team = next(t for t in sched.teams_on(previous_day, previous_kind, workshop["id"]) if t.is_main)
    return previous_day, previous_kind, team.id, (
        start.replace(tzinfo=get_settings().tz).astimezone(timezone.utc),
        end.replace(tzinfo=get_settings().tz).astimezone(timezone.utc),
    )


def completed(client, workshop, team_id, when, slot):
    item = make_task(client, workshop, team_id=team_id)
    with SessionLocal() as db:
        row = db.get(Task, item["id"])
        row.status, row.confirmed_at, row.end_at = "done", when, when
        row.shift_date, row.shift_kind = slot
        db.commit()
    return item["id"]


@pytest.mark.parametrize("instant", [
    "2027-01-13T09:00:00+00:00",  # day -> the preceding night, on its end date
    "2027-01-13T15:00:00+00:00",  # middle -> day
    "2027-01-13T22:30:00+00:00",  # next day's night -> today's middle
    "2027-03-28T07:00:00+00:00",  # spring DST night lasts seven real hours
    "2027-10-31T08:00:00+00:00",  # autumn DST night lasts nine real hours
])
def test_previous_done_uses_preceding_slot_and_half_open_utc_window(client, workshop, clock, instant):
    clock[0] = datetime.fromisoformat(instant)
    current = current_team(workshop, clock[0])
    pd, pk, previous, (start, end) = previous_slot(workshop, clock[0])
    first = completed(client, workshop, previous, start, (pd, pk))
    last = completed(client, workshop, previous, end - timedelta(microseconds=1), (pd, pk))
    outside = completed(client, workshop, previous, end, (pd, pk))
    with SessionLocal() as db:
        active_previous = {t.id for t in load_schedule(db).teams_on(pd, pk, workshop["id"])}
    wrong = next(team for team in workshop["teams"] if team not in active_previous)
    wrong_team = completed(client, workshop, wrong, start + timedelta(minutes=1), (pd, pk))
    result = client.get("/api/board", headers=workshop["h"], params={"team_id": current})
    assert result.status_code == 200, result.text
    board = result.json()
    assert (board["previous_shift_date"], board["previous_shift_kind"]) == (str(pd), pk)
    ids = {row["id"] for row in board["previous_done"]}
    assert {first, last} <= ids
    assert outside not in ids and wrong_team not in ids


def test_previous_completed_project_is_one_folder_without_duplicate_subtasks(client, workshop, clock):
    current = current_team(workshop, clock[0])
    pd, pk, previous, (start, _) = previous_slot(workshop, clock[0])
    result = client.post("/api/projects", headers=workshop["h"], json={
        "name": "Finished previous shift project", "lang": "en", "team_id": previous,
        "subs": [{"content": "First job", "team_id": previous}, {"content": "Second job", "team_id": previous}],
    })
    assert result.status_code == 201, result.text
    project = result.json()
    with SessionLocal() as db:
        for sub in project["subs"]:
            row = db.get(Task, sub["id"])
            row.status, row.confirmed_at, row.end_at = "done", start + timedelta(minutes=10), start + timedelta(minutes=10)
            row.shift_date, row.shift_kind = pd, pk
        db.get(Project, project["id"]).closed_at = start + timedelta(minutes=10)
        db.commit()
    board = client.get("/api/board", headers=workshop["h"], params={"team_id": current}).json()
    card = next(p for p in board["previous_projects"] if p["id"] == project["id"])
    assert card["closed"] and not card["can_add"] and (card["total"], card["done"]) == (2, 2)
    assert not ({sub["id"] for sub in project["subs"]} & {t["id"] for t in board["previous_done"]})


def test_previous_slot_is_relative_to_selected_next_shift_not_wall_clock(client, workshop, clock):
    with SessionLocal() as db:
        sched = load_schedule(db)
        local = clock[0].astimezone(get_settings().tz).replace(tzinfo=None)
        day, kind = sched.shift_at(local)
        next_day, next_kind = sched.next_shift(day, kind)
        selected = sched.main_team_on(next_day, next_kind, workshop["id"]).id
        current = sched.main_team_on(day, kind, workshop["id"]).id
        start = sched.shift_window(day, kind)[0].replace(tzinfo=get_settings().tz).astimezone(timezone.utc)
    item = completed(client, workshop, current, start + timedelta(minutes=5), (day, kind))
    result = client.get("/api/board", headers=workshop["h"], params={"team_id": selected})
    assert result.status_code == 200, result.text
    board = result.json()
    assert not board["on_duty"]
    assert (board["shift_date"], board["shift_kind"]) == (str(next_day), next_kind)
    assert (board["previous_shift_date"], board["previous_shift_kind"]) == (str(day), kind)
    assert item in {row["id"] for row in board["previous_done"]}


def test_previous_done_does_not_widen_team_read_permission(client, workshop, clock):
    current = current_team(workshop, clock[0])
    pd, pk, previous, (start, _) = previous_slot(workshop, clock[0])
    hidden = completed(client, workshop, previous, start + timedelta(minutes=1), (pd, pk))
    role = client.post("/api/roles", headers=workshop["h"], json={
        "name_zh": "History read " + uuid4().hex[:8], "login_mode": "password", "permissions": {"task.view": "team"},
    }).json()
    worker = client.post("/api/workers", headers=workshop["h"], json={"name": "Current team reader", "team_id": current}).json()
    client.patch(f"/api/workers/{worker['id']}", headers=workshop["h"], json={"role_id": role["id"]})
    username = "history_" + uuid4().hex[:10]
    account = client.put(f"/api/workers/{worker['id']}/account", headers=workshop["h"], json={"username": username, "password": "History2027"})
    assert account.status_code == 200, account.text
    with SessionLocal() as db:
        db.get(User, account.json()["user_id"]).must_change_password = False
        db.commit()
    own = login(client, username, "History2027")
    result = client.get("/api/board", headers=own, params={"team_id": current})
    assert result.status_code == 200, result.text
    assert hidden not in {task["id"] for task in result.json()["previous_done"]}
    assert result.json()["previous_projects"] == []
