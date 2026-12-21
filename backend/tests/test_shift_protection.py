from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import select

from app.db import SessionLocal
from app.departments import get_dept
from app.models import Attendance, Department, Team, TeamShiftOverride, User, Worker
from app.routers import attendance, schedule


def rejected(call, expected):
    try:
        call()
    except HTTPException as exc:
        assert exc.detail == expected
    else:
        raise AssertionError("expected rejection")


def test_protected_swaps_and_pinned_department(client):
    d = date(2031, 3, 10)
    with SessionLocal() as db, patch.object(db, "commit", db.flush):
        admin = db.scalar(select(User).filter_by(username="admin"))
        a = db.scalar(select(Team).filter_by(code="T1"))
        b = db.scalar(select(Team).filter_by(code="T2"))
        b.active_to = d
        db.flush()
        swap = schedule.TeamSwapIn(team_a=a.id, team_b=b.id, start=d, end=d + timedelta(days=1))
        rejected(lambda: schedule.swap_team_shifts(swap, db, admin), "swap inactive on 2031-03-11")
        b.active_from, b.active_to = d + timedelta(days=1), None
        db.flush()
        rejected(lambda: schedule.swap_team_shifts(swap, db, admin), "swap inactive on 2031-03-10")
        assert not db.scalar(select(TeamShiftOverride).where(TeamShiftOverride.day.in_([d, swap.end]),
                                                           TeamShiftOverride.team_id.in_([a.id, b.id])))
        staff = [Worker(name=name, team_id=a.id) for name in ("SwapA", "SwapB")]
        db.add_all(staff)
        db.flush()
        x, y = [w.id for w in staff]
        row = Attendance(worker_id=x, day=d, status="sick", source="import", code="SL",
                         note="original", updated_by=admin.id)
        db.add_all([row, Attendance(worker_id=y, day=d, status="present", shift_kind="day",
                                   source="manual", updated_by=admin.id)])
        body = attendance.AttendanceSwap(worker_a=y, worker_b=x, day=d)
        for state in ("sick", "leave", "absent"):
            row.status = state
            db.flush()
            rejected(lambda: attendance.swap(body, db, admin), "swap protected absence")
            assert (row.status, row.code, row.note) == (state, "SL", "original")
        row.status, row.code = "off", None
        db.flush()
        result = attendance.swap(body, db, admin)
        assert result[str(x)]["shift_kind"] == "day" and result[str(y)]["status"] == "off"
        req = SimpleNamespace(headers={"X-Department": "99999999", "X-Pinned-Department": "1"})
        rejected(lambda: get_dept(req, db, admin), "draft department unavailable")
        req.headers["X-Department"] = str(a.department_id)
        assert get_dept(req, db, admin) == a.department_id
        other = Department(code="PIN_TEST", name_zh="测试", name_en="Test", name_sr="Test")
        db.add(other)
        db.flush()
        req.headers["X-Department"] = str(other.id)
        leader = db.scalar(select(User).filter_by(username="t1_leader1"))
        rejected(lambda: get_dept(req, db, leader), "draft department unavailable")
        assert get_dept(req, db, admin) == other.id
        other.is_active = False
        db.flush()
        rejected(lambda: get_dept(req, db, admin), "draft department unavailable")
