"""原有输出接口、来源和机器人。发送全部替换成进程内记录。"""
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Plant, WinccPoint, WinccSource
from app.wincc import push, reports
from app.wincc.receiver import Receiver
from .test_account_limits import ok, site
from .test_company_3b_reports import sent
from .test_company_3c_wincc import API, pair, reading
from .test_feishu_bots import HOOK, OLD, SETTINGS
from .test_plant_scope import denied, factory
from .test_wincc_out import API as OUT, CLIENT, CLIENTS, PUSH, PUSHES, bearer, isolated


@pytest.fixture
def deliveries(monkeypatch):
    calls = []
    monkeypatch.setattr(push, "send", lambda row, values, at: calls.append((row.id, [v["id"] for v in values])))
    return calls


def test_old_key_and_empty_selection_follow_only_own_sources(client, admin_h, isolated, deliveries):
    with SessionLocal() as db:
        plants = dict(db.execute(select(Plant.code, Plant.id)).all())
    a = SimpleNamespace(plant=plants["concentrator"])
    reading(a, "J")
    # 单厂旧请求，没有厂号，创建后继续用原来的 URL、密钥。
    cred = ok(client.post(CLIENTS, headers=admin_h, json=CLIENT | dict(sources=[])))
    job = ok(client.post(PUSHES, headers=admin_h, json=PUSH | dict(sources=[], enabled=True)))
    h = bearer(cred["token"])
    before = ok(client.get(OUT + "/points", headers=h))
    assert [r["id"] for r in before] == [a.pid]
    b = site(client, admin_h, "market")
    b.plant = plants["market"]
    reading(b, "K")
    foreign = ok(client.post(CLIENTS, headers=b.h, params=b.q, json=CLIENT | dict(sources=[])))
    assert ok(client.get(OUT + "/points", headers=h, params=b.q)) == before
    for u, auth, other in ((a, h, b), (b, bearer(foreign["token"]), a)):
        assert [r["code"] for r in ok(client.get(OUT + "/status", headers=auth))["sources"]] == [u.code]
        for path in ("/points", "/latest"):
            url = OUT + path
            assert [r["id"] for r in ok(client.get(url, headers=auth))] == [u.pid]
            assert ok(client.get(url, headers=auth, params={"source": other.code})) == []
            denied(client.get(url, headers=auth, params={"points": other.pid}))
            csv = client.get(url, headers=auth, params={"format": "csv"})
            assert csv.status_code == 200 and f"Demo_{other.code}" not in csv.text
        for path in ("/faults", "/faults/history"):
            assert [r["source"] for r in ok(client.get(OUT + path, headers=auth))["items"]] == [u.code]
        assert [r["point_id"] for r in ok(client.get(OUT + "/events", headers=auth))] == [u.pid]
        q = dict(start=1000, end=21000, points=f"{u.pid},{other.pid}")
        denied(client.get(OUT + "/history", headers=auth, params=q))
        q["points"] = u.pid
        assert ok(client.get(OUT + "/history", headers=auth, params=q))["series"][0]["id"] == u.pid
    assert push.run(job["id"]) is None and deliveries == [(job["id"], [a.pid])]
    more = SimpleNamespace(plant=a.plant)
    reading(more, "L")
    assert [r["id"] for r in ok(client.get(OUT + "/points", headers=h))] == [a.pid, more.pid]
    assert push.run(job["id"]) is None and deliveries[-1] == (job["id"], [a.pid, more.pid])


@pytest.mark.parametrize("path,body,action", [(CLIENTS, CLIENT, "rotate"), (PUSHES, PUSH, "test")])
def test_output_edit_delete_and_test_are_scoped(client, pair, path, body, action, deliveries):
    a, b, h = pair
    data = body | dict(sources=[])
    denied(client.get(path, headers=h, params=a.q))
    denied(client.post(path, headers=h, params=a.q, json=data))
    assert client.post(path, headers=a.h, json=data).status_code == 409
    for u in (a, b):
        u.row = ok(client.post(path, headers=u.h, params=u.q, json=data | dict(name="Demo " + u.code)))
    assert [c["id"] for c in ok(client.get(path, headers=a.h))] == [a.row["id"]]
    for forbidden in (dict(sources=[b.code]), dict(point_ids=[b.pid]), dict(point_ids=[b.pid], all_points=False)):
        denied(client.post(path, headers=a.h, params=a.q, json=data | forbidden))
        denied(client.put(f"{path}/{a.row['id']}", headers=a.h, params=a.q, json=data | forbidden))
    target = f"{path}/{b.row['id']}"
    denied(client.put(target, headers=a.h, params=a.q, json=data))
    denied(client.delete(target, headers=a.h, params=a.q))
    denied(client.post(target + "/" + action, headers=a.h, params=a.q))
    assert not deliveries
    assert [r["name"] for r in ok(client.get(path, headers=b.h))] == ["Demo Y"]
    ok(client.post(target + "/" + action, headers=b.h, params=b.q))
    if action == "test":
        assert deliveries == [(b.row["id"], [b.pid])]


