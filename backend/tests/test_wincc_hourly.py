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
    start = reports._epoch(datetime(2026, 7, 6, 7, 0))
    # 7-8 已刷新；8-9 刷新了、重量是 0；9-10 还是昨天的数 = 没写进来
    old = {70: 100, 71: 400, 80: 111, 81: 700, 90: 222, 91: 800}
    new = {70: 259, 71: 500, 80: 0, 81: 900, 90: 222, 91: 800}
    monkeypatch.setattr(reports, "_latest", lambda ids, at: _minutes(old if (at - start) % 3600 == 3480 else new))
    lines = reports._hourly(None, _report(), start, start + 3 * 3600)
    assert lines == ["Capacity: 3# Belt", "07-08h: 259 t/h", "08-09h: 0 t/h", "09-10h: —", " ", "Average: 130 t/h"]
    assert reports.pending(None, _report(), (start, start + 3 * 3600, ""))
    assert not reports.pending(None, _report(), (start, start + 2 * 3600, ""))


def _minutes(values, before=None):
    return {p: (v, (before or values)[p]) for p, v in values.items()}


def test_value_must_settle(monkeypatch):
    # 刚变的那一分钟（两个读数可能还没写齐）先不认
    end = reports._epoch(datetime(2026, 7, 6, 8, 0))
    old, new = {70: 100, 71: 400}, {70: 100, 71: 500}
    read = lambda ids, at: _minutes(old) if at < end else _minutes(new, old)
    monkeypatch.setattr(reports, "_latest", read)
    assert reports._slot_value([70, 71], (70, 71), end) is None
    monkeypatch.setattr(reports, "_latest", lambda ids, at: _minutes(old if at < end else new))
    assert reports._slot_value([70, 71], (70, 71), end) == 100


def test_total_updated_before_weight(monkeypatch):
    # 累计先变、重量还是昨天的：先等；到最晚时刻还没变，才认为和昨天一样
    end = reports._epoch(datetime(2026, 7, 6, 8, 0))
    monkeypatch.setattr(reports, "_latest", lambda ids, at: _minutes({70: 100, 71: 400 if at < end else 500}))
    monkeypatch.setattr(reports, "_read_at", lambda end: end + 120)
    assert reports._slot_value([70, 71], (70, 71), end) is None
    monkeypatch.setattr(reports, "_read_at", lambda end: end + reports.GIVE_UP - 1)
    assert reports._slot_value([70, 71], (70, 71), end) is None
    monkeypatch.setattr(reports, "_read_at", lambda end: end + reports.GIVE_UP)
    assert reports._slot_value([70, 71], (70, 71), end) == 100


def test_minutes_must_be_adjacent_and_complete(monkeypatch):
    def row(t, value):
        return SimpleNamespace(pid=1, n=1, last=value, _mapping={"t": t})

    rows = [row(600, 5), row(720, 5), row(780, 9)]
    monkeypatch.setattr(reports, "history", lambda: SimpleNamespace(rows=lambda *a: rows))
    assert reports._latest([1], 780) == {1: (5, None)}  # 中间缺一分钟；780 还没走完
    assert reports._latest([1], 840) == {1: (9, 5)}
    assert reports._latest([1], 900) == {}  # 刚结束的那一分钟缺了


def test_only_fully_selected_panels():
    a, b = _panel(), _panel("另一块面板")
    b.id, b.data["items"][1]["bind"] = 2, {"value": 999}  # 和 a 只共用一部分点
    db = SimpleNamespace(scalars=lambda query: [a, b])
    report = SimpleNamespace(point_ids=[70, 80, 90])
    assert [s.id for s, _ in reports._chosen(db, report)] == [1]


def test_waiting_or_calculated_weight_is_not_replaced_by_total():
    p = _panel()
    first = [i for i in p.data["items"] if i.get("type") == "value"][0]
    before = reports.belts([p])[0][1]
    tag = ["A", "calc:abcdefghijkl"]
    for change in (dict(bind={"value": -3}), dict(bind={}, wait={"value": tag}), dict(bind={})):
        old = dict(first)
        first.update(change)
        assert set(reports.belts([p])[0][1]) == set(before) - {7}
        first.clear()
        first.update(old)
    # 整格删掉也一样。等着的真实测点到了，和画面一样自动接上。
    p.data["items"].remove(first)
    assert set(reports.belts([p])[0][1]) == set(before) - {7}
    p.data["items"].append(first | dict(bind={}, wait={"value": ["A", "W"]}))
    assert reports.belts([p], {("A", "W"): 70})[0][1] == before
    p.data["items"] += [dict(type=kind, g=["old"], row={}, col=0, label_zh="7-8时") for kind in ("text", "value")]
    assert reports.belts([p], {("A", "W"): 70})[0][1] == before


