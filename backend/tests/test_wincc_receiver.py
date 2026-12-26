import base64
from dataclasses import replace

import pytest
from sqlalchemy import select

from app import secretbox
from app.db import SessionLocal
from app.models import WinccEvent, WinccPoint, WinccSource
from app.wincc import protocol as v4
from app.wincc import store
from app.wincc.receiver import Receiver, state

IP = "192.0.2.123"
KEY = bytes(range(32))


SEALERS = {}


def seal(p):
    """像真的采集机：一个来源一直用同一个会话，计数器连续"""
    return v4.encode(p, SEALERS.setdefault(p.source, v4.Sealer(KEY, p.source)))
NOW = 1798290000000
T = NOW // 1000
TAGS = ((1, 1, "DEMO_TANK", "液位", "m"), (2, 2, "DEMO_PUMP", "泵", ""))
VERSION = v4.table_version(TAGS)
TABLE = v4.Packet(2, "X", 0, NOW, 1, NOW, VERSION, points=TAGS)


@pytest.fixture
def receiver(client):
    with SessionLocal() as db:
        db.merge(
            WinccSource(
                code="X",
                name="DEMO_X",
                allowed_ip=IP,
                enabled=True,
                key_enc=secretbox.encrypt(base64.b64encode(KEY).decode()),
            )
        )
        db.commit()
    return Receiver(NOW)


def data(ms, value=10.0, index=1, quality=192):
    return replace(TABLE, type=1, seq=2, points=(), sample_ms=ms, values=((index, index, quality, 0, value),))


def test_rejection(receiver):
    raw = seal(data(NOW))
    assert not receiver.receive(raw, "192.0.2.124", NOW)
    assert not receiver.receive(raw[:-1] + bytes([raw[-1] ^ 1]), IP, NOW)
    for ms in (NOW - 7 * 86400000 - 1, NOW + 300001):
        assert not receiver.receive(seal(data(ms)), IP, NOW)
    assert not receiver.waiting and not receiver.pending


def test_late_and_duplicate(receiver):
    def send(packet, at=NOW):
        assert receiver.receive(seal(packet), IP, at)

    send(data(NOW))
    send(replace(TABLE, part=2, total=2, points=TAGS[1:]))
    assert receiver.waiting and not receiver.pending
    send(replace(TABLE, part=1, total=2, points=TAGS[:1]))
    assert not receiver.waiting
    pid = receiver.tables["X", VERSION][1]
    send(data(NOW, 999))
    send(data(NOW + 1000, quality=0))
    send(data(NOW + 2000, 30))
    receiver.tick(NOW + 70000)

    def stats(name):
        return next(receiver.store.rows(name, [pid], T - T % 3600, T + 3600))

    assert stats("sec").got == 3 and stats("minute").bad == 1
    assert stats("hour").avg == pytest.approx(20.0)
    send(replace(data(NOW + 3000, 50), flags=1), NOW + 910000)
    send(data(NOW + 1000, 123))
    send(data(NOW + 60000, 70), NOW + 910000)
    receiver.tick(NOW + 910000)
    assert stats("minute").avg == pytest.approx(30.0)
    assert stats("hour").avg == pytest.approx(40.0)
    assert stats("hour").last == 70 and stats("hour").bad == 1
    assert receiver.store.live()["X"]["values"][str(pid)][0] == 70
    # 重启后重放旧版本也不能覆盖坏值或改动已入库的秒。
    again = Receiver(NOW + 910000)
    assert again.receive(seal(data(NOW + 1000, 777)), IP, NOW + 910000)
    again.flush(NOW + 910000)
    trend = receiver.store.trend([pid], T, T + 5, 1, 1)
    assert trend["series"][0]["avg"] == [10, None, 30, 50, None]
    assert again.completeness("X", T + 910, 2) == pytest.approx(5 / (2 * 61))
    receiver.store.merge({T: {pid: {1: 777, 0: 999}}})
    assert stats("hour").avg == pytest.approx(40.0)