def test_unregistered_old_point_cannot_change_owner(client, admin_h, pair):
    a, _, _ = pair
    with SessionLocal.begin() as db:
        pid = db.scalar(select(Plant.id).filter_by(code="concentrator"))
        db.add(WinccPoint(source="Z", item_id="Old", kind="number"))
    other = ok(client.get(SETTINGS, headers=a.h))
    assert "Z" not in other["free_codes"]
    entry = dict(code="Z", name="Demo")
    other["sources"].append(entry)
    assert client.put(SETTINGS, headers=a.h, params=a.q, json=other).status_code == 422
    old = ok(client.get(SETTINGS, headers=admin_h, params={"plant_id": pid}))
    assert "Z" in old["free_codes"]
    old["sources"].append(entry)
    ok(client.put(SETTINGS, headers=admin_h, params={"plant_id": pid}, json=old))
    assert [p["item_id"] for p in ok(client.get(API + "/points", headers=admin_h, params={"plant_id": pid}))] == ["Old"]


def test_source_retirement_receiver_and_bots(client, pair, sent, monkeypatch):
    a, b, h = pair
    for path in (SETTINGS, OLD):
        denied(client.get(path, headers=h, params=a.q))
        denied(client.put(path, headers=h, params=a.q, json=dict(rev=0, sources=[], items=[])))
    receiver = Receiver()
    assert set(receiver.sources) == {"X", "Y"}
    opener = receiver.sources["Y"]
    old = ok(client.get(SETTINGS, headers=a.h))
    assert [s["code"] for s in old["sources"]] == ["X"]
    assert not set(old["free_codes"]) & {"X", "Y"}
    assert client.put(SETTINGS, headers=a.h, json=old).status_code == 409
    mixed = old | dict(sources=old["sources"] + [dict(code="Y", name="Wrong")])
    assert client.put(SETTINGS, headers=a.h, params=a.q, json=mixed).status_code == 422
    denied(client.post(API + "/sources/Y/key", headers=a.h, params=a.q))
    gone = ok(client.put(SETTINGS, headers=a.h, params=a.q, json=old | dict(sources=[])))
    receiver.reload()
    assert set(receiver.sources) == {"Y"} and receiver.sources["Y"] is opener
    assert ok(client.get(API + "/points", headers=h))[0]["source_deleted"]
    other = ok(client.get(SETTINGS, headers=b.h))
    assert not other["retired_sources"] and "X" not in other["free_codes"]
    steal = other | dict(sources=old["sources"], restore_codes=["X"])
    assert client.put(SETTINGS, headers=b.h, params=b.q, json=steal).status_code == 422
    restore = gone | dict(sources=old["sources"], restore_codes=["X"])
    ok(client.put(SETTINGS, headers=a.h, params=a.q, json=restore))
    ok(client.post(API + "/sources/X/key", headers=a.h, params=a.q))
    receiver.reload()
    assert set(receiver.sources) == {"X", "Y"} and receiver.sources["Y"] is opener
    with SessionLocal() as db:
        assert db.get(WinccSource, "X").plant_id == a.plant
    for u in (a, b):
        bot = dict(name=u.code, enabled=True, lang="en", kinds=["offline"], sources=[], url=HOOK + u.code)
        cfg = ok(client.get(OLD, headers=u.h))
        assert cfg["sources"] == [u.code]
        u.bot = ok(client.put(OLD, headers=u.h, json=cfg | dict(items=[bot])))["items"][0]
    local = ok(client.get(OLD, headers=a.h))
    assert local["items"] == [a.bot]
    assert client.put(OLD, headers=a.h, json=local | dict(items=[a.bot | dict(sources=["Y"])])).status_code == 422
    denied(client.put(OLD, headers=a.h, json=local | dict(items=[b.bot])))
    denied(client.post(f"{OLD}/{b.bot['id']}/test", headers=a.h, params=a.q))
    assert sent == []
    queued = {}
    monkeypatch.setattr(reports, "_enqueue", lambda key, cfg, lines, *_: queued.update({key: lines}))
    reports.notify([dict(kind="offline", source=code) for code in ("X", "Y")], {})
    assert queued == {u.bot["id"]: ["Demo " + u.code + " · Connection lost"] for u in (a, b)}
    ok(client.put(OLD, headers=a.h, json=local | dict(items=[])))
    assert ok(client.get(OLD, headers=b.h))["items"] == [b.bot]
