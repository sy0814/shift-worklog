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