def test_old_shift_is_not_read_from_current_values():
    end = reports._epoch(datetime(2026, 7, 6, 15, 0))
    assert reports._read_at(end) == end + reports.GIVE_UP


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
    """交班后 15 秒内最后一分钟还没入库：这时只发到上一个满小时，不提前发整班。"""
    with SessionLocal() as db:
        early = reports.period(db, _report(), datetime(2026, 7, 6, 15, 0, 5), True)
        later = reports.period(db, _report(), datetime(2026, 7, 6, 15, 0, 20), True)
        assert early[1] - early[0] == 7 * 3600 and later[1] - later[0] == 8 * 3600


def test_hourly_report_may_include_ordinary_points(monkeypatch):
    # 皮带面板之外的测点单独一段，看刚过去这一小时；皮带的重量点不重复列
    slots = {7: (70, 71)}
    monkeypatch.setattr(reports, "_chosen", lambda db, report, screens=None: [(_panel(), slots)])
    monkeypatch.setattr(reports, "_hourly", lambda *a: ["BELT"])
    asked = []
    monkeypatch.setattr(reports, "_hourly_points", lambda db, report, ids, end, screens=None: asked.append((ids, end)) or ["POINTS"])
    report = SimpleNamespace(kind="hourly", lang="en", name="x", point_ids=[70, 5, 6])
    body = reports.preview(None, report, (0, 7200, "day"))
    assert body["lines"] == ["BELT", " ", "POINTS"] and asked == [([5, 6], 7200)]
    report.point_ids = [70]  # 只有皮带：和原来一样
    assert reports.preview(None, report, (0, 7200, "day"))["lines"] == ["BELT"]


def test_hour_line():
    row = dict(name="P", kind="num", unit="A", avg=12.34, min=11, max=14, last=13, analysis_allowed=True)
    assert reports._hour_line(row, 1, "en") == "P: 12.3 A (11.0 ~ 14.0, last 13.0)"
    assert reports._hour_line(row | dict(avg=None, analysis_allowed=False), 1, "zh") == "P: — · 数据不足，暂不判断"
    switch = dict(name="M", kind="bool", last=1, run_hours=0.75, starts=2, analysis_allowed=True)
    assert reports._hour_line(switch, 0, "en") == "M: On · ran 45 min · starts: 2"


def test_names_come_from_the_screens():
    # 没起名的点按画面上的字认；状态字按位说哪些在动作；认不出的不猜
    items = [
        dict(id="m", type="motor", label_zh="磨机", bind={"run": 1, "runBit": 0}, vars=[dict(point=2, label_zh="电流")]),
        dict(id="l", type="lamp", label_zh="低压油泵", bind={"fault": 1, "faultBit": 3}),
        dict(id="h", type="text", g="g", row=1, col=0, label_zh="轴承温度", bind={}),
        dict(id="v", type="value", g="g", row=1, col=1, bind={"value": 3}),
        dict(id="n", type="value", bind={"value": 4}),
        dict(id="r", type="cyclonering", label_zh="旋流器", bind={}, vars=[dict(point=5, bit=1, label_zh="1号"), dict(point=6, label_zh="2号"), dict(point=5, bit=4, inv=True, shut=2, label_zh="3号")]),
    ]
    db = SimpleNamespace(scalars=lambda query: [SimpleNamespace(data={"items": items})])
    names, words = reports.screen_names(db, None, "zh")
    assert names == {1: "状态字", 2: "磨机 电流", 3: "轴承温度", 5: "状态字", 6: "旋流器 2号"}
    assert words == {1: [(0, False, "磨机"), (3, False, "低压油泵 故障")], 5: [(1, False, "旋流器 1号"), (4, True, "旋流器 3号", 2, False)]}
    assert reports._word_text(dict(last=16 + 2, bits=words[5]), "zh") == "当前动作：旋流器 1号"
    assert reports._word_text(dict(last=4, bits=words[5]), "zh") == "开、关同时到位，信号不对：旋流器 3号"
    assert reports._word_text(dict(last=4 + 2, bits=words[5]), "zh") == "当前动作：旋流器 1号；开、关同时到位，信号不对：旋流器 3号"
    assert reports._word_text(dict(last=9, bits=words[1]), "zh") == "当前动作：磨机、低压油泵 故障"
    assert reports._word_text(dict(last=0, bits=words[1]), "en") == "No signal active now"


def test_back_names_and_bits():
    data = dict(items=[dict(label_en="DEMO", bind=dict(back=7, backRun=True))],
                pipes=[dict(label_en="DEMO", bind=dict(back=8, backBit=31, invB=True, run=8, runBit=0))])
    db = SimpleNamespace(scalars=lambda query: [SimpleNamespace(data=data)])
    for lang, suffix in [("zh", "反转"), ("sr", "obrnut smer"), ("en", "reverse")]:
        names, words = reports.screen_names(db, None, lang)
        name = "DEMO " + suffix
        assert names[7] == name
        assert words == {8: [(0, False, "DEMO"), (31, True, name)]}
        assert name in reports._word_text(dict(last=0, bits=words[8]), lang)
        assert name not in reports._word_text(dict(last=-1, bits=words[8]), lang)
