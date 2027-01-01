"""球磨机健康监测（虚构数据）：同工况基线、异常卡、复核、权限、不外发。"""

import pytest
from sqlalchemy import select

from app import feishu, translator
from app.db import SessionLocal, engine, make_engine
from app.models import AuditLog, Equipment, Plant, HealthBaseline, HealthCase, HealthSetup
from app.routers import wincc_health
from app.wincc import anomalies, health, store
from tests import mill_demo
from tests.conftest import login

HOUR, DAY = 3600, 86400


@pytest.fixture
def mill(client, rollback_case, tmp_path, monkeypatch):
    pg = engine.dialect.name == "postgresql"
    h = store.Store(engine if pg else make_engine(f"sqlite:///{tmp_path}/history.db"))
    for module in (anomalies, health, wincc_health):
        monkeypatch.setattr(module, "history", lambda: h)

    def refuse(*args, **kwargs):
        raise AssertionError("健康监测不得对外发送")
    monkeypatch.setattr(feishu, "deliver", refuse)
    monkeypatch.setattr(translator, "translate", refuse, raising=False)
    with SessionLocal() as db:
        eid, points = mill_demo.build(db)
    now = health.last_hour() + HOUR + anomalies.WAIT
    yield type("Mill", (), dict(h=h, eid=eid, points=points, now=now, hour=health.last_hour(),
                                admin=login(client, "admin", "admin123")))
    if pg:
        with h.engine.begin() as c:
            for table in (*store.TABLES, "sec_run_hours", "periods"):
                c.exec_driver_sql(f"DELETE FROM wincc.{table}")
    else:
        h.engine.dispose()


def run(mill, change=None, now=None):
    mill_demo.fill(mill.h, mill.points, mill.hour, change)
    health.run_due(now or mill.now)
    with SessionLocal() as db:
        return db.scalars(select(HealthCase).order_by(HealthCase.id)).all()


def detail(client, mill):
    r = client.get(f"/api/wincc/health/{mill.eid}", headers=mill.admin)
    assert r.status_code == 200, r.text
    return r.json()


def test_template_matching_separates_drive_ends(mill):
    names = {i: n for n, i in mill.points.items()}
    with SessionLocal() as db:
        slots = db.get(HealthSetup, mill.eid).config["slots"]
    got = {k: [names[i] for i in v["points"]] for k, v in slots.items()}
    assert got["motor_de"] == ["球磨机 主电机驱动侧轴承温度"]
    assert got["motor_nde"] == ["球磨机 主电机非驱动侧轴承温度"]
    assert len(got["stator"]) == 3 and len(got["feed_temp"]) == 2
    assert "pinion_vib" in got and "mill_vib" not in got and "motor_vib" not in got


def test_normal_operation_raises_nothing(client, mill):
    assert run(mill) == []
    d = detail(client, mill)
    assert d["groups"] == dict(motor="normal", bearing="normal", lub="normal", cool="normal")
    assert d["state"] == "run" and not any(q["issues"] for q in d["quality"])
    assert d["baselines"] and d["baselines"][0]["series"]["feed_temp"]["median"] == pytest.approx(58)


def test_three_day_rise_gives_one_card_for_review(client, mill):
    case, = run(mill, mill_demo.rising)
    assert (case.rule, case.grp, case.verdict, case.level) == ("bearing_temp", "bearing", "", 2)
    top = case.evidence["signals"][0]
    assert top["series"] == "feed_temp" and top["median"] == pytest.approx(58, abs=.05)
    assert top["dev"] == pytest.approx(7, abs=.05)
    assert case.evidence["daily"] == [61, 63, 65] and case.evidence["rising"]
    assert case.end - case.start == 72 * HOUR
    d = detail(client, mill)
    assert d["groups"]["bearing"] == "review" and d["groups"]["cool"] == "normal"
    health.run_due(mill.now + HOUR)  # 下一小时重算，不重复出卡
    with SessionLocal() as db:
        assert len(db.scalars(select(HealthCase)).all()) == 1


