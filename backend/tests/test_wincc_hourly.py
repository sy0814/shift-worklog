"""每小时报表：时间段和文字格式。数据都是虚构的。"""
from datetime import datetime
from types import SimpleNamespace

from app.db import SessionLocal
from app.wincc import reports


def _report(**kw):
    return SimpleNamespace(kind="hourly", lang="en", time="07:30", name="Belts", point_ids=[1], **kw)


def test_hourly_period_follows_the_shift(client):
    with SessionLocal() as db:
        start, end, label = reports.period(db, _report(), datetime(2026, 7, 6, 13, 0, 30), True)
        assert end - start == 6 * 3600 and label == "2026-07-06 Day shift"
        # 交班后第一个小时内：发整个上一班
        start, end, label = reports.period(db, _report(), datetime(2026, 7, 6, 15, 0, 30), True)
        assert end - start == 8 * 3600 and label == "2026-07-06 Day shift"


def test_hourly_text(client, monkeypatch):
    values = iter([658.2, 423.4, None])

    def stats(db, report, window):
        v = next(values)
        return {"rows": [{"point_id": 1, "avg": v, "analysis_allowed": v is not None}]}

    monkeypatch.setattr(reports, "_stats", stats)
    monkeypatch.setattr(reports, "get_settings", reports.get_settings)
    with SessionLocal() as db:
        start = reports._epoch(datetime(2026, 7, 6, 7, 0))
        points = [{"point_id": 1, "kind": "float", "unit": "t/h", "name": "7# Belt"}]
        monkeypatch.setattr(db, "execute", lambda q: SimpleNamespace(all=lambda: [(1, 2)]))
        lines = reports._hourly(db, _report(), start, start + 3 * 3600, points)
    assert lines == ["Capacity: 7# Belt", "07-08h: 658 t/h", "08-09h: 423 t/h", "09-10h: —", " ", "Average: 541 t/h"]


def test_clock_going_back_does_not_skip_an_hour(client):
    """2026-10-25 03:00 回拨到 02:00：两个“2 点”要各发一次。"""
    with SessionLocal() as db:
        first = reports.period(db, _report(), datetime(2026, 10, 25, 2, 0, 30, fold=0), True)
        second = reports.period(db, _report(), datetime(2026, 10, 25, 2, 0, 30, fold=1), True)
        assert second[1] - first[1] == 3600


def test_missed_end_of_shift_is_caught_up(client):
    with SessionLocal() as db:
        window = reports.period(db, _report(), datetime(2026, 7, 6, 17, 0, 30), True)  # 中班 15-17
        day_start = reports._epoch(datetime(2026, 7, 6, 7, 0))
        missed = reports._missed_shift(db, "hourly", (day_start + 3 * 3600) * 1000, window, "en")  # 只发到 10 点
        assert missed[:2] == (day_start, day_start + 8 * 3600)
        assert reports._missed_shift(db, "hourly", window[0] * 1000, window, "en") is None  # 上一班发全了
        assert reports._missed_shift(db, "hourly", (day_start - 86400) * 1000, window, "en") is None  # 太久的不补


def test_waits_for_the_last_minute_at_shift_change(client):
    """交班后 15 秒内最后一分钟还没入库：这时只发到上一个满小时，不提前发整班。"""
    with SessionLocal() as db:
        early = reports.period(db, _report(), datetime(2026, 7, 6, 15, 0, 5), True)
        later = reports.period(db, _report(), datetime(2026, 7, 6, 15, 0, 20), True)
        assert early[1] - early[0] == 7 * 3600 and later[1] - later[0] == 8 * 3600
