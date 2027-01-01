"""智能分析摘要发飞书：默认不发、同一份只发一次、不带人名和自由文字。数据全是虚构的。"""

from datetime import datetime

from sqlalchemy import select

from app import feishu, report_schedule
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditLog, HealthCase, WinccBot
from app.wincc import digest
from tests import mill_demo
from tests.test_wincc_health import mill, run  # noqa: F401  复用演示磨机

URL = "https://open.feishu.cn/open-apis/bot/v2/hook/demo-hook"


def _capture(monkeypatch):
    sent = []

    def deliver(bot_id, config, send):
        send(config)

    monkeypatch.setattr(feishu, "post_message", lambda url, secret, title, lines: sent.append(
        (title, " ".join(x.get("text", "") for line in lines for x in line))))
    monkeypatch.setattr(feishu, "deliver", deliver)
    monkeypatch.setattr(report_schedule, "_base_url", lambda: "https://192.0.2.5")  # 摘要不能带出内网地址
    return sent


def _bot(db, plant_id, topics):
    row = WinccBot(name="演示群", plant_id=plant_id, plant_ids=[], enabled=True, lang="zh", topics=topics,
                   kinds=[], sources=[])
    feishu.set_credentials(row, URL, None)
    db.add(row)
    db.commit()
    return row.id


def test_periods_follow_shift_boundaries():
    tz = get_settings().tz

    def at(h, m=0):
        return int(datetime(2027, 3, 10, h, m, tzinfo=tz).timestamp())

    shift, day = digest.periods(at(18, 30))
    assert shift == ("2027-03-10/day", at(7), at(15))
    assert day[0] == "2027-03-09" and day[2] - day[1] == 24 * 3600
    assert digest.periods(at(17, 59))[0][0] == "2027-03-10/night"


def test_nothing_is_sent_by_default_then_once_without_free_text(mill, monkeypatch):  # noqa: F811
    case, = run(mill, mill_demo.rising)
    now = mill.now + digest.DELAY
    sent = _capture(monkeypatch)
    with SessionLocal() as db:
        plant_id = db.get(HealthCase, case.id).plant_id
        bot = _bot(db, plant_id, ["wincc_report"])
    digest.run_due(now)
    assert sent == []
    with SessionLocal() as db:
        db.get(WinccBot, bot).topics = ["analysis_shift", "analysis_daily", "analysis_severe"]
        db.get(HealthCase, case.id).cause = "虚构人名张三的备注"
        db.commit()
    digest.run_due(now)
    assert len(sent) == 3
    text = " ".join(title + " " + body for title, body in sent)
    assert "轴承温度" in text and "待复核 1 条" in text and "DEMO-MILL" in text
    assert "张三" not in text and "DEMO_" not in text and "192.0.2" not in text
    computed = []
    real = digest.summary
    monkeypatch.setattr(digest, "summary", lambda *a: computed.append(1) or real(*a))
    digest.run_due(now + 60)
    assert len(sent) == 3 and computed == []
    with SessionLocal() as db:
        logged = db.scalars(select(AuditLog).where(AuditLog.field == "analysis_push")).all()
        assert len(logged) == 3 and all("sent" in x.new_value for x in logged)


def test_unconfigured_and_unlinked_inputs_do_not_block_judgement(mill):  # noqa: F811
    from app.models import EquipmentPoint, HealthSetup
    from app.wincc import health
    run(mill)
    with SessionLocal() as db:
        setup = db.get(HealthSetup, mill.eid)
        data = health.load(db, setup, mill.hour - 2 * 3600, mill.hour + 3600)[0]
        assert all(a in data.series and b in data.series
                   for key, (a, b) in ((k, v) for k, v in health.DERIVED.items() if len(v) == 2) if key in data.series)
        gone = setup.config["slots"]["power"]["points"]
        db.query(EquipmentPoint).filter(EquipmentPoint.point_id.in_(gone)).delete()
        db.commit()
        data = health.load(db, setup, mill.hour - 2 * 3600, mill.hour + 3600)[0]
        assert "power" not in data.slots and "feed_temp" in data.slots


def test_summary_waits_for_health_to_catch_up(mill, monkeypatch):  # noqa: F811
    from app.models import HealthSetup
    case, = run(mill, mill_demo.rising)
    sent = _capture(monkeypatch)
    now = mill.now + digest.DELAY
    with SessionLocal() as db:
        _bot(db, db.get(HealthCase, case.id).plant_id, ["analysis_shift"])
        db.get(HealthSetup, mill.eid).mark = 0
        db.commit()
    end = digest.periods(now)[0][2]
    digest.run_due(end + digest.DELAY + 60)
    assert sent == []
    digest.run_due(end + digest.DELAY + 3 * 3600 + 60)
    assert len(sent) == 1 and "DEMO-MILL" in sent[0][1] and "计算未完成" in sent[0][1]  # 有异常卡也要写