def test_load_change_is_compared_with_similar_load(mill):
    def change(name, back, value):
        high = back // 24 % 3 == 0  # 每三天有一天高负荷，温度也高 5℃
        if name == "球磨机 功率":
            return value * 1.2 if high else value
        if name == mill_demo.BEARING:
            return value + 5 if high else value
        return value
    assert run(mill, change) == []


def test_missing_data_is_not_a_stop(client, mill):
    assert run(mill, lambda name, back, value: None if back < 12 else value) == []
    d = detail(client, mill)
    assert d["state"] is None
    assert all("nodata" in q["issues"] for q in d["quality"])


def test_real_zero_is_kept_and_wrong_scale_is_rejected(client, mill):
    def change(name, back, value):
        if back >= 72:
            return value
        if name == mill_demo.BEARING:
            return value * 100  # 倍率错
        if name == "球磨机 冷却水流量":
            return 0  # 真实的 0
        return value
    case, = run(mill, change)
    assert case.rule == "cool" and case.evidence["signals"][0]["value"] == 0
    issues = {q["point_id"]: q["issues"] for q in detail(client, mill)["quality"]}
    assert "range" in issues[mill.points[mill_demo.BEARING]]


def test_review_is_kept_audited_and_not_overwritten(client, mill):
    case, = run(mill, mill_demo.rising)
    url = f"/api/wincc/health/cases/{case.id}"
    got = client.get(url, headers=mill.admin).json()
    assert got["curves"][0]["series"] == "feed_temp" and got["curves"][0]["avg"]
    body = dict(verdict="real", cause="演示：测温头松动", action="紧固", effect="恢复", seen="")
    assert client.post(url, json=body, headers=mill.admin).status_code == 200
    assert client.post(url, json=body, headers=mill.admin).status_code == 409  # 别人刚改过
    assert detail(client, mill)["groups"]["bearing"] == "abnormal"
    health.run_due(mill.now + HOUR)
    with SessionLocal() as db:
        row, = db.scalars(select(HealthCase)).all()
        assert (row.verdict, row.cause) == ("real", "演示：测温头松动")
        assert db.scalar(select(AuditLog.id).where(AuditLog.field == "health_case"))


def test_false_alarm_returns_to_normal_samples(mill):
    case, = run(mill, mill_demo.rising)
    with SessionLocal() as db:
        assert health.excluded_hours(db, mill.eid, db.get(HealthSetup, mill.eid).plant_id, 0, mill.now)
        db.get(HealthCase, case.id).verdict = "false"
        db.commit()
        assert not health.excluded_hours(db, mill.eid, db.get(HealthSetup, mill.eid).plant_id, 0, mill.now)


def test_late_data_extends_the_same_card(mill):
    first, = run(mill, lambda n, back, v: None if back < 10 else mill_demo.rising(n, back, v))
    assert first.end == mill.hour - 9 * HOUR
    mill_demo.fill(mill.h, mill.points, mill.hour, mill_demo.rising)
    health.run_due(mill.now + HOUR)
    with SessionLocal() as db:
        row, = db.scalars(select(HealthCase)).all()
        assert row.id == first.id and row.end == mill.hour + HOUR


def test_settings_checks_pin_and_recompute(client, mill):
    run(mill, mill_demo.rising)
    d = detail(client, mill)
    setup = d["setup"]
    url = f"/api/wincc/health/{mill.eid}"
    body = dict(rev=setup["rev"], enabled=True, paused=False, slots=setup["slots"], params={})
    for bad in (dict(slots=dict(power=dict(points=[999999]))), dict(params=dict(temp_delta=999)),
                dict(slots=dict(current=dict(points=[mill.points["球磨机 运行信号"]]))), dict(baseline_until=1)):
        assert client.put(url, json=body | bad, headers=mill.admin).status_code == 422
    pin = d["baselines"][0]["until"]
    assert client.put(url, json=body | dict(baseline_until=pin), headers=mill.admin).status_code == 200
    assert client.put(url, json=body, headers=mill.admin).status_code == 409
    assert client.post(url + "/recompute", headers=mill.admin).status_code == 200
    r = client.get(url + "/series?key=bearing_diff&days=7", headers=mill.admin)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["avg"] and len(got["t"]) == len(got["avg"])
    assert len(client.get(url + "/series?key=current&days=1", headers=mill.admin).json()["t"]) >= 1440
    rev = detail(client, mill)["setup"]["rev"]
    assert client.put(url, json=body | dict(rev=rev, paused=True), headers=mill.admin).status_code == 200
    assert client.post(url + "/recompute", headers=mill.admin).status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(HealthBaseline.id).where(HealthBaseline.equipment_id == mill.eid))


