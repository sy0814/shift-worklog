from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Attendance, Department, Task, Team, TeamShiftOverride, User, Worker, WorkerSchedule
from app.routers.team_preview import Confirmation, confirm, preview
from app.routers.schedule import TeamShiftIn, TeamSwapIn


def setup_teams(db):
    def department():
        dept = Department(code=uuid4().hex[:12], name_zh="测试", name_sr="Test", name_en="Test")
        db.add(dept)
        db.flush()
        return dept.id

    def team(dept, kind, main=True):
        t = Team(department_id=dept, code=uuid4().hex[:12], kind="cycle", pattern=[kind],
                 cycle_start=date(2030, 1, 1), name_zh="测试", name_sr="Test", name_en="Test", is_main=main)
        db.add(t)
        db.flush()
        return t

    dept = department()
    admin = db.scalar(select(User).filter_by(username="admin"))
    return admin, dept, team(dept, "day"), team(dept, "middle"), team(department(), "night")


def test_preview_swap(client):
    d = date(2030, 4, 1)
    with SessionLocal() as db, patch.object(db, "commit", db.flush):
        user, dept, a, b, other = setup_teams(db)
        people = [Worker(name=n, team_id=t.id) for n, t in
                  [("Absent", a), ("Fixed", a), ("Loan", other), ("Regular", a)]]
        db.add_all(people)
        db.flush()
        absent, fixed, loan, regular = people
        at = datetime(2030, 4, 1, 8, tzinfo=timezone.utc)
        db.add_all([
            Attendance(worker_id=absent.id, day=d, status="leave", updated_by=user.id, source="manual"),
            Attendance(worker_id=loan.id, day=d, status="present", shift_kind="day", team_id=a.id,
                       updated_by=user.id, source="manual"),
            WorkerSchedule(worker_id=fixed.id, team_id=a.id, effective_from=d, pattern=["day"], cycle_start=d),
            Task(client_id=str(uuid4()), team_id=a.id, origin_team_id=a.id, source_lang="en", plan_auto=True,
                 shift_date=d, shift_kind="day", chain_started_at=at, visible_from=at, status="not_started",
                 recorded_at=at, created_by=user.id, updated_by=user.id),
        ])
        db.flush()
        change = TeamSwapIn(team_a=a.id, team_b=b.id, start=d, end=d)
        result = preview(change, db, user, dept)
        row = result["days"][0]
        assert not db.scalar(select(TeamShiftOverride).filter_by(team_id=a.id))
        assert {p["reason"] for p in row["people"]} == {"attendance", "personal"}
        night, day, middle = row["slots"]
        assert night["before"]["alerts"] == ["none"]
        assert day["before"]["count"] == 3 and day["after"]["count"] == 2
        assert day["after"]["guests"] == ["Loan"] and "reduced" in day["after"]["alerts"]
        assert day["booking"] == dict(count=1, old=a.id, new=b.id)
        assert "empty" in middle["before"]["alerts"] and not middle["after"]["alerts"]
        request = Confirmation(change=change, revision=result["revision"])
        regular.is_active = False
        db.flush()
        try:
            confirm(request, db, user, dept)
            assert False, "stale preview accepted"
        except HTTPException as exc:
            assert exc.status_code == 409
        regular.is_active = True
        db.flush()
        assert confirm(request, db, user, dept)["saved"]
        try:
            confirm(request, db, user, dept)
            assert False, "repeated swap accepted"
        except HTTPException as exc:
            assert exc.status_code == 409
        assert db.scalar(select(TeamShiftOverride.shift_kind).filter_by(team_id=a.id, day=d)) == "middle"


def test_preview_hours_and_alerts(client):
    d = date(2030, 4, 1)
    with SessionLocal() as db:
        user, dept, a, b, other = setup_teams(db)
        for text, start, end in [("15:00-24:00", "15:00", "00:00"),
                                 ("19:00-01:00", "19:00", "01:00"),
                                 ("22:00-06:00", "22:00", "06:00")]:
            body = TeamShiftIn(team_id=a.id, start=d, end=d, hours=text)
            row = preview(body, db, user, dept)["days"][0]
            target = row["after"][0]
            assert target["hours"] == [["2030-03-31T" + start, "2030-04-01T" + end]]
            assert target["kind"] == "night"
            assert target["handover"]["kind"] == "day"
        body = TeamShiftIn(team_id=b.id, start=d, end=d, shift_kind="day")
        row = preview(body, db, user, dept)["days"][0]
        assert "multiple" in row["slots"][1]["after"]["alerts"]
        a.is_main = False
        db.flush()
        assert "nomain" in preview(body, db, user, dept)["days"][0]["slots"][1]["before"]["alerts"]
        b.active_to = d - timedelta(days=1)
        db.flush()
        try:
            preview(body, db, user, dept)
            assert False, "expired team accepted"
        except HTTPException as exc:
            assert str(d) in exc.detail
