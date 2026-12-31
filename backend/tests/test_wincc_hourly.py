"""每小时报表：时间段和文字格式。数据都是虚构的。"""
from datetime import datetime
from types import SimpleNamespace

from app.db import SessionLocal
from app.wincc import reports


def _report(**kw):
    return SimpleNamespace(kind="hourly", lang="en", time="07:30", name="Belts", point_ids=[1], **kw)


def test_hourly_period_follows_the_shift(client):
    with SessionLocal() as db:
        start, end, label = reports.period(db, _report(), datetime(2026, 7, 6, 13, 5, 30), True)
        assert end - start == 6 * 3600 and label == "2026-07-06 Day shift"
        # 交班后第一个小时内：发整个上一班
        start, end, label = reports.period(db, _report(), datetime(2026, 7, 6, 15, 5, 30), True)
        assert end - start == 8 * 3600 and label == "2026-07-06 Day shift"


def _panel(names="前一日3号皮带每小时重量"):
    items = []
    for row, hour in enumerate((7, 8, 9), 1):
        items.append({"id": f"t{row}", "type": "text", "g": "f", "row": row, "col": 0, "label_zh": f"{hour}-{hour + 1}时重量"})
        for col, pid in ((1, hour * 10), (2, hour * 10 + 1)):
            items.append({"id": f"v{row}{col}", "type": "value", "g": "f", "row": row, "col": col, "bind": {"value": pid}})
    return SimpleNamespace(id=1, name_zh=names, name_sr="", name_en="", data={"panel": "belt3", "items": items})


def test_hourly_text_uses_the_values_already_collected(monkeypatch):
    screen = _panel()
    slots = reports.belts([screen])[0][1]
    assert slots == {7: (70, 71), 8: (80, 81), 9: (90, 91)}
    monkeypatch.setattr(reports, "_chosen", lambda db, report, screens=None: [(screen, slots)])
    # 9 点那一小时累计还是 0 = 还没写进来
    monkeypatch.setattr(reports, "_latest", lambda ids, at: {70: 259, 71: 500, 80: 0, 81: 500, 90: 0, 91: 0})
    start = reports._epoch(datetime(2026, 7, 6, 7, 0))
    lines = reports._hourly(None, _report(), start, start + 3 * 3600)
    assert lines == ["Capacity: 3# Belt", "07-08h: 259 t/h", "08-09h: 0 t/h", "09-10h: —", " ", "Average: 130 t/h"]
    assert reports.pending(None, _report(), (start, start + 3 * 3600, ""))
    assert not reports.pending(None, _report(), (start, start + 2 * 3600, ""))


def test_only_fully_selected_panels():
    a, b = _panel(), _panel("另一块面板")
    b.id, b.data["items"][1]["bind"] = 2, {"value": 999}  # 和 a 只共用一部分点
    db = SimpleNamespace(scalars=lambda query: [a, b])
    report = SimpleNamespace(point_ids=[70, 80, 90])
    assert [s.id for s, _ in reports._chosen(db, report)] == [1]


def test_old_shift_is_not_read_from_current_values():
    end = reports._epoch(datetime(2026, 7, 6, 15, 0))
    assert reports._read_at(end) == end + reports.GIVE_UP


def test_cleared_after_shift_change(monkeypatch):
    screen = _panel()
    slots = reports.belts([screen])[0][1]
    start = reports._epoch(datetime(2026, 7, 6, 7, 0))
    monkeypatch.setattr(reports, "_chosen", lambda db, report, screens=None: [(screen, slots)])
    # 10:30 面板被清零：7-8、8-9 点按各自结束后的数读，不受影响；9-10 点清零后读到累计 0 → 缺测
    full = {70: 259, 71: 500, 80: 423, 81: 900, 90: 647, 91: 1500}
    clear = start + 3 * 3600 + 1800
    monkeypatch.setattr(reports, "_latest", lambda ids, at: full if at < clear else dict.fromkeys(full, 0))
    lines = reports._hourly(None, _report(), start, start + 3 * 3600)
    assert lines[1:4] == ["07-08h: 259 t/h", "08-09h: 423 t/h", "09-10h: —"]


def test_belts_endpoint(client, admin_h):
    assert client.get("/api/wincc/reports/belts", headers=admin_h).json() == []


def test_clock_going_back_does_not_skip_an_hour(client):
    """2026-10-25 03:00 回拨到 02:00：两个“2 点”要各发一次。"""
    with SessionLocal() as db:
        first = reports.period(db, _report(), datetime(2026, 10, 25, 2, 5, 30, fold=0), True)
        second = reports.period(db, _report(), datetime(2026, 10, 25, 2, 5, 30, fold=1), True)
        assert second[1] - first[1] == 3600


def test_missed_end_of_shift_is_caught_up(client):
    with SessionLocal() as db:
        window = reports.period(db, _report(), datetime(2026, 7, 6, 17, 5, 30), True)  # 中班 15-17
        day_start = reports._epoch(datetime(2026, 7, 6, 7, 0))
        missed = reports._missed_shift(db, "hourly", (day_start + 3 * 3600) * 1000, window, "en")  # 只发到 10 点
        assert missed[:2] == (day_start, day_start + 8 * 3600)
        assert reports._missed_shift(db, "hourly", window[0] * 1000, window, "en") is None  # 上一班发全了
        assert reports._missed_shift(db, "hourly", (day_start - 86400) * 1000, window, "en") is None  # 太久的不补


def test_waits_for_the_last_minute_at_shift_change(client):
    """交班后 5 分钟内 MES 可能还没写进来：这时只发到上一个满小时，不提前发整班。"""
    with SessionLocal() as db:
        early = reports.period(db, _report(), datetime(2026, 7, 6, 15, 4, 0), True)
        later = reports.period(db, _report(), datetime(2026, 7, 6, 15, 6, 0), True)
        assert early[1] - early[0] == 7 * 3600 and later[1] - later[0] == 8 * 3600