def test_off_by_default_and_needs_permission(client, mill):
    with SessionLocal() as db:
        db.get(HealthSetup, mill.eid).enabled = False
        db.commit()
    assert run(mill, mill_demo.rising) == []
    assert client.get("/api/wincc/health").status_code == 401
    assert client.get("/api/wincc/health/999999", headers=mill.admin).status_code == 404


def test_backtest_compares_parameters_without_writing(client, mill):
    case, = run(mill, mill_demo.rising)
    url = f"/api/wincc/health/{mill.eid}"
    client.post(f"/api/wincc/health/cases/{case.id}", json=dict(verdict="real"), headers=mill.admin).raise_for_status()
    with SessionLocal() as db:
        before = (db.get(HealthSetup, mill.eid).rev, len(db.scalars(select(HealthCase)).all()))
    r = client.post(url + "/backtest", json=dict(days=7, params=dict(temp_delta=20, diff_delta=20)),
                    headers=mill.admin)
    assert r.status_code == 200, r.text
    now, trial = r.json()["current"], r.json()["candidate"]
    assert (now["caught"], now["real"], now["total"]) == (1, 1, 1)
    assert (trial["caught"], trial["real"], trial["total"]) == (0, 1, 0)
    assert client.post(url + "/backtest", json=dict(params=dict(temp_delta=999)), headers=mill.admin).status_code == 422
    with SessionLocal() as db:
        assert (db.get(HealthSetup, mill.eid).rev, len(db.scalars(select(HealthCase)).all())) == before


def test_parameter_versions_can_be_restored(client, mill):
    url = f"/api/wincc/health/{mill.eid}"
    setup = detail(client, mill)["setup"]
    body = dict(rev=setup["rev"], enabled=True, slots=setup["slots"], params=dict(hold_hours=12))
    client.put(url, json=body, headers=mill.admin).raise_for_status()
    new = detail(client, mill)["setup"]
    assert [v["params"]["hold_hours"] for v in new["versions"]] == [12, 6]
    old = new["versions"][-1]["params"]
    client.put(url, json=body | dict(rev=new["rev"], params=old), headers=mill.admin).raise_for_status()
    assert [v["params"]["hold_hours"] for v in detail(client, mill)["setup"]["versions"]] == [6, 12, 6]


def test_shared_equipment_cases_stay_in_their_plant(client, mill):
    case, = run(mill, mill_demo.rising)
    with SessionLocal() as db:
        other = Plant(code="DEMO_PLANT", name_zh="示范厂", name_sr="Demo", name_en="Demo", enabled=True)
        db.add(other)
        db.flush()
        db.get(Equipment, mill.eid).company_shared = True
        pid = other.id
        db.commit()
    with SessionLocal() as db:
        # 另一个厂看同一台共享设备：记录属于别厂，不能带出来
        assert wincc_health._cases(db, mill.eid, pid) == []
        assert wincc_health._cases(db, mill.eid, db.get(HealthCase, case.id).plant_id)


def test_task_text_follows_task_permission(client, mill, monkeypatch):
    """能看设备不等于能看任务正文。"""
    monkeypatch.setattr(wincc_health, "readable", lambda db, w, task: False)
    case, = run(mill, mill_demo.rising)
    r = client.get(f"/api/wincc/health/cases/{case.id}", headers=mill.admin)
    assert r.status_code == 200 and r.json()["tasks"] == [] and r.json()["cards"] == []


def test_hold_longer_than_default_lookback_still_fires(mill):
    with SessionLocal() as db:
        setup = db.get(HealthSetup, mill.eid)
        setup.config = {**setup.config, "params": {**(setup.config.get("params") or {}), "hold_hours": 60}}
        db.commit()
    assert [c.rule for c in run(mill, mill_demo.rising)] == ["bearing_temp"]
