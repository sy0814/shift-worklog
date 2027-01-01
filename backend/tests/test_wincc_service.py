"""服务心跳只解释断线，不改变数值通道的状态。"""

import base64
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app import secretbox
from app.db import SessionLocal
from app.models import WinccEvent, WinccSource
from app.wincc import protocol as v4
from app.wincc import receiver, reports, store

NOW = 1798290000000
IP = "192.0.2.41"
KEY = bytes(range(32))
ERROR = "DEMO 采集错误"
GAP = dict(kind="send", ago_ms=10000, ms=65000, error="DEMO 发送失败")
EXIT = dict(why="hung", code=None, ago_ms=79000)
URL = "/api/wincc"


@pytest.fixture
def device(client):
    with SessionLocal.begin() as db:
        for src in "AB":
            key = secretbox.encrypt(base64.b64encode(KEY).decode())
            db.add(WinccSource(code=src, name="DEMO_" + src, allowed_ip=IP, enabled=True, key_enc=key))
    yield receiver.Receiver(NOW)
    store.history().remove_live(["A", "B"])
    with SessionLocal.begin() as db:
        db.execute(delete(WinccEvent).where(WinccEvent.source.in_(["A", "B"])))
        db.execute(delete(WinccSource).where(WinccSource.code.in_(["A", "B"])))


def beat(r, sec, src="A", state="running"):
    hb = dict(protocol="ua", state=state, points=1, good=1, error="DEMO OPC")
    packet = v4.Packet(v4.HEARTBEAT, src, 0, 9, sec + 1, NOW + sec * 1000, 0, heartbeat=hb)
    assert r.receive(v4.encode(packet, v4.Sealer(KEY, src)), IP, NOW + sec * 1000)


def service(r, sec, src="A", session=9, seq=None, **fields):
    obj = dict(app="1.2.0", event="beat", every_s=60, up_ms=500000, boot_ms=900000, last_end="first",
               worker="running", restarts=0, exit=None, gap=None, error="")
    # 采集机的时钟慢了一天。
    packet = v4.Packet(v4.SERVICE, src, 0, session, seq or sec + 1, NOW - 86400000 + sec * 1000, 0, service=obj | fields)
    return r.receive(v4.encode(packet, v4.Sealer(KEY, src)), IP, NOW + sec * 1000)


def tick(r, *seconds):
    for sec in seconds:
        r.tick(NOW + sec * 1000)


def disconnect(r):
    beat(r, 0)
    tick(r, 0, 10, 16)


def events(src="A"):
    with SessionLocal() as db:
        return db.scalars(select(WinccEvent).where(WinccEvent.source == src).order_by(WinccEvent.id)).all()


def test_service_replay_and_clock_rollback(device):
    r = device
    assert service(r, 0, seq=7)
    tick(r, 0)
    assert receiver.state(r.live["A"], NOW) == "never"
    assert not events() and "clock_offset" not in r.live["A"]
    beat(r, 1)
    tick(r, 1)
    r = receiver.Receiver(NOW + 2000)
    assert not service(r, 2, seq=7) and not service(r, 3, seq=6)
    assert service(r, 4, session=12, seq=1)
    assert not service(r, 5, session=9, seq=8)
    assert not service(r, 6, session=3, seq=1)
    assert service(r, 65, session=3, seq=1)
    assert not service(r, 130, session=12, seq=2)
    assert "service" not in r.live["B"]
    live = r.live["A"]
    assert (live["last_at"], live["clock_offset"], live["service"]["at"]) == (NOW + 1000, 0, NOW + 65000)
    assert receiver.state(live, NOW + 130000) == "offline"


@pytest.mark.parametrize("cause", ["stop", "shutdown", "worker"])
def test_known_at_disconnect(device, client, admin_h, monkeypatch, cause):
    sent = []
    monkeypatch.setattr(reports, "notify", lambda batch, cfg: sent.extend(batch))
    beat(device, 0)
    tick(device, 0)
    assert sent[0]["kind"] == "online" and not sent[0].get("cause")
    event = "exit" if cause == "worker" else cause
    assert service(device, 2, event=event, worker="stopped", error=ERROR)
    tick(device, 10, 16)
    row = events()[-1]
    assert (row.kind, row.cause, row.detail) == ("offline", cause, ERROR if cause == "worker" else None)
    beat(device, 20)
    tick(device, 20)
    assert [(e["kind"], e.get("cause")) for e in sent[1:]] == [("offline", cause), ("online", cause)]
    restored, lost, first = client.get(URL + "/events", headers=admin_h).json()
    assert (lost["id"], lost["cause"], lost["detail"]) == (row.id, row.cause, row.detail)
    assert all(e["cause"] is e["detail"] is None for e in (first, restored))


