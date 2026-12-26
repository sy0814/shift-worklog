"""评审回归：采集时钟、周期、审计、报警、运行维护。"""

import base64
import errno
import json
import socket
import subprocess
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import feishu, secretbox
from app.db import SessionLocal
from app.models import AuditLog, WinccEvent, WinccPoint, WinccReport, WinccSource
from app.wincc import protocol as v4
from app.wincc import receiver, reports, store

IP = "192.0.2.65"
KEY = bytes(range(32))


SEALERS = {}


def seal(p):
    """像真的采集机：一个来源一直用同一个会话，计数器连续"""
    return v4.encode(p, SEALERS.setdefault(p.source, v4.Sealer(KEY, p.source)))
URL = "/api/wincc"
T = receiver.millis() // 3600000 * 3600 - 7200
NOW = T * 1000


class Device:
    def __init__(self, src, kind=1):
        self.src = src
        with SessionLocal() as db:
            db.add(
                WinccSource(
                    code=src,
                    name="DEMO_" + src,
                    allowed_ip=IP,
                    enabled=True,
                    key_enc=secretbox.encrypt(base64.b64encode(KEY).decode()),
                )
            )
            db.commit()
        self.r = receiver.Receiver(NOW)
        self.tag = "DEMO_" + src + "_TEST"
        self.table(kind, 1)
        self.pid = self.r.tables[src, self.version][1]

    @property
    def live(self):
        return self.r.live[self.src]

    def send(self, p, at):
        return self.r.receive(seal(p), IP, at)

    def table(self, kind, seq):
        tags = ((1, kind, self.tag, "原名", "m"),)
        self.version = v4.table_version(tags)
        assert self.send(v4.Packet(2, self.src, 0, NOW, seq, NOW, self.version, points=tags), NOW)

    def beat(self, at=0, step=1, seq=2, session=NOW, offset=0):
        return self.send(
            v4.Packet(
                3,
                self.src,
                0,
                session,
                seq,
                NOW + at + offset,
                self.version,
                heartbeat=dict(protocol="ua", state="running", points=1, good=1, period_ms=step * 1000),
            ),
            NOW + at,
        )

    def value(self, sec, val=1.0, delay=0, flags=0, quality=192):
        p = v4.Packet(
            1,
            self.src,
            flags,
            NOW,
            10 + sec,
            NOW + sec * 1000,
            self.version,
            sample_ms=NOW + sec * 1000,
            values=((1, 1, quality, 0, val),),
        )
        return self.send(p, NOW + sec * 1000 + delay)


def test_clock_and_future_error(client, admin_h):
    d = Device("C")
    assert d.value(0, delay=6500)
    assert d.live["clock_offset"] == -6500
    assert receiver.state(d.live, NOW + 11500) == "online"
    assert d.value(0, delay=12000, flags=1)
    assert receiver.state(d.live, NOW + 12000) == "stale"
    assert d.live["clock_offset"] == -6500
    assert not d.value(400, delay=-350000)
    assert d.beat(51000, offset=350000)
    d.r.tick(NOW + 51000)
    rows = client.get(URL + "/live", headers=admin_h).json()["sources"]
    src = next(s for s in rows if s["code"] == d.src)
    assert src["clock_offset"] == 350000 and "350000 ms" in src["error"]
    assert d.value(52)
    assert not d.live.get("clock_error")


def test_heartbeat_replay_rollback(client):
    d = Device("D")
    assert d.beat(seq=7)
    d.r.tick(NOW)
    d.r = receiver.Receiver(NOW)
    assert not d.beat(20000, seq=7)
    assert not d.beat(21000, seq=6)
    assert receiver.state(d.live, NOW + 21000) == "offline"
    assert d.beat(22000, seq=1, session=NOW + 1000)
    assert not d.beat(23000, seq=10, session=NOW - 5000)
    assert not d.beat(83000, seq=1, session=NOW + 1000)
    assert d.beat(83000, seq=11, session=NOW - 5000)
    assert not d.beat(84000, seq=7, session=NOW)
    assert d.live["last_at"] == NOW + 83000


