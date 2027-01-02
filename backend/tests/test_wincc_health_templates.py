"""设备健康模板。历史和设备均为虚构。"""

import json

import pytest
from sqlalchemy import select

from app import assistant, permissions
from app.db import SessionLocal
from app.models import (AuditLog, Equipment, HealthBaseline, HealthCase, HealthSetup, Plant, ProcessCircuit,
                        Role, User, WinccPoint)
from app.routers import wincc_health
from app.wincc import digest, health
from tests import mill_demo
from tests.test_wincc_digest import _bot, _capture
from tests.test_wincc_health import detail, mill, run  # noqa: F401


def test_ballmill_reference(mill):
    hour = 500000 * health.HOUR
    mill_demo.fill(mill.h, mill.points, hour, mill_demo.rising)
    with SessionLocal() as db:
        setup = db.get(HealthSetup, mill.eid)
        row, = health.evaluate(db, setup, hour, health.BACKFILL)
        report, = health.backtest(db, setup, [setup.config], 7, hour)
        # 0107 的同一段虚构历史，连同极值、证据顺序和舍入一起比对。
        assert (row.rule, row.grp, row.start, row.end, row.level, row.score, row.rule_version) == (
            "bearing_temp", "bearing", 1799744400, 1800003600, 2, 2.433, 1)
        assert row.evidence == dict(
            signals=[dict(series="feed_temp", score=2.333, value=65, dev=7, median=58, p5=57.7, p95=58.3, n=720),
                     dict(series="bearing_diff", score=2.433, value=10.3, dev=7.3, median=3, p5=3, p95=3, n=720)],
            daily=[61, 63, 65], hours=72, condition=dict(power=8955, speed=11.97), rising=True)
        assert report == dict(total=1, severe=1, caught=0, real=0, noise=0, noise_cases=0, unseen=1, stable=168,
                              items=[dict(rule="bearing_temp", start=1799744400, end=1800003600, level=2)])


LIB = "/api/wincc/library"
HEALTH = "/api/wincc/health"
FIRST = mill_demo.BEARING
SECOND = "球磨机 磨机固定端轴承2#温度"
THIRD = "球磨机 磨机自由端轴承1#温度"
FLOW = dict(key="flow", names=dict(zh="演示流量"), group="process", unit="m³/h", kind="num", low=-10, high=200,
            words=["演示 流量 -备用", "protok -rezervni", "main flow"], multi=True, pick="min", judge="fall",
            limit=6, tol=1)


