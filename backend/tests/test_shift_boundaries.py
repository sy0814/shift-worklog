from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.inspection_schedule import Rule, next_occurrence, upcoming
from app.routers.overtime import _until
from app.routers.schedule import _check_active
from app.shifts import DAY, OFF, Cycle, Schedule, TeamInfo, rotating


@pytest.mark.parametrize("days", [30, 31, 40, 62])
def test_long_cycle(days):
    now = datetime(2026, 12, 1, 19)
    team = TeamInfo(1, Cycle((DAY,) + (OFF,) * (days - 1), now.date()), True)
    sched = Schedule((team,))
    expected = (now.date() + timedelta(days=days), DAY)
    assert sched.receiving_slot(team, now) == sched.recording_slot(team, now) == expected


def test_inactive_day_blocks_range():
    day = date(2026, 12, 1)
    team = TeamInfo(1, active_to=day)
    _check_active(team, [day])
    with pytest.raises(HTTPException) as err:
        _check_active(team, [day, day + timedelta(days=1)])
    assert err.value.status_code == 400


@pytest.mark.parametrize("hours,until", [("07:00-13:00", 14), ("07:00-12:00,14:00-17:00", 18)])
def test_overtime_after_custom_hours(hours, until):
    a = SimpleNamespace(hours=hours, shift_kind=DAY)
    day = date(2026, 12, 1)
    assert _until(Schedule(()), day, DAY, time(until), a) == (datetime.combine(day, time(until)), 1.0)


@pytest.mark.parametrize("n", [2, 200, 201, 365])
def test_sparse_inspection_preview(n):
    start = datetime(2026, 11, 1, 7)
    rule = Rule(kind="shift", shift_kinds=[DAY], start_date=start.date(), assign="fixed", team_id=3, every_n=n)
    sched = Schedule((rotating(3, 0),))
    expected = [start + timedelta(days=8 * (i // 2) + i % 2) for i in (n, 2*n, 3*n)]
    assert next_occurrence(rule, start, sched) == expected[0]
    assert upcoming(rule, start, sched, 3) == expected
