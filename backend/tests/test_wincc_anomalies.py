"""异常预警（试运行）：按虚构的小时数据判断。"""

from collections import defaultdict

from sqlalchemy import false

from app.db import SessionLocal
from app.models import AppSetting, Equipment, EquipmentPoint, WinccAnomaly, WinccPoint, WinccSource
from app.wincc import anomalies

HOUR, DAY = 3600, 86400
T = 2_000 * DAY + 12 * HOUR  # 任意一个整点


def test_range_needs_enough_hours():
    assert anomalies.normal_range([100.0] * 47) is None
    low, high = anomalies.normal_range([100.0] * 48)
    assert low == 98 and high == 102  # 数值恒定时也留 2% 余量


def _setup(db, source="Z"):
    db.add(WinccSource(code=source, name="demo", allowed_ip="127.0.0.1"))
    points = [WinccPoint(source=source, item_id=f"DEMO{n}", kind=kind) for n, kind in enumerate(("bool", "real"))]
    device = Equipment(code=f"DEMO-{source}", department_id=1, source_lang="zh", created_by=1, updated_by=1)
    db.add_all([*points, device])
    db.flush()
    db.add_all([EquipmentPoint(equipment_id=device.id, point_id=points[0].id, role="run"),
                EquipmentPoint(equipment_id=device.id, point_id=points[1].id)])
    db.commit()
    return device.id, points[0].id, points[1].id


class Fake:
    """点 → {小时: 平均值}"""

    def __init__(self, data):
        self.data = data

    state = anomalies.Hours.state