def create(client, mill, items=None, diffs=None):
    body = dict(kind="template", names=dict(en="Demo"), data=dict(items=items or [FLOW], diffs=diffs or []))
    r = client.post(LIB, headers=mill.admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def select_template(item):
    return dict(ref=item["ref"], content_rev=item["content_rev"])


def save(client, mill, rev, template=None, slots=None, status=200, **kw):
    body = dict(rev=rev, enabled=True, slots=slots if slots is not None else dict(flow=dict(points=[mill.points[FIRST]])),
                **kw)
    if template:
        body["template"] = select_template(template)
    r = client.put(f"{HEALTH}/{mill.eid}", headers=mill.admin, json=body)
    assert r.status_code == status, r.text
    return r.json().get("rev")


def drop(name, back, value):
    if name == FIRST:
        return 30 if back < 12 else 40
    if name == SECOND:
        return 60
    if name == THIRD:
        return 20
    return value


def test_preview_multilingual_suggestions_and_legacy_put(client, mill):
    d = detail(client, mill)
    assert d["setup"]["template"]["ref"] == "b:ballmill"
    assert len(d["metrics"]) == len(health.SLOTS) + 4
    assert all(x["limit"] is x["judge"] is x["tol"] is None for x in d["metrics"])
    item = create(client, mill)
    url = f"{HEALTH}/{mill.eid}"
    with SessionLocal.begin() as db:
        db.get(WinccPoint, mill.points[FIRST]).name_sr = "Protok vode"
        db.get(WinccPoint, mill.points[SECOND]).name_en = "Main Pump FLOW"
        db.get(WinccPoint, mill.points[THIRD]).name_zh = "演示备用流量"
    preview = client.get(url + "/template", params={"ref": item["ref"]}, headers=mill.admin).json()
    assert set(preview) == {"template", "metrics", "param_specs", "suggest"}
    assert preview["suggest"] == {"flow": [mill.points[FIRST], mill.points[SECOND]]}
    assert set(preview["param_specs"]) == set(health.GENERIC_PARAMS)
    save(client, mill, 1, item, limits={"flow": -1}, status=422)
    save(client, mill, 1, item, params={"load_pct": 30}, status=422)
    rev = save(client, mill, 1, item, limits={"flow": 8})
    rev = save(client, mill, rev, params={"hold_hours": 10})
    with SessionLocal() as db:
        log = db.scalar(select(AuditLog).filter_by(field="health_monitor").order_by(AuditLog.id.desc()))
        for snapshot in (log.old_value, log.new_value):
            assert json.loads(snapshot)["template"] == preview["template"]
    got = detail(client, mill)
    assert got["setup"]["template"] == preview["template"] and got["setup"]["limits"] == {"flow": 8}
    assert got["metrics"][0] == preview["metrics"][0] | dict(limit=8)
    assert got["setup"]["versions"][0]["limits"] == {"flow": 8}
    assert [v["params"]["hold_hours"] for v in got["setup"]["versions"]] == [10, 6]
    assert got["template_status"] == "current" and got["suggest"] == preview["suggest"]
    page = client.get(HEALTH, headers=mill.admin).json()
    assert page["generic_params"] == preview["param_specs"] and page["items"][0]["template"] == item["names"]
    client.delete(f"{LIB}/{item['id']}?rev=1", headers=mill.admin).raise_for_status()
    assert detail(client, mill)["template_status"] == "gone"
    assert client.get(url + "/template", params={"ref": item["ref"]}, headers=mill.admin).status_code == 404
    assert save(client, mill, rev, paused=True) == rev + 1
    assert detail(client, mill)["setup"]["limits"] == {"flow": 8}


def test_min_spread_diff_and_self_exclusion(client, mill):
    second = FLOW | dict(key="base", judge=None, limit=None)
    diff = dict(key="delta", names=dict(en="Difference"), group="process", unit="m³/h", op="diff",
                of=["flow", "base"], judge="shift", limit=4)
    spread = diff | dict(key="spread", op="spread", of=["flow"], judge="rise")
    item = create(client, mill, [FLOW, second], [diff, spread])
    slots = dict(flow=dict(points=[mill.points[FIRST], mill.points[SECOND]]), base=dict(points=[mill.points[THIRD]]))
    save(client, mill, 1, item, slots, limits=dict(flow=5))
    cases = {r.rule: r for r in run(mill, drop)}
    assert set(cases) == {"i:flow", "i:delta", "i:spread"}
    row = cases["i:flow"]
    assert row.template == item["ref"] and row.grp == "process" and row.level == 2
    signal, = row.evidence["signals"]
    assert signal == dict(series="flow", score=2, value=30, dev=-10, median=40, p5=40, p95=40, n=720,
                          names=item["data"]["items"][0]["names"], unit="m³/h", judge="fall", limit=5)
    assert cases["i:delta"].evidence["signals"][0]["value"] == 10
    assert cases["i:spread"].evidence["signals"][0]["value"] == 30
    d = detail(client, mill)
    assert d["groups"] == {"process": "review"} and d["group_order"] == ["process"]
    assert {m["series"]: m.get("median") for m in d["now"]}["delta"] == 20
    assert all(c["template"] == item["ref"] for c in d["cases"])
    url = f"{HEALTH}/{mill.eid}"
    for key, expected in (("flow", 30), ("spread", 30), ("delta", 10)):
        series = client.get(url + f"/series?days=7&key={key}", headers=mill.admin).json()
        assert [v for v in series["avg"] if v is not None][-1] == expected
    with wincc_health.BACKTEST_LOCK:
        busy = client.post(url + "/backtest", json={}, headers=mill.admin)
        assert busy.status_code == 409 and busy.json()["detail"] == "backtest is busy"
    trial = client.post(url + "/backtest", json=dict(days=7, limits={"flow": 12}), headers=mill.admin).json()
    assert trial["current"]["total"] == 3 and trial["candidate"]["total"] == 2
    item, = [x for x in trial["current"]["items"] if x["rule"] == "i:flow"]
    assert item["signal"] == dict(names=signal["names"], judge="fall")


def test_percentage_zero_median_is_not_normal(client, mill):
    item = create(client, mill, [FLOW | dict(judge="shift_pct", limit=10)])
    save(client, mill, 1, item)
    assert not run(mill, lambda n, b, v: (10 if b < 24 else 0) if n == FIRST else v)
    assert detail(client, mill)["groups"] == {"process": "nodata"}
    stats = dict(median=1, p5=0.99, p95=1.01)
    assert not health.judge("up_pct", 30, 1.4, stats, 0.5)
    assert health.judge("up_pct", 30, 1.5, stats, 0.5) > 1
    assert not health.judge("down_pct", 15, 0.9, stats)
    assert health.judge("down_pct", 15, 0.7, stats) == pytest.approx(2)


def test_frozen_update_switch_and_pinning(client, mill):
    a = create(client, mill)
    rev = save(client, mill, 1, a, limits=dict(flow=4))
    old, = run(mill, drop)
    d = detail(client, mill)
    until = d["baselines"][0]["until"]
    rev = save(client, mill, rev, baseline_until=until)
    url = f"{LIB}/{a['id']}"
    renamed = client.put(url, headers=mill.admin, json=dict(rev=1, names=dict(en="Renamed"))).json()
    save(client, mill, rev, a, status=409)
    assert detail(client, mill)["template_status"] == "newer"
    rev = save(client, mill, rev, renamed, baseline_until=until)
    assert detail(client, mill)["cases"][0]["id"] == old.id
    changed = client.put(url, headers=mill.admin, json=dict(rev=2, data=dict(items=[FLOW | dict(tol=5)]))).json()
    d = detail(client, mill)
    assert d["template_status"] == "newer" and d["setup"]["baseline_until"] == until and d["metrics"][0]["tol"] == 1
    rev = save(client, mill, rev, changed, baseline_until=until)
    d = detail(client, mill)
    assert not d["cases"] and d["setup"]["baseline_until"] is None
    assert d["metrics"][0]["tol"] == 5 and d["setup"]["limits"] == dict(flow=4)
    health.run_due(mill.now)
    first, = detail(client, mill)["cases"]
    client.post(f"{HEALTH}/cases/{first['id']}", json=dict(verdict="real"), headers=mill.admin).raise_for_status()
    rev = save(client, mill, rev, baseline_until=until)
    b = create(client, mill)
    rev = save(client, mill, rev, b, baseline_until=until)
    d = detail(client, mill)
    assert d["setup"]["baseline_until"] is None and not d["baselines"]
    assert len(d["setup"]["versions"]) == 1 and d["cases"][0]["verdict"] == "real"
    save(client, mill, rev, baseline_until=until, status=422)
    health.run_due(mill.now)
    d = detail(client, mill)
    assert len(d["baselines"]) == 1 and len(d["cases"]) == 2
    recent, reviewed = d["cases"]
    assert recent["template"] == b["ref"] and reviewed["template"] == a["ref"]
    assert not client.get(f"{HEALTH}/cases/{recent['id']}", headers=mill.admin).json()["history"]
    assert not client.get(f"{HEALTH}/cases/{reviewed['id']}", headers=mill.admin).json()["curves"]
    report = client.post(f"{HEALTH}/{mill.eid}/backtest", json=dict(days=7), headers=mill.admin).json()
    assert report["current"]["real"] == 0
    rev = save(client, mill, rev, dict(ref="b:ballmill", content_rev=1), slots={})
    d = detail(client, mill)
    assert d["setup"]["limits"] == {} and not d["baselines"] and d["cases"] == [reviewed]
    with SessionLocal() as db:
        assert db.get(HealthSetup, mill.eid).mark is None
        assert db.scalar(select(HealthBaseline)).data["template"] == b["ref"]


def test_no_generic_case_in_digests_or_assistant(client, mill, monkeypatch):
    a = create(client, mill)
    rev = save(client, mill, 1, a, limits=dict(flow=4))
    case, = run(mill, drop)
    sent = _capture(monkeypatch)

    def ask(db):
        user = db.scalar(select(User).filter_by(username="admin"))
        ctx = assistant.Ctx(db, user, permissions.who(db, user), None, "zh")
        return assistant.tool_past_cases(ctx).get("anomaly_cases", [])

    with SessionLocal() as db:
        db.add(ProcessCircuit(plant_id=case.plant_id, equipment_id=mill.eid, name="演示回路"))
        db.add(HealthCase(equipment_id=mill.eid, plant_id=case.plant_id, rule="load", grp="motor",
                          start=case.start, end=case.end, last_seen=case.last_seen, verdict="real",
                          score=1, level=1, evidence=dict(signals=[]), rule_version=1))
        _bot(db, case.plant_id, ["analysis_shift", "analysis_daily", "analysis_severe"])
        assert not digest.summary(db, case.plant_id, mill.hour - health.DAY, mill.hour, "zh", mill.now)
        assert not ask(db)
        db.get(HealthSetup, mill.eid).mark = None
        db.commit()
        assert not digest._behind(db, case.plant_id, mill.hour)
    digest.run_due(mill.now + digest.DELAY)
    assert not sent
    client.post(f"{HEALTH}/cases/{case.id}", headers=mill.admin, json=dict(verdict="real")).raise_for_status()
    save(client, mill, rev, dict(ref="b:ballmill", content_rev=1), slots={})
    with SessionLocal() as db:
        only, = ask(db)
        assert only["problem"] == assistant.HEALTH_RULES["load"]
        assert "i:flow" not in str(digest._health_lines(db, case.plant_id, mill.hour, "en"))


def test_records_pagination_plant_and_equipment_access(client, mill, leader_h):
    with SessionLocal.begin() as db:
        pid = db.get(HealthSetup, mill.eid).plant_id
        other = Plant(code="OTHER_DEMO", enabled=True, name_zh="示例", name_en="Demo", name_sr="Primer")
        db.add(other)
        db.flush()
        db.get(Equipment, mill.eid).company_shared = True
        for t, verdict, plant in ((1, "", pid), (2, "real", pid), (3, "", pid), (4, "", other.id)):
            db.add(HealthCase(equipment_id=mill.eid, plant_id=plant, start=t, end=t + 1, last_seen=t + 1,
                              level=1, score=1, rule="load", grp="motor", rule_version=1, verdict=verdict,
                              evidence=dict(signals=[])))
        role = db.scalar(select(Role).filter_by(code="leader"))
        role.permissions = {"wincc.view": "plant", "equipment.view": "none"}

    def page(headers=mill.admin, **params):
        r = client.get(HEALTH + "/cases", params=dict(plant_id=pid, **params), headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    assert page(limit=1)["total"] == 3 and page(limit=1)["items"][0]["last_seen"] == 4000
    middle, = page(offset=1, limit=1)["items"]
    assert middle["equipment_id"] == mill.eid and middle["names"]["zh"] and middle["code"] == "DEMO-MILL"
    assert page(verdict="real")["items"] == [middle]
    assert page(verdict="")["total"] == 2 and page(verdict="", offset=1)["items"][0]["start"] == 1000
    assert page(leader_h) == {"total": 0, "items": []}