@pytest.mark.parametrize("code,step", [("E", 2), ("F", 5), ("G", 10)])
def test_slow_sampling_and_reconnection(client, admin_h, code, step):
    d = Device(code, 2)
    assert d.beat(step=step)
    for second in range(0, 60, step):
        assert d.value(second, int(second > 0))
    last = 60 - step
    assert d.r.completeness(code, T + last, 1) == 1
    d.live["last_at"] = NOW + (last + step * 3) * 1000
    assert receiver.state(d.live, d.live["last_at"]) == "online"
    assert receiver.state(d.live, d.live["last_at"] + 1) == "stale"
    d.r.tick(NOW + 70000)
    sources = client.get(URL + "/live", headers=admin_h).json()["sources"]
    assert next(s for s in sources if s["code"] == code)["period_ms"] == step * 1000
    d.r = receiver.Receiver(NOW + 70000)
    assert d.r.completeness(code, T + 59, 1) == 1
    args = dict(points=str(d.pid), start=NOW, end=NOW + 60000)
    trend = client.get(URL + "/trend", params=args, headers=admin_h).json()
    assert trend["step"] == step and trend["series"][0]["avg"] == [0] + [1] * (60 // step - 1)
    with SessionLocal() as db:
        report = WinccReport(point_ids=[d.pid], lang="zh", name="DEMO")
        row = reports.preview(db, report, (T, T + 60, ""))["rows"][0]
        assert row["starts"] == 1 and row["completeness"] == 1
        assert row["run_hours"] == pytest.approx((60 - step) / 3600)
    assert d.value(120)
    assert d.r.completeness(code, T + 120, 1) == pytest.approx((60 // step + 1) / (120 // step + 1))
    assert d.value(3721 + step - 1)
    assert d.r.completeness(code, T + 3720 + step, 1) == 1


def test_changed_period_and_multi_point_trend(client, admin_h):
    d = Device("H", 2)
    fast = Device("I")
    assert d.beat(step=5)
    for sec in range(0, 60, 5):
        assert d.value(sec, int(sec != 55))
    assert d.beat(60000, step=10, seq=111)
    for sec in range(60, 120, 10):
        assert d.value(sec)
    d.r.tick(NOW + 140000)
    assert d.r.completeness(d.src, T + 119, 1) == 1
    # 先前分钟应按 5 秒记录末值，才能在跨分钟时统计启动。
    with SessionLocal() as db:
        rep = WinccReport(name="DEMO", lang="en", point_ids=[d.pid])
        row = reports.preview(db, rep, (T, T + 120, ""))["rows"][0]
        assert row["completeness"] == 1 and row["starts"] == 1
        assert row["run_hours"] == pytest.approx(115 / 3600)
    params = dict(points=f"{fast.pid},{d.pid}", start=NOW, end=NOW + 120000)
    for limit, wanted in [(1500, 10), (2, 60)]:
        result = client.get(URL + "/trend", params=params | {"max": limit}, headers=admin_h).json()
        assert result["step"] == wanted and len(result["series"]) == 2
    assert result["series"][1]["avg"] == pytest.approx([11 / 12, 1])
    assert client.get(URL + "/trend", params=params | {"end": NOW + 60000}, headers=admin_h).json()["step"] == 5
    # 明确走小时表路径和跨整点的两端分钟路径，不能访问 SQLAlchemy Row.t。
    with SessionLocal() as db:
        assert reports.preview(db, rep, (T - 60, T + 3660, ""))["rows"][0]["last"] == 1
    hourly = client.get(URL + "/trend", params=params | {"end": NOW + 3600000, "max": 1}, headers=admin_h).json()
    assert hourly["step"] == 3600 and hourly["series"][1]["avg"] == pytest.approx([17 / 18])


def test_latest_kind_and_keep_manual_settings(client):
    d = Device("J")
    with SessionLocal() as db:
        p = db.get(WinccPoint, d.pid)
        p.decimals, p.alias, p.unit = 4, "人工", "kg"
        db.commit()
    for kind, seq, want in [(2, 3, "bool"), (1, 2, "bool"), (1, 4, "number")]:
        d.table(kind, seq)
        with SessionLocal() as db:
            p = db.get(WinccPoint, d.pid)
            assert (p.kind, p.decimals, p.alias, p.unit) == (want, 4, "人工", "kg")


def test_alarms_debounce_recovery_retention(client):
    d = Device("K")
    d.r.limits[d.pid] = (10, 110)
    # 慢钟仍能报警。几次短暂超限和一个坏点都不能触发。
    for sec, v in enumerate([111, 109, 111, 111, 111, 111, 111, 111, 111, 111, 111, 111, 110, 109.5, 109]):
        assert d.value(sec, v, delay=8000, quality=0 if sec == 5 else 192)
    assert [(e["kind"], e["at"]) for e in d.r.events] == [("hi", NOW + 11000), ("normal", NOW + 14000)]
    for sec, v in enumerate([9] * 6 + [10.5, 11], 15):
        assert d.value(sec, v, delay=8000)
    assert [e["kind"] for e in d.r.events] == ["hi", "normal", "lo", "normal"]
    d.r.tick(NOW + 31000)
    cutoff = NOW - 365 * store.DAY * 1000
    with SessionLocal() as db:
        assert not db.scalar(select(AuditLog.id).where(AuditLog.entity == "wincc_events"))
        db.add_all(WinccEvent(source=d.src, kind="offline", at=t) for t in (cutoff - 1, cutoff))
        db.commit()
    d.r.cleanup(NOW)
    with SessionLocal() as db:
        assert list(db.scalars(select(WinccEvent.at).where(WinccEvent.source == d.src, WinccEvent.at < NOW))) == [
            cutoff
        ]


def test_screen_audit_counts(client, admin_h):
    layout = {"items": [{"id": 1, "x": 10}, {"id": 2}], "pipes": [{"id": "p", "label": "DEMO_" + "Z" * 100000}]}
    screen = client.post(URL + "/screens", headers=admin_h, json=dict(name_zh="旧", data=layout)).json()
    layout["items"] = [{"id": 1, "x": 12}, {"id": 3}]
    layout["pipes"].append({"id": "q"})
    response = client.put(
        URL + "/screens/" + str(screen["id"]),
        headers=admin_h,
        json=dict(name_zh="新", data=layout, base_version=screen["version"]),
    )
    assert response.json()["data"] == layout
    with SessionLocal() as db:
        log = db.scalar(
            select(AuditLog)
            .where(AuditLog.entity == "wincc_screen", AuditLog.action == "update")
            .order_by(AuditLog.id.desc())
        )
        assert json.loads(log.old_value) == {"name_zh": "旧"} and json.loads(log.new_value) == {"name_zh": "新"}
        assert log.extra == dict(items=dict(added=1, removed=1, changed=1), pipes=dict(added=1, removed=0, changed=0))


@pytest.mark.parametrize(
    "lang,number,on", [("zh", "1,180,000.00", "开"), ("en", "1,180,000.00", "On"), ("sr", "1.180.000,00", "Uključeno")]
)
def test_feishu_format(lang, number, on):
    line = reports._line(
        dict(name="DEMO", unit="m", kind="number", avg=1180000, min=1, max=None, last=3, completeness=1), 2, lang
    )
    assert number in line and "e+" not in line
    switch = reports._line(dict(name="DEMO", kind="bool", starts=2, run_hours=1, last=1), 0, lang)
    assert switch.endswith(on) and reports.LABELS["stats"][reports.LANGS.index(lang)] not in switch


def test_scheduled_send_only_one_audit(client, monkeypatch):
    d = Device("L")
    monkeypatch.setattr(feishu, "config", lambda db: ("DEMO", None))
    monkeypatch.setattr(feishu, "post_message", lambda *args: None)
    with SessionLocal() as db:
        r = WinccReport(
            name="DEMO", kind="daily", lang="zh", time="07:30", point_ids=[d.pid], enabled=True, feishu=True
        )
        db.add(r)
        db.commit()
        previous = db.scalar(select(func.max(AuditLog.id))) or 0
        for _ in range(2):
            reports.run_due(datetime(2026, 12, 26, 8))
        actions = list(
            db.scalars(
                select(AuditLog.action).where(
                    AuditLog.id > previous,
                    AuditLog.entity == "wincc_report",
                    AuditLog.entity_id == str(r.id),
                    AuditLog.action.in_(["feishu", "schedule"]),
                    AuditLog.user_id.is_(None),
                )
            )
        )
        assert actions == ["feishu"]
        db.delete(r)
        db.commit()


def test_firewall_retry_without_stopping_and_redacted_log(monkeypatch, caplog):
    calls = []

    def submit(fn, *args):
        calls.append(args)
        f = Future()
        if len(calls) == 1:
            f.set_exception(subprocess.CalledProcessError(3, ["DEMO_SECRET"]))
        else:
            f.set_result(None)
        return f

    monkeypatch.setattr(receiver.FIREWALL_POOL, "submit", submit)
    rules = receiver.Firewall()
    target = (5100, [IP])
    for t in (0, 5000, 180000):
        rules.sync(t, target)
    assert calls == [target]
    assert "退出码 3" in caplog.text and "DEMO_SECRET" not in caplog.text
    rules.sync(185000, target)
    assert calls == [target, target]
    assert "占用" in receiver.reason(OSError(errno.EADDRINUSE, "DEMO_SECRET"))
    assert "SECRET" not in receiver.reason(ValueError("DEMO_SECRET"))


def test_udp_buffer_during_batch(client):
    # 接收循环写库期间先不读取套接字，模拟同一秒四轮 500 点包一起到达。
    with receiver.open_socket(0) as sock, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        dest = ("127.0.0.1", sock.getsockname()[1])
        for i in range(40):
            sender.sendto(bytes([i]) * 1200, dest)
        store.history().merge({T: {100000 + i: dict.fromkeys(range(60), 1.0) for i in range(500)}})
        assert [sock.recvfrom(1200)[0][0] for _ in range(40)] == list(range(40))


def test_upgrade_installs_receiver():
    windows = Path(__file__).parents[2] / "deploy/windows"
    update = (windows / "update.ps1").read_text(encoding="utf-8-sig")
    common = (windows / "common.ps1").read_text(encoding="utf-8-sig")
    assert update.index("Invoke-Migrate") < update.index("Install-WinccService") < update.index("Start-AppServices")
    assert 'Copy-Item (Join-Path $ToolsDir "$SvcApp.exe") $exe' in common
    assert "Invoke-Native $exe @('install')" in common
    assert "if (-not $hadWincc" in update and "Invoke-WinSW $SvcWincc 'uninstall'" in update


def test_slow_clock_batches_once_per_minute(client, monkeypatch):
    d = Device("M")
    calls = []
    save = d.r.store.merge

    def merge(batches, *args):
        calls.append(batches)
        return save(batches, *args)

    monkeypatch.setattr(d.r.store, "merge", merge)
    for sec in range(60):
        assert d.value(sec, delay=120000)
        d.r.flush(NOW + 120000 + sec * 1000)
    d.r.flush(NOW + 189999)
    assert not calls
    d.r.flush(NOW + 190000)
    assert len(calls) == 1 and len(calls[0][T][d.pid]) == 60


def test_screen_data_is_checked(client, admin_h):
    """画面数值会拼进网页的 SVG：不是数字的一律拒收"""
    url = URL + "/screens"
    good = dict(
        w=1500,
        h=800,
        items=[dict(id="a", type="pump", x=1, y=2.5, w=90, h=80, label_zh="泵", bind=dict(run=1, on=0.5, inv=True))],
        pipes=[dict(id="p", pts=[[0, 0], [10.5, 0]], medium="slurry", thick=8, bind={})],
    )
    made = client.post(url, headers=admin_h, json=dict(name_zh="DEMO", data=good))
    assert made.is_success and made.json()["data"] == good
    bad = '1" onload="x'
    for data in (
        dict(good, w=bad),
        dict(good, items=[dict(good["items"][0], w=bad)]),
        dict(good, items=[dict(good["items"][0], type=bad)]),
        dict(good, items=[dict(good["items"][0], pts=[[bad, 1]])]),
        dict(good, items=[dict(good["items"][0], bind=dict(run=bad))]),
        dict(good, pipes=[dict(good["pipes"][0], pts=[[0, 0, 0]])]),
        dict(good, items={}),
    ):
        assert client.post(url, headers=admin_h, json=dict(name_zh="DEMO", data=data)).status_code == 422, data
    client.delete(url + "/" + str(made.json()["id"]), headers=admin_h)
