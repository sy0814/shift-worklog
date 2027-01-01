"""虚构状态字。秒样本经 Store 写入，预警、学习进度共用同一份小时结果。"""

from types import SimpleNamespace

import pytest
from sqlalchemy import event, select, text

from app.db import SessionLocal, engine, make_engine
from app.models import AppSetting, Equipment, EquipmentPoint, WinccAnomaly, WinccPoint, WinccSource
from app.wincc import anomalies, store
from app.wincc.signals import bit_of

HOUR, DAY = 3600, 86400
T = 2000 * DAY + 12 * HOUR
NOW = T + HOUR + anomalies.WAIT


@pytest.mark.parametrize("word,bit,result", [
    (1, 0, 1), (2.0, 1, 1), (4, 1, 0), (4, 2, 1), (-2, 0, 0), (-2, 1, 1),
    (-1, 31, 1), (2**31, 31, 1), (-2**31, 31, 1), (2**32, 31, 0),
    (None, 0, None), (2.5, 1, None), (-2.5, 1, None), (float("nan"), 1, None), (float("inf"), 0, None),
])
def test_bit_of(word, bit, result):
    assert bit_of(word, bit) == result


@pytest.fixture
def hist(rollback_case, tmp_path, monkeypatch):
    pg = engine.dialect.name == "postgresql"
    h = store.Store(engine if pg else make_engine(f"sqlite:///{tmp_path}/history.db"))
    monkeypatch.setattr(anomalies, "history", lambda: h)
    monkeypatch.setattr(h, "free", lambda: store.LOW_SPACE + 1)
    yield h
    if pg:
        with h.engine.begin() as c:
            for table in (*store.TABLES, "sec_run_hours", "periods"):
                c.exec_driver_sql(f"DELETE FROM wincc.{table}")
    else:
        h.engine.dispose()


def device(*, boolean=False):
    with SessionLocal.begin() as db:
        db.add(WinccSource(code="Q", name="DEMO_Q", allowed_ip=""))
        pump = Equipment(code="QTK-ZJB9", department_id=1, source_lang="zh", created_by=1, updated_by=1)
        word, fault, value = [WinccPoint(source="Q", item_id="DEMO_" + suffix, kind="number")
                              for suffix in ("STATUS", "FAULT", "VALUE")]
        if boolean:
            word.kind = "bool"
        db.add_all([pump, word, fault, value])
        db.flush()
        run = dict(role="run") if boolean else dict(run_bit=1, fault_bit=2)
        db.add_all([EquipmentPoint(equipment_id=pump.id, point_id=word.id, **run),
                    EquipmentPoint(equipment_id=pump.id, point_id=fault.id, fault_bit=0),
                    EquipmentPoint(equipment_id=pump.id, point_id=value.id)])
        return pump.id, word.id, value.id


def samples(h, pid, readings):
    h.save_period("Q", 0, 10)
    h.merge({t + i * 60: {pid: dict.fromkeys(range(0, 60, 10), v)}
             for t, v in readings.items() for i in range(60)}, {pid: "Q"}, h.period_history())


def progress():
    with SessionLocal() as db:
        item, = anomalies.learning(db, NOW)
        return item


