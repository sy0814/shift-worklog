"""两厂同名班组、定期报表、飞书和 WinCC 三条发送路径。只用内存里的模拟接收端。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import delete, select

from app import analysis, app_settings, feishu, outbound, report_schedule as rs
from app.db import SessionLocal
from app.models import AiReport, Department, PlantSetting, TopologyLedger, WinccPoint, WinccReport, WinccSource, Worker
from app.wincc import reports
from .test_account_limits import ok
from .test_analysis import llm
from .test_feishu_bots import BODY, BOTS, HOOK, OLD, SCHEDULE
from .test_plant_owner import plants, task
from .test_plant_scope import denied, factory, person

NOW = datetime.combine(date.today() + timedelta(days=1), time(9))
URL = "/api/analysis"


def bot(client, h, name, pid, **options):
    rev = ok(client.get(BOTS, headers=h))["rev"]
    body = BODY | dict(name=name, plant_id=pid, url=HOOK + name, rev=rev) | options
    return ok(client.post(BOTS, headers=h, json=body))["items"][-1]


def plan(pid, lang="zh", **daily):
    return dict(plant_id=pid, company=pid is None, weekly={}, monthly={},
                daily=dict(enabled=True, feishu=True, lang=lang) | daily)


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(feishu, "post_message", lambda url, *a: calls.append(url.removeprefix(HOOK)))
    return calls


def test_transferred_to_plant_without_units(client, rollback_case):
    with SessionLocal.begin() as db:
        ids = plants(db)
        worker = Worker(name="Example", employee_no="test-moved", team_id=1)
        db.add(task(team_id=1, workers=[worker]))
        db.flush()
        worker.team_id = worker.department_id = None
        worker.plant_id = ids["mining"]
    with SessionLocal() as db:
        data = analysis.build_stats(db, date.today(), date.today(), 1, "en", plant_id=ids["concentrator"])
        assert data["totals"]["tasks"] >= 1
        assert all(w["name"] != "Example" for w in data["people"])


def test_report_requires_current_plant(client, admin_h, factory):
    a, _, other, _, _ = factory
    dates = dict(start=str(date.today()), end=str(date.today()))
    for headers in (admin_h, admin_h | {"X-Department": "999999"}):
        assert client.get(URL, headers=headers).status_code == 409
        assert client.post(URL, headers=headers, json=dates).status_code == 409
    for body in (dict(team_id=other.team), dict(plant_id=other.plant)):
        assert client.post(URL, headers=a.h, json=dates | body).status_code == 409
    assert ok(client.get(URL, headers=a.h)) == []


def test_scoped_groups(client, admin_h, factory, sent):
    a, b, other, manager, _ = factory
    x = bot(client, a.h, "X", a.plant)
    y = bot(client, other.h, "Y", other.plant)
    co = bot(client, admin_h, "Co", None)
    c = bot(client, admin_h, "Explicit", None, plant_ids=[a.plant])
    assert co["plant_id"] is None and c["plant_ids"] == [a.plant]
    for method, url, body in [
        ("GET", BOTS, None), ("POST", BOTS, BODY | dict(rev=1, plant_id=a.plant)),
        ("GET", SCHEDULE, None), ("PUT", SCHEDULE, plan(a.plant)),
        ("GET", OLD, None), ("PUT", OLD, dict(rev=1, items=[], plant_id=a.plant)),
    ]:
        denied(client.request(method, url, headers=manager.h, json=body))
    assert client.put(URL + "/feishu", headers=admin_h, json={"url": HOOK}).status_code == 409
    assert client.post(URL + "/feishu/test", headers=admin_h, json={}).status_code == 409
    assert client.get(SCHEDULE, headers=admin_h).status_code == 409
    assert client.put(SCHEDULE, headers=a.h, json=plan(other.plant)).status_code == 409
    assert client.put(SCHEDULE, headers=b.h, json=dict(daily={}, weekly={}, monthly={})).status_code == 409
    rev = ok(client.get(BOTS, headers=admin_h))["rev"]
    assert client.post(BOTS, headers=a.h, json=BODY | dict(rev=rev, url=HOOK)).status_code == 409
    assert client.post(BOTS, headers=a.h, json=BODY | dict(rev=rev, url=HOOK, plant_id=a.plant,
                                                           plant_ids=[other.plant])).status_code == 422
    assert client.put(SCHEDULE, headers=a.h, json=plan(a.plant, bot_ids=[y["id"]])).status_code == 422
    assert client.put(SCHEDULE, headers=a.h, json=plan(None, bot_ids=[x["id"]])).status_code == 422
    first = ok(client.put(SCHEDULE, headers=a.h, json=plan(a.plant, "sr", bot_ids=[x["id"]])))
    second = ok(client.get(SCHEDULE, headers=other.h))
    assert {v["id"] for v in first["bots"]} == {x["id"], c["id"]}
    active = ok(client.get(BOTS, headers=admin_h))["active_bots"]
    assert active[str(x["id"])] == ["daily"] and not active[str(y["id"])] and not active[str(c["id"])]
    assert first == ok(client.get(SCHEDULE, headers=b.h))
    assert not second["reports"]["daily"]["enabled"] and [v["id"] for v in second["bots"]] == [y["id"]]
    assert not ok(client.get(SCHEDULE + "?company=true", headers=admin_h))["reports"]["daily"]["enabled"]
    with SessionLocal() as db:
        assert feishu.targets(db, "daily") == []
        assert {v.name for v in feishu.targets(db, "daily", a.plant)} == {"X", "Explicit"}
        assert {v.name for v in feishu.targets(db, "daily", company=True)} == {"Co", "Explicit"}
        assert {v.name for v in feishu.targets(db, "manual", a.plant)} == {"X"}
    only = ok(client.get(OLD, headers=a.h))
    assert [v["id"] for v in only["items"]] == [x["id"]]
    denied(client.post(f"{OLD}/{y['id']}/test", headers=a.h, params={"plant_id": a.plant}))
    assert client.put(OLD, headers=a.h, json=only | dict(plant_id=other.plant)).status_code == 409
    ok(client.put(OLD, headers=a.h, json=only | dict(items=[])))
    assert {v["id"] for v in ok(client.get(BOTS, headers=admin_h))["items"]} == {y["id"], c["id"], co["id"]}
    assert ok(client.get(SCHEDULE, headers=a.h))["reports"]["daily"]["bot_ids"] == []
    assert sent == []


def test_change_bot_owner_and_subscription(client, admin_h, factory, sent):
    a, _, b, _, _ = factory
    item = bot(client, a.h, "Demo", a.plant)
    rid = item["id"]
    ok(client.put(SCHEDULE, headers=a.h, json=plan(a.plant, bot_ids=[rid])))

    def change(pid, **kw):
        rev = ok(client.get(BOTS, headers=admin_h))["rev"]
        return client.put(f"{BOTS}/{rid}", headers=admin_h, json=BODY | dict(plant_id=pid, rev=rev) | kw)

    assert change(None, topics=["manual"]).status_code == 422
    ok(change(a.plant, enabled=False))
    cfg = ok(client.get(SCHEDULE, headers=a.h))
    assert not cfg["bots"][0]["enabled"] and cfg["reports"]["daily"]["bot_ids"] == [rid]
    with SessionLocal() as db:
        assert not feishu.targets(db, "daily", a.plant)
    ok(client.put(SCHEDULE, headers=a.h, json=cfg["reports"] | dict(plant_id=a.plant)))
    ok(change(b.plant))
    assert ok(client.get(SCHEDULE, headers=a.h))["bots"] == []
    assert ok(client.get(OLD, headers=b.h))["items"][0]["id"] == rid
    ok(change(a.plant))
    assert ok(client.get(SCHEDULE, headers=a.h))["reports"]["daily"]["bot_ids"] == []
    ok(change(None, topics=["manual"], plant_ids=[a.plant]))
    with SessionLocal() as db:
        assert [x.id for x in feishu.targets(db, "manual", a.plant)] == [rid]
        assert not feishu.targets(db, "manual", b.plant)
        assert not feishu.targets(db, "daily", company=True)
    assert sent == []


def test_single_plant_legacy_plan_keeps_recipients(client, admin_h, rollback_case, sent):
    pid = ok(client.get(SCHEDULE, headers=admin_h))["plant_id"]
    rid = bot(client, admin_h, "Test", pid)["id"]
    bot(client, admin_h, "NotSelected", pid)
    ok(client.put(SCHEDULE, headers=admin_h, json=plan(pid, bot_ids=[rid])))
    old = dict(daily=dict(enabled=True, time="09:30", feishu=True), weekly={}, monthly={})
    daily = ok(client.put(SCHEDULE, headers=admin_h, json=old))["reports"]["daily"]
    assert daily["time"] == "09:30" and daily["bot_ids"] == [rid]
    assert sent == []


def test_generate_and_history(client, admin_h, factory, llm, sent):
    a, b, other, manager, rid = factory
    with SessionLocal.begin() as db:
        for u in (a, b, other):
            db.add(task(team_id=u.team, content_zh="Demo"))
    x = bot(client, a.h, "A", a.plant)
    bot(client, a.h, "NotSelected", a.plant)
    bot(client, other.h, "B", other.plant)
    bot(client, admin_h, "Company", None)
    ok(client.put(SCHEDULE, headers=a.h, json=plan(a.plant, "sr", bot_ids=[x["id"]])))
    ok(client.put(SCHEDULE, headers=other.h, json=plan(other.plant, "en", time="08:00")))
    assert rs.run_due(NOW) == 3
    assert sorted(sent) == ["A", "A", "B"] and len(llm.bodies) == 3
    sent.clear()
    ok(client.put(SCHEDULE, headers=admin_h, json=plan(None)))
    assert rs.run_due(NOW) == 1 and rs.run_due(NOW) == 0
    assert sent == ["Company"] and len(llm.bodies) == 4
    with SessionLocal() as db:
        rows = {r.department_id: r for r in db.scalars(select(AiReport).where(AiReport.kind == "daily"))}
    assert set(rows) == {None, a.dept, b.dept, other.dept}
    assert rows[None].company and rows[None].plant_id is None and rows[None].stats["totals"]["tasks"] >= 3
    assert rows[a.dept].lang == rows[b.dept].lang == "sr" and rows[other.dept].lang == "en"
    assert all(row.status == "done" and row.feishu_status == "sent" for row in rows.values())
    assert '"sample_tasks"' not in llm.bodies[-1]["messages"][1]["content"]
    h = manager.h
    assert len(ok(client.get(URL, headers=h, params=dict(plant_id=a.plant)))) == 2
    for query in (dict(plant_id=other.plant), dict(company=True)):
        denied(client.get(URL, headers=h, params=query))
    for row in (rows[None], rows[other.dept]):
        path = f"{URL}/{row.id}"
        for suffix in ("", "/html", "/html?download=true"):
            denied(client.get(path + suffix, headers=h))
        for action in ("/retry", "/feishu"):
            denied(client.post(path + action, headers=h))
    assert ok(client.get(URL + "?company=true", headers=admin_h))[0]["company"]
    target = f"{URL}/{rows[b.dept].id}"
    with SessionLocal.begin() as db:
        db.get(Department, b.dept).workshop_id = other.shop
    incoming = person(b.team, rid)
    denied(client.get(target, headers=incoming.h))
    assert ok(client.get(target, headers=h))["plant_id"] == a.plant
    assert ok(client.get(URL, headers=incoming.h)) == []
    assert rs.run_due(NOW) == 0
    ok(client.post(target + "/feishu", headers=admin_h))
    assert sent == ["Company", "A"]


def test_concurrent_catch_up(client, llm):
    # 每个线程独占数据库连接。rollback_case 会把所有会话绑到同一个保存点，不能用来测并发。
    with SessionLocal.begin() as db:
        pid = app_settings.plant_for(db, None)
        rs.save(db, plan(pid, feishu=False), pid)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sum(pool.map(rs.run_due, [NOW, NOW])) == 1
        with SessionLocal() as db:
            assert len(db.scalars(select(AiReport).where(AiReport.kind == "daily")).all()) == 1
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(AiReport).where(AiReport.kind == "daily", AiReport.plant_id == pid, AiReport.start == NOW.date() - timedelta(days=1)))
            db.delete(db.get(PlantSetting, (pid, rs.KEY)))


def test_retry_and_backfill(client, admin_h, factory, llm, sent):
    a, b, other, manager, _ = factory
    with SessionLocal.begin() as db:
        db.add(task(team_id=other.team, content_zh="Example"))
    bot(client, a.h, "A", a.plant)
    bot(client, other.h, "B", other.plant)
    ok(client.put(SCHEDULE, headers=other.h, json=plan(other.plant)))
    llm.status = 500
    assert rs.run_due(NOW) == 1 and sent == ["B"]
    row = ok(client.get(URL, headers=other.h))[0]
    assert row["status"] == "failed"
    retry = f"{URL}/{row['id']}/retry"
    denied(client.post(retry, headers=manager.h))
    assert rs.run_due(NOW) == 0
    llm.status = 200
    ok(client.post(retry, headers=admin_h))
    assert ok(client.get(URL, headers=other.h))[0]["status"] == "done" and sent == ["B", "B"]
    assert rs.run_due(NOW + timedelta(days=6)) == 1
    assert sent == ["B", "B", "B"]
    last = ok(client.get(URL, headers=other.h))[0]
    assert last["status"] == "failed" and last["plant_id"] == other.plant
    with SessionLocal.begin() as db:
        db.get(Department, other.dept).workshop_id = a.shop
    assert client.post(f"{URL}/{last['id']}/retry", headers=admin_h).status_code == 409
    assert sent == ["B", "B", "B"]


def test_wincc_sources_and_alarms(client, admin_h, factory, sent, monkeypatch):
    a, _, other, _, _ = factory
    with SessionLocal.begin() as db:
        db.add_all([WinccSource(code=code, name=code, plant_id=pid, allowed_ip="")
                    for code, pid in [("X", a.plant), ("Y", other.plant)]])
        point = WinccPoint(source="Y", item_id="Demo", kind="number")
        db.add(point)
        db.flush()
        mixed = WinccReport(plant_id=a.plant, name="Example", kind="daily", time="00:00",
                            lang="en", feishu=True, point_ids=[point.id])
        db.add(mixed)
    alarm = dict(kinds=["offline", "limit"], topics=["wincc_report"])
    rev = ok(client.get(BOTS, headers=admin_h))["rev"]
    for pid in (None, a.plant):
        body = BODY | alarm | dict(url=HOOK, rev=rev, plant_id=pid, sources=["Y"])
        assert client.post(BOTS, headers=a.h, json=body).status_code == 422
    bot(client, a.h, "A", a.plant, **alarm)
    bot(client, a.h, "B", other.plant, **alarm)
    bot(client, a.h, "C", None, plant_ids=[a.plant], **alarm)
    old = ok(client.get(OLD, headers=a.h))
    old["items"][0]["sources"] = ["Y"]
    assert client.put(OLD, headers=a.h, json=old).status_code == 422
    alarms = {}
    monkeypatch.setattr(reports, "_enqueue", lambda key, config, lines, *args: alarms.update({config[0][-1]: lines}))
    events = [dict(kind="offline", source=k) for k in ("X", "Y", "Z")]
    events.extend(dict(kind="hi", source="X", point_id=pid) for pid in (point.id, -1))
    reports.notify(events, {})
    assert alarms["A"] == alarms["C"] == ["X · Connection lost"]
    assert alarms["B"] == ["Y · Connection lost"]
    path = f"/api/wincc/reports/{mixed.id}/send"
    assert client.post(path, headers=admin_h).status_code == 409 and sent == []
    assert client.post(path, headers=admin_h, params={"plant_id": a.plant}).status_code == 400 and sent == []
    with SessionLocal.begin() as db:
        db.get(WinccReport, mixed.id).plant_id = other.plant
    ok(client.post(path, headers=admin_h, params={"plant_id": other.plant}))
    assert sent == ["B"]


def test_outbound_recognizes_devices_in_each_ledger(client, factory):
    a, _, b, _, _ = factory
    with SessionLocal.begin() as db:
        for u, tag in [(a, "DemoSwitch-A"), (b, "DemoSwitch-B")]:
            db.add(TopologyLedger(plant_id=u.plant, version=1, data={"sheets": {"devices": {"rows": [{"设备名": tag}]}}}))
    for translating in (False, True):
        things = outbound._things(translating)
        assert {"DemoSwitch-A", "DemoSwitch-B"} <= set(things)
        hide = outbound.Redactor([], [], things)
        assert hide.mask("DemoSwitch-A DemoSwitch-B") == "TAG_X01 TAG_X02"