def test_low_high_stop_and_catch_up(client, monkeypatch):
    with SessionLocal() as db:
        eid, run, value = _setup(db)
    past = range(T - 30 * DAY, T, HOUR)
    data = {run: dict.fromkeys(past, 1.0), value: {t: 100.0 + t // HOUR % 10 for t in past}}
    now = T + HOUR + anomalies.WAIT
    data[run][T], data[value][T] = 1.0, 20.0  # 偏低
    data[run][T + HOUR], data[value][T + HOUR] = 1.0, 10.0  # 还偏低：并成一条
    data[run][T + 2 * HOUR] = 0.0  # 停机
    assert anomalies.FULL > 54 / 60  # 运行 54 分钟不算整小时
    data[run][T + 3 * HOUR] = 0.0  # 接着停
    data[run][T + 4 * HOUR], data[value][T + 4 * HOUR] = 1.0, 500.0  # 偏高
    monkeypatch.setattr(anomalies, "Hours", lambda points, start, end: Fake(data))
    for k in range(5):
        anomalies.run_due(now + k * HOUR)
    anomalies.run_due(now + 4 * HOUR)  # 同一小时不重复
    with SessionLocal() as db:
        rows = db.query(WinccAnomaly).order_by(WinccAnomaly.start).all()
        got = [(r.kind, r.point_id, (r.start - T) // HOUR, (r.end - T) // HOUR, r.value) for r in rows]
        assert got == [("low", value, 0, 2, 10.0), ("stop", None, 2, 4, None), ("high", value, 4, 5, 500.0)]
        assert db.get(AppSetting, anomalies.MARK).value == T + 4 * HOUR
        assert rows[0].equipment_id == eid


def test_marked_record_is_not_extended(client):
    with SessionLocal() as db:
        eid, _, value = _setup(db, "X")
        anomalies._record(db, eid, value, "low", T, 5.0, (8, 9))
        db.flush()
        anomalies._record(db, eid, value, "low", T + HOUR, 4.0, (8, 9))
        db.flush()
        first = db.query(WinccAnomaly).filter_by(equipment_id=eid).one()
        assert first.end == T + 2 * HOUR
        first.verdict = "false"
        db.flush()
        anomalies._record(db, eid, value, "low", T + 2 * HOUR, 3.0, (8, 9))
        db.flush()
        assert db.query(WinccAnomaly).filter_by(equipment_id=eid).count() == 2 and first.end == T + 2 * HOUR
        assert anomalies.learning(db, visible=false()) == []


def test_stop_is_not_guessed_across_missing_data(client):
    with SessionLocal() as db:
        eid, run, _ = _setup(db, "W")
        past = dict.fromkeys(range(T - 30 * DAY, T - HOUR, HOUR), 1.0)
        devices = {eid: ([db.get(WinccPoint, run)], [])}
        anomalies._check(db, devices, Fake({run: past | {T: 0.0}}), T)  # 上一小时缺数据
        db.flush()
        assert not db.query(WinccAnomaly).filter_by(equipment_id=eid).count()
        anomalies._check(db, devices, Fake({run: past | {T - HOUR: 0.5, T: 0.0}}), T)  # 上一小时开了一半
        db.flush()
        assert db.query(WinccAnomaly).filter_by(equipment_id=eid, kind="stop").count() == 1


def test_list_and_verdict(client, admin_h):
    with SessionLocal() as db:
        eid, _, value = _setup(db, "Y")
        db.add(WinccAnomaly(equipment_id=eid, point_id=value, kind="low", start=T, end=T + HOUR, value=1, lo=2, hi=3))
        db.commit()
    body = client.get("/api/wincc/anomalies", headers=admin_h).json()
    def mine(body):
        return next(i for i in body["items"] if i["code"] == "DEMO-Y")

    assert {e["code"]: e for e in body["equipment"]}["DEMO-Y"]["has_run"]
    ident = mine(body)["id"]
    assert client.post(f"/api/wincc/anomalies/{ident}", json={"verdict": "false"}, headers=admin_h).status_code == 200
    assert mine(client.get("/api/wincc/anomalies", headers=admin_h).json())["verdict"] == "false"
    assert client.post(f"/api/wincc/anomalies/{ident}", json={"verdict": "x"}, headers=admin_h).status_code == 422


def test_drift_and_flat_value(client, monkeypatch):
    T = globals()["T"] + 100 * DAY  # 排在别的用例记下的进度之后
    with SessionLocal() as db:
        _, run, value = _setup(db, "R")
    past = range(T - 30 * DAY, T + 6 * HOUR, HOUR)
    data = {run: dict.fromkeys(past, 1.0), value: {t: 50.0 + t // HOUR % 7 for t in past}}
    spread = {value: dict.fromkeys(past, 1.0)}
    # 连续 6 小时一路走高 11，超过平时整个波动宽度（6），但还在正常范围内
    for k, v in enumerate([47, 49, 51, 54, 56, 58]):
        data[value][T - (5 - k) * HOUR] = v
    for k in range(3, 6):  # 之后卡住 3 小时
        data[value][T + k * HOUR], spread[value][T + k * HOUR] = 55.0, 0.0

    class Spread(Fake):
        pass

    fake = Spread(defaultdict(dict, data))  # 前面用例的设备也在库里，它们没有数据
    fake.spread = spread
    monkeypatch.setattr(anomalies, "Hours", lambda points, start, end: fake)
    anomalies.run_due(T + HOUR + anomalies.WAIT)
    for k in range(3, 6):
        anomalies.run_due(T + (k + 1) * HOUR + anomalies.WAIT)
    with SessionLocal() as db:
        got = {(r.kind, (r.end - T) // HOUR) for r in db.query(WinccAnomaly).filter_by(point_id=value)}
    assert ("drift", 1) in got and ("flat", 6) in got


def test_notify_only_ticked_bots_and_new_events(client, monkeypatch):
    from app import feishu

    sent = []
    monkeypatch.setattr(anomalies.reports, "_post", lambda config, title, lines: sent.append((title, lines)))
    monkeypatch.setattr(anomalies.feishu, "deliver", lambda bot, config, send: send(config))
    with SessionLocal() as db:
        eid, _, value = _setup(db, "S")
        plant = db.get(Equipment, eid).plant_id
        rows = []
        anomalies._record(db, eid, value, "high", T, 9.0, (1, 2), plant_id=plant, new=rows)
        db.flush()
        anomalies._record(db, eid, value, "high", T - 9 * HOUR, 9.0, (1, 2), plant_id=plant, new=rows)
        anomalies._record(db, eid, value, "high", T + HOUR, 9.0, (1, 2), plant_id=plant, new=rows)  # 接着发生
        assert len(rows) == 2
        db.commit()
        anomalies.notify(db, rows, T)
        assert sent == []  # 没有机器人勾这个主题
        bot = feishu.Bot(id=1, name="demo", enabled=True, lang="zh", topics=["wincc_anomaly"], kinds=[], sources=[],
                         has_secret=False, config=("url", None), plant_id=plant, plant_ids=[])
        monkeypatch.setattr(anomalies.feishu, "targets", lambda db, topic, pid=None: [bot])
        anomalies.notify(db, rows, T)
    assert len(sent) == 1 and len(sent[0][1]) == 1 and "偏高 9.0" in sent[0][1][0] and "DEMO-S" in sent[0][1][0]