def test_timeout_and_event_transitions(receiver):
    new = ((9, 1, "DEMO_HI", "测试", "m"),)
    table = replace(TABLE, points=new, version=v4.table_version(new))
    p = replace(data(NOW, 20, index=1), version=table.version, values=((9, 1, 192, 0, 20),))
    assert receiver.receive(seal(p), IP, NOW)
    receiver.flush(NOW + 60001)
    assert receiver.receive(seal(table), IP, NOW + 61000)
    assert not receiver.pending
    pid = receiver.tables["X", table.version][9]
    with SessionLocal() as db:
        point = db.get(WinccPoint, pid)
        point.alarm, point.hi, point.alias = True, 15, "改名"
        db.commit()
    receiver.reload()
    for i, n in enumerate([20, 25, 25, 21, 22, 23, 10]):
        pkt = replace(p, sample_ms=NOW + 62000 + i * 1000, values=((9, 1, 192, 0, n),))
        assert receiver.receive(seal(pkt), IP, pkt.sample_ms)
    receiver.tick(NOW + 68000)
    live = receiver.live["X"]
    assert state(live, NOW + 68000) == "online" and state(live, NOW + 74000) == "stale"
    beat = replace(TABLE, type=3, points=(), heartbeat=dict(protocol="ua", state="error", points=1, good=0))
    assert receiver.receive(seal(beat), IP, NOW + 75000)
    assert state(live, NOW + 75000) == "opc_error"
    receiver.tick(NOW + 92000)
    assert state(live, NOW + 92000) == "offline"
    with SessionLocal() as db:
        kinds = list(db.scalars(select(WinccEvent.kind).where(WinccEvent.point_id == pid).order_by(WinccEvent.id)))
        assert kinds == ["hi", "normal"]
        assert db.get(WinccPoint, pid).alias == "改名"


def test_retention_and_disk(client, monkeypatch):
    h = store.history()
    day = T // store.DAY
    t = (day - 120) * store.DAY
    pid = 1000001
    h.merge({t: {pid: {1: 5.0}}, t + store.DAY * 115: {pid: {0: 2.0}}})
    monkeypatch.setattr(h, "free", lambda: store.LOW_SPACE + 1)
    low, removed = h.cleanup(T, store.DEFAULTS)
    assert not low and ("sec", day - 120) in removed and ("minute", day - 120) in removed
    assert len(list(h.rows("hour", [pid], t, T))) == 2
    monkeypatch.setattr(h, "free", lambda: 1)
    low, removed = h.cleanup(T, store.DEFAULTS)
    assert low and ("sec", day - 5) in removed
    assert not list(h.rows("sec", [pid], t, T))
    assert len(list(h.rows("minute", [pid], t, T))) == 1


def test_crc_and_renumber(receiver):
    tags = ((15, 1, "DEMO_RENUMBER", "首次", "m"),)
    v1 = replace(TABLE, points=tags, version=v4.table_version(tags))
    wrong = replace(v1, version=v1.version ^ 1)
    assert not receiver.receive(seal(wrong), IP, NOW)
    assert ("X", wrong.version) not in receiver.tables
    assert receiver.receive(seal(v1), IP, NOW)
    changed = ((88, 1, "DEMO_RENUMBER", "新版", "cm"),)
    v2 = replace(TABLE, points=changed, version=v4.table_version(changed))
    assert receiver.receive(seal(v2), IP, NOW)
    pid = receiver.tables["X", v2.version][88]
    assert pid == receiver.tables["X", v1.version][15]
    with SessionLocal() as db:
        point = db.get(WinccPoint, pid)
        assert point.alias == "首次" and point.unit == "m"
    # 手动补发从未收到的旧秒可以进历史，不能把实时值往回拨。
    recent = replace(v2, type=1, values=((88, 1, 192, 0, 10.0),), sample_ms=NOW, points=())
    late = replace(recent, version=v1.version, flags=2, values=((15, 1, 192, 0, 3.0),), sample_ms=NOW - 120000)
    for p in (recent, late):
        assert receiver.receive(seal(p), IP, NOW)
    receiver.tick(NOW)
    assert receiver.store.live()["X"]["values"][str(pid)] == [10.0, 192, NOW]
    assert next(receiver.store.rows("minute", [pid], T - 120, T)).avg == 3.0


def test_replay_survives_reload(receiver):
    first, second = seal(data(NOW)), seal(replace(data(NOW), flags=1))
    assert receiver.receive(first, IP, NOW)
    receiver.reload()
    assert not receiver.receive(first, IP, NOW)  # 配置没变，防重放记录还在
    assert receiver.receive(second, IP, NOW + 900000)  # 15 分钟后的重发是新加密的包，照收