def test_period_change_and_boundary_match_bool(hist):
    hist.save_period("Q", T, 2)
    hist.save_period("Q", T + HOUR // 2, 5)
    # 应采 900 + 360，80% 刚好 1008 个。非采样时刻混入的值不能参与。
    data = {}
    n = 0
    for minute in range(60):
        word, switch, fewer = {}, {}, {}
        for s in range(60):
            if s % (2 if minute < 30 else 5):
                word[s] = 0.0
                continue
            on = n % 2
            word[s] = (-2.0 if on else 0.0) if n < 1008 else (2.5 if on else None)
            switch[s] = float(on) if n < 1008 else None
            fewer[s] = word[s] if n < 1007 else 0.25
            n += 1
        data[T + minute * 60] = {1: word, 2: switch, 3: fewer}
    hist.merge(data, {i: "Q" for i in (1, 2, 3)}, hist.period_history())
    keys = {(1, 31): "Q", (1, 0): "Q", (3, 31): "Q"}
    assert hist.fill_run_hours(keys, T, 10)
    counts = {(pid, b): (avg, n) for pid, b, t, avg, n in hist.run_hours(keys, T, T + HOUR)}
    assert counts[1, 31] == (0.5, 1008) and counts[1, 0] == (0, 1008) and counts[3, 31][1] == 1007
    points = [anomalies.RunBit(k, "Q") for k in keys] + [SimpleNamespace(id=2, source="Q")]
    hours = anomalies.Hours(points, T, T + HOUR)
    assert hours.data[1, 31][T] == pytest.approx(hours.data[2][T])
    assert [hours.state([p], T) for p in points] == ["mixed", "stop", None, "mixed"]
    assert hours.state(points, T) is None


def test_late_data_and_empty_hour(hist, monkeypatch):
    _, pid, _ = device()
    samples(hist, pid, {T - 3 * HOUR: 2, T - HOUR: -2})
    anomalies.run_due(NOW)
    assert progress()["hours"] == 2
    with hist.engine.connect() as c:
        rows = list(c.execute(text(f"SELECT pid,bit,t,avg,n FROM {hist.prefix}sec_run_hours ORDER BY t")))
    assert len(rows) == 4 and all(r.bit == 1 and r.pid == pid for r in rows)
    assert rows[-1] == (pid, 1, T, None, 0) and rows[1].n == 0
    samples(hist, pid, {T: 2})
    reads = []
    original = hist.rows

    def rows(name, ids, start, end):
        if name == "sec":
            reads.append((start, end))
        return original(name, ids, start, end)

    monkeypatch.setattr(hist, "rows", rows)
    assert progress()["hours"] == 2 and not reads  # 页面绝不展开秒数据
    anomalies.run_due(NOW + HOUR)
    assert sorted(reads) == [(T, T + HOUR), (T + HOUR, T + 2 * HOUR)]
    assert progress()["hours"] == 3
    anomalies.run_due(NOW + HOUR + 60)
    assert len(reads) == 2


def test_link_after_hour_already_checked(hist, client, admin_h):
    eid, pid, _ = device()
    with SessionLocal.begin() as db:
        db.get(EquipmentPoint, (eid, pid)).run_bit = None
    samples(hist, pid, {T - HOUR: 2, T: 0})
    anomalies.run_due(NOW)
    assert not progress()["has_run"]
    url = f"/api/equipment/{eid}/wincc-points"
    saved = client.get(url, headers=admin_h).json()
    for i, bit in enumerate((1, 0)):
        items = [dict(point_id=p["id"], run_bit=bit) if p["id"] == pid else dict(point_id=p["id"])
                 for p in saved["items"] if p["linked"]]
        result = client.put(url, headers=admin_h, json=dict(rev=saved["rev"], items=items))
        assert result.status_code == 200, result.text
        saved = result.json()
        assert progress()["hours"] == 0
        anomalies.run_due(NOW + (i + 1) * 60)
        assert progress()["hours"] == (1 if bit else 0)
        assert len(list(hist.run_hours({(pid, bit)}, T - HOUR, T + HOUR))) == 2
        with SessionLocal() as db:
            assert db.get(AppSetting, anomalies.PENDING) is None
            assert not db.scalar(select(WinccAnomaly))


@pytest.mark.parametrize("oldest,expected", [(2, ["stop"]), (0, []), (None, ["stop"])])
def test_backfill_budget_and_no_premature_stop(hist, monkeypatch, oldest, expected):
    _, pid, _ = device()
    days = {T - k * DAY: 2 for k in range(1, 8)}
    # 只看最近 7 天会报停机。第 8 天也停过时，7/8 不到九成。
    samples(hist, pid, days | {T - 8 * DAY: oldest, T - HOUR: 2, T: 0})
    monkeypatch.setattr(anomalies, "BIT_LIMIT", 169)
    anomalies.run_due(NOW)
    with SessionLocal() as db:
        assert db.get(AppSetting, anomalies.PENDING).value == T
        assert not db.scalar(select(WinccAnomaly))
    keys = {(pid, 1)}
    anomalies.run_due(NOW + 1)  # 同一分钟不能再抢一批
    assert len(list(hist.run_hours(keys, T - 8 * DAY, T + HOUR))) == 169
    anomalies.run_due(NOW + 60)
    with SessionLocal() as db:
        assert db.get(AppSetting, anomalies.PENDING) is None
        assert list(db.scalars(select(WinccAnomaly.kind))) == expected
    assert len(list(hist.run_hours(keys, T - 8 * DAY, T + HOUR))) == 193


def test_run_and_numeric_anomaly(hist):
    _, pid, value = device()
    running = range(T - 48 * HOUR, T + HOUR, HOUR)
    samples(hist, pid, dict.fromkeys(running, 2))
    # 模拟已有的数值点小时汇总。状态字按整数本身判断会把运行和故障点也算成数值点。
    with hist.engine.begin() as c:
        c.execute(text(f"INSERT INTO {hist.prefix}hour(t,pid,avg,n) VALUES (:t,:pid,:v,360)"),
                  [dict(t=t, pid=value, v=500 if t == T else 50) for t in running])
    anomalies.run_due(NOW)
    item = progress()
    assert item["has_run"] and item["hours"] == 49 and item["points"] == item["ready"] == 1
    with SessionLocal() as db:
        row, = db.scalars(select(WinccAnomaly))
        assert (row.kind, row.point_id, row.value) == ("high", value, 500)


def test_no_bit_reads_for_regular_devices(hist):
    device(boolean=True)
    statements = []

    def observe(conn, cursor, sql, params, context, many):
        statements.append(sql)

    event.listen(hist.engine, "before_cursor_execute", observe)
    try:
        anomalies.run_due(NOW)
        assert progress()["hours"] == 0
        assert statements and not any("FROM " + hist.prefix + "sec" in sql for sql in statements)
        hist.cleanup(NOW, store.DEFAULTS)
    finally:
        event.remove(hist.engine, "before_cursor_execute", observe)
    assert not any("run_hours" in sql for sql in statements)


def test_cleanup_run_hours(hist):
    keys = {(1, 0): "Q"}
    assert hist.fill_run_hours(keys, T, 2)
    hist.cleanup(T + 35 * DAY, store.DEFAULTS)
    assert list(hist.run_hours(keys, T - HOUR, T + HOUR)) == [(1, 0, T, None, 0)]
    hist.cleanup(T + 35 * DAY + HOUR, store.DEFAULTS)
    assert not list(hist.run_hours(keys, T - HOUR, T + HOUR))