@pytest.mark.parametrize("fields,cause,detail", [
    (dict(event="start", last_end="shutdown", up_ms=36000), "shutdown", None),
    (dict(last_end="stop", up_ms=40000), "stop", None),
    (dict(last_end="crash", up_ms=30000, boot_ms=40000), "power", None),
    (dict(last_end="crash", up_ms=30000), "crash", None),
    (dict(exit=EXIT, error=ERROR), "worker", ERROR),
    (dict(gap=dict(GAP, kind="sleep", error="")), "sleep", None),
    (dict(gap=GAP, error=ERROR), "local_net", GAP["error"]),
    (dict(last_end="crash", exit=dict(EXIT, ago_ms=120000), gap=dict(GAP, ago_ms=130000)), "network", None),
    (dict(last_end="first", up_ms=40000), None, None),
    (dict(last_end="crash", up_ms=1000), None, None),  # 恢复后才重启
])
def test_backfill_after_recovery(device, fields, cause, detail):
    disconnect(device)
    row = events()[-1]
    assert row.kind == "offline" and row.cause is None
    beat(device, 60)
    tick(device, 60)
    assert events()[-2].cause is None
    r = receiver.Receiver(NOW + 70000)
    beat(r, 75)
    assert service(r, 80, **fields)
    assert events()[-2].cause is None  # 收包时不写库
    tick(r, 80, 81)
    first, lost, restored = events()
    assert (lost.id, lost.cause, lost.detail) == (row.id, cause, detail)
    assert first.cause is restored.cause is None


def test_backfill_while_offline_and_retry(device, monkeypatch, caplog):
    disconnect(device)
    r = receiver.Receiver(NOW + 17000)
    assert service(r, 20, error=ERROR)

    def fail(*args):
        raise RuntimeError("DEMO_PRIVATE")

    with monkeypatch.context() as patch:
        patch.setattr(receiver, "update", fail)
        tick(r, 20)
        assert events()[-1].cause is None
        assert "补写失败" in caplog.text and "DEMO_PRIVATE" not in caplog.text
    r = receiver.Receiver(NOW + 21000)
    tick(r, 21)
    assert (events()[-1].cause, events()[-1].detail) == ("worker", ERROR)
    assert service(r, 22, event="stop")
    beat(r, 23)
    tick(r, 23)
    assert events()[-2].cause == "worker"


def test_receiver_update_takes_priority(device):
    beat(device, 0)
    tick(device, 0)
    r = receiver.Receiver(NOW + 300000)
    tick(r, 300)
    beat(r, 301)
    tick(r, 301)
    assert service(r, 310)
    tick(r, 310)
    assert events()[-2].cause == "receiver"


def test_network_needs_evidence_across_the_outage(device):
    assert service(device, 0)
    disconnect(device)
    beat(device, 30)
    tick(device, 30)
    assert events()[1].cause is None
    assert service(device, 31)
    tick(device, 31)
    assert events()[1].cause == "network"


def test_simultaneous_recovery_and_heartbeat(device, monkeypatch):
    sent = []
    monkeypatch.setattr(reports, "notify", lambda batch, cfg: sent.extend(batch))
    disconnect(device)
    beat(device, 40)
    assert service(device, 40)
    tick(device, 40)
    assert [e.cause for e in events()] == [None, "network", None]
    assert sent[-1]["kind"] == "online" and sent[-1]["cause"] == "network"


def test_old_exit_and_stop_are_not_reused(device):
    assert service(device, 0, event="stop")
    beat(device, 20)
    tick(device, 20, 30, 36)
    assert events()[-1].cause is None
    assert service(device, 38, session=10, gap=dict(GAP, ago_ms=0, ms=18000), exit=dict(EXIT, ago_ms=36000))
    tick(device, 38)
    assert events()[-1].cause == "local_net"


def test_old_collector_and_expired_evidence(device):
    disconnect(device)
    beat(device, 20)
    tick(device, 20)
    assert [e.kind for e in events()] == ["online", "offline", "online"]
    assert all(e.cause is e.detail is None for e in events())
    beat(device, 201)
    assert service(device, 201, gap=dict(GAP, ago_ms=185000))
    tick(device, 201)
    assert events()[1].cause is None


