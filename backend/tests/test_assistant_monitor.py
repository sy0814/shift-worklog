"""AI 问答查监控数据：只看关联的点，点名不发出去，回答里的代号换回名称。数据全是虚构的。"""

import json

from app import assistant
from app.db import SessionLocal
from app.models import Equipment, EquipmentPoint, User, WinccPoint, WinccSource
from app.wincc import monitor

HOUR = 3600
END = 500_000 * HOUR


class Row:
    def __init__(self, pid, t, avg):
        self.pid, self.avg, self.n, self._mapping = pid, avg, 60, {"t": t}


class FakeHistory:
    def __init__(self, data):
        self.data = data

    def rows(self, table, ids, start, end):
        return [Row(p, t, v) for p in ids for t, v in sorted(self.data.get(p, {}).items()) if start <= t < end]


def _setup(db, src="M"):
    db.add(WinccSource(code=src, name="demo", allowed_ip="127.0.0.1"))
    points = [WinccPoint(source=src, item_id=f"DEMO_SECRET_{src}{n}", name_zh=name, kind="real", unit=unit)
              for n, (name, unit) in enumerate([("演示磨机电流", "A"), ("演示给矿量", "t/h")])]
    device = Equipment(code=f"DEMO-MILL-{src}", name_zh="演示球磨机" if src == "M" else "演示半自磨", department_id=1, source_lang="zh", created_by=1,
                       updated_by=1)
    db.add_all([*points, device])
    db.flush()
    db.add_all(EquipmentPoint(equipment_id=device.id, point_id=p.id) for p in points)
    db.commit()
    return device, points


def test_summary_and_names(client, monkeypatch):
    with SessionLocal() as db:
        device, (amp, feed) = _setup(db)
        times = range(END - 24 * HOUR, END, 60)
        data = {amp.id: {t: 100 + i % 50 for i, t in enumerate(times)},
                feed.id: {t: 900 + 2 * (i % 50) for i, t in enumerate(times)}}
        monkeypatch.setattr(monitor, "history", lambda: FakeHistory(data))
        out, names = monitor.summary(db, device.plant_id, device.id, 24, now=END, label=lambda p: p.name_zh)
        assert names == {"P1": "演示磨机电流", "P2": "演示给矿量"}
        assert out["related"] == [{"a": "P1", "b": "P2", "r": 1.0, "samples": 1440}]
        assert out["points"][0]["min"] == 100 and out["points"][0]["max"] == 149
        sent = json.dumps(out, ensure_ascii=False)
        assert "演示磨机电流" not in sent and "DEMO_SECRET" not in sent

        from app import permissions
        from app.routers import transfers
        monkeypatch.setattr(transfers, "can_view", lambda *a: True)
        user = db.query(User).first()
        ctx = assistant.Ctx(db=db, user=user, who=permissions.who(db, user), dept=1, lang="zh")
        ctx.point_names = names
        answer = assistant._names_back(ctx, "[P1] 和 [P2] 一起变化，[P9] 不认识")
        assert answer == "「演示磨机电流」 和 「演示给矿量」 一起变化，[P9] 不认识"
        # 下一轮把历史回答发出去之前，点名要再去掉
        assert "演示" not in assistant._hide_points(ctx, answer)
        monkeypatch.setattr(transfers, "can_view", lambda *a: False)
        denied = assistant.tool_monitoring_data(ctx, "演示球磨机")
        assert "points" not in denied["equipment"][0]


def test_focus_points_come_first_when_there_are_many(client, monkeypatch):
    with SessionLocal() as db:
        device, (amp, feed) = _setup(db, "N")
        more = [WinccPoint(source="N", item_id=f"DEMO_T{n}", name_zh=f"演示温度{n}", kind="real") for n in range(40)]
        db.add_all(more)
        db.flush()
        db.add_all(EquipmentPoint(equipment_id=device.id, point_id=p.id) for p in more)
        db.commit()
        monkeypatch.setattr(monitor, "history", lambda: FakeHistory({}))
        out, names = monitor.summary(db, device.plant_id, device.id, 24, now=END, label=lambda p: p.name_zh,
                                     focus=["给矿"])
        assert len(out["points"]) == monitor.MAX_POINTS and names["P1"] == "演示给矿量"
        assert out["note"].startswith("24 of 42")


def test_past_cases_follow_permission_and_show_review(client, monkeypatch):
    import time

    from app import permissions
    from app.models import HealthCase
    from app.routers import transfers
    with SessionLocal() as db:
        device, _ = _setup(db, "C")
        now = int(time.time())
        db.add(HealthCase(equipment_id=device.id, plant_id=device.plant_id, rule="bearing_temp", grp="bearing",
                          start=now - 7200, end=now - 3600, last_seen=now - 3600, level=1, score=1.5, rule_version=1,
                          verdict="real", cause="虚构原因：滤芯堵塞", action="虚构处理：更换滤芯",
                          evidence=dict(signals=[dict(series="feed_temp", value=65, median=58, dev=7)])))
        db.commit()
        monkeypatch.setattr(transfers, "can_view", lambda *a: True)
        user = db.query(User).first()
        ctx = assistant.Ctx(db=db, user=user, who=permissions.who(db, user), dept=1, lang="zh")
        got = assistant.tool_past_cases(ctx, device.code, "轴承")
        case, = got["anomaly_cases"]
        assert case["review"] == "confirmed fault" and case["cause"].endswith("滤芯堵塞")
        assert "note" in assistant.tool_past_cases(ctx, device.code, "皮带跑偏")
        monkeypatch.setattr(transfers, "can_view", lambda *a: False)
        assert "anomaly_cases" not in assistant.tool_past_cases(ctx, device.code) or \
            not assistant.tool_past_cases(ctx, device.code)["anomaly_cases"]
        db.query(HealthCase).filter(HealthCase.equipment_id == device.id).delete()
        db.commit()