def test_separate_outages_and_sources(device):
    for src in "AB":
        beat(device, 0, src)
    tick(device, 0, 10, 16)
    beat(device, 30)
    tick(device, 30, 40, 46)
    beat(device, 60)
    tick(device, 60)
    beat(device, 75)
    assert service(device, 80, gap=dict(GAP, ago_ms=65000, ms=8000))
    tick(device, 80)
    assert [e.cause for e in events() if e.kind == "offline"] == ["local_net", "network"]
    assert events("B")[-1].cause is None


def test_source_change_and_removal(device):
    disconnect(device)
    with SessionLocal.begin() as db:
        db.get(WinccSource, "A").key_enc = secretbox.encrypt(base64.b64encode(KEY).decode())
        db.get(WinccSource, "B").deleted = True
    device.reload()
    assert "B" not in device.live
    assert service(device, 18, event="stop")
    beat(device, 20)
    tick(device, 20)
    assert events()[1].cause is None and events()[-1].kind == "online"
    with SessionLocal.begin() as db:
        db.get(WinccSource, "A").deleted = True
    device.reload()
    tick(device, 21)
    assert not device.sources and "A" not in device.store.live()


def test_service_diagnostics(device, client, admin_h, leader_h, monkeypatch):
    url = URL + "/sources/diagnostics"
    assert client.get(url, headers=leader_h).status_code == 403

    def read(sec, publish=True):
        if publish:
            tick(device, sec)
        monkeypatch.setattr("app.routers.wincc.millis", lambda: NOW + sec * 1000)
        rows = client.get(url, headers=admin_h).json()
        return next(row for row in rows if row["code"] == "A")

    assert read(0)["service"] is None
    assert service(device, 1, worker="stopped", restarts=3, error=ERROR)
    row = read(1)
    assert row["service"] == dict(at=NOW + 1000, app="1.2.0", up_ms=500000, boot_ms=900000,
                                  restarts=3, worker="stopped")
    assert (row["state"], row["reason"], row["detail"], row["last_at"]) == ("never", "worker", ERROR, None)
    beat(device, 2, state="error")
    assert read(2)["reason"] == "opc"
    assert read(18)["reason"] == "worker"
    assert read(151)["reason"] == "worker"
    assert read(152)["reason"] == "silent"
    for sec, event in [(155, "stop"), (156, "shutdown")]:
        assert service(device, sec, event=event)
        row = read(sec)
        assert row["reason"] == event and row["detail"] == ""
    assert not device.receive(b"MWC3", IP, NOW + 157000)
    assert read(157)["reason"] == "old"
    assert read(188, False)["reason"] == "receiver"
    with SessionLocal.begin() as db:
        db.get(WinccSource, "A").key_enc = None
    row = read(188, False)
    assert row["reason"] == "no_key" and row["service"] is None
    with SessionLocal.begin() as db:
        db.get(WinccSource, "A").enabled = False
    assert read(188, False)["reason"] == "disabled"


def test_notify_uses_fixed_reasons_only(device, monkeypatch):
    jobs = []
    bots = [SimpleNamespace(id=i, config=None, lang=lang, kinds=["offline"], sources=["A"])
            for i, lang in enumerate(reports.LANGS)]
    monkeypatch.setattr(reports.feishu, "enabled_bots", lambda db, cfg: bots)
    monkeypatch.setattr(reports, "_enqueue", lambda key, config, lines: jobs.append(lines))
    with SessionLocal.begin() as db:
        db.get(WinccSource, "A").name = "DEMO " + IP
    disconnect(device)
    assert service(device, 18, worker="stopped", error=ERROR)
    tick(device, 18)
    beat(device, 20)
    tick(device, 20)
    # 补写不另发一条，恢复通知才带上原因。
    assert len(jobs) == 9
    for i, lines in enumerate(jobs[6:]):
        assert lines[0].endswith(reports.CAUSES["worker"][i])
    assert ERROR not in str(jobs) and IP not in str(jobs)
    for kind in ("offline", "online"):
        for i, lang in enumerate(reports.LANGS):
            event = dict(source="A", kind=kind, detail=ERROR)
            plain = reports._alarm_line(event, lang, {}, {})
            assert ERROR not in plain
            for cause, labels in reports.CAUSES.items():
                assert reports._alarm_line(dict(event, cause=cause), lang, {}, {}) == plain + " · " + labels[i]
            assert reports._alarm_line(dict(event, cause="DEMO_UNKNOWN"), lang, {}, {}) == plain
