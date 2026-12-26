import base64
from datetime import datetime

import pytest
from sqlalchemy import select

from app import feishu, permissions, secretbox
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditLog, Role, WinccPoint, WinccReport, WinccSource
from app.wincc import reports, store
from app.wincc.receiver import millis

URL = "/api/wincc"


def test_settings_secret_and_rights(client, admin_h, leader_h):
    for _, _, _, _, perms, *_ in permissions.BUILTIN_ROLES:
        assert perms["wincc.view"] == perms["wincc.edit"] == "none"
    assert not permissions.factory_wide({"wincc.edit": "all"})
    for route in ["meta", "settings", "reports", "screens", "live", "events", "points"]:
        assert client.get(URL + "/" + route, headers=leader_h).status_code == 403
    with SessionLocal() as db:
        role = db.scalar(select(Role).where(Role.code == "leader"))
        old = role.permissions
        try:
            for permission in ("view", "edit"):
                role.permissions = old | {"wincc." + permission: "all"}
                db.commit()
                assert client.get(URL + "/meta", headers=leader_h).json()["can_edit"] == (permission == "edit")
                assert client.get(URL + "/settings", headers=leader_h).status_code == 403
                assert client.post(URL + "/sources/A/key", headers=leader_h).status_code == 403
                assert client.put(URL + "/points", json=[], headers=leader_h).status_code == (
                    200 if permission == "edit" else 403
                )
        finally:
            role.permissions = old
            db.commit()
    cfg = client.get(URL + "/settings", headers=admin_h).json()
    assert cfg["port"] == 5100 and cfg["usage"]["disk_free"] > 0
    source = dict(code="A", name="DEMO_A", enabled=True, allowed_ip="192.0.2.10")
    cfg["sources"] = [source]
    saved = client.put(URL + "/settings", headers=admin_h, json=cfg).json()
    assert saved["rev"] == cfg["rev"] + 1
    stale = client.put(URL + "/settings", headers=admin_h, json=cfg | {"sources": []})
    assert stale.status_code == 409 and stale.json()["detail"] == "wincc settings were changed by someone else"
    source["allowed_ip"] = "0.0.0.0/0"
    assert client.put(URL + "/settings", headers=admin_h, json=cfg).status_code == 422
    response = client.post(URL + "/sources/A/key", headers=admin_h)
    key = response.json()["key"]
    assert len(base64.b64decode(key)) == 32 and response.headers["cache-control"] == "no-store"
    public = client.get(URL + "/settings", headers=admin_h)
    assert key not in public.text and public.json()["sources"][0]["has_key"]
    with SessionLocal() as db:
        token = db.get(WinccSource, "A").key_enc
        assert token != key and secretbox.decrypt(token) == key
        for row in db.scalars(select(AuditLog).where(AuditLog.entity.like("wincc%"))):
            assert key not in str(vars(row)) and token not in str(vars(row))


def test_screen_conflict(client, admin_h):
    create = URL + "/screens"
    data = dict(name_zh="DEMO_测试", data={"items": [{"x": 2}]})
    assert client.post(create, headers=admin_h, json=dict(data=[])).status_code == 422
    assert client.post(create, headers=admin_h, json=dict(data={"x": "a" * (1024**2)})).status_code == 422
    row = client.post(create, headers=admin_h, json=data).json()
    url = create + "/" + str(row["id"])
    patch = dict(base_version=row["version"], data={"x": 3})
    assert client.put(url, headers=admin_h, json=patch).json()["version"] == row["version"] + 1
    dup = client.put(url, headers=admin_h, json=patch)
    assert dup.status_code == 409 and dup.json()["detail"] == "wincc screen was changed by someone else"
    assert client.delete(url, headers=admin_h).is_success


def test_export_trend_and_points(client, admin_h):
    with SessionLocal() as db:
        point = WinccPoint(source="B", item_id="DEMO_TEMP", kind="number")
        db.add(point)
        db.commit()
        pid = point.id
    arr = client.put(
        URL + "/points", headers=admin_h, json=[{"id": pid, "alias": "  =1+1", "unit": "@x", "hi": 30}]
    ).json()
    assert arr[0]["hi"] == 30 and arr[0]["item_id"] == "DEMO_TEMP"
    now = store.minute_of(millis() // 1000) - 120
    store.history().merge({now: {pid: {0: 0.0, 2: 42.0}}})
    args = dict(points=str(pid), start=now * 1000, end=(now + 4) * 1000)
    assert client.get(URL + "/trend", headers=admin_h, params=args).json()["series"][0]["avg"] == [0, None, 42, None]
    assert client.get(URL + "/trend", headers=admin_h, params=args | {"points": "1,2,3,4,5,6,7,8,9"}).status_code == 422
    csv = client.get(URL + "/export.csv", headers=admin_h, params=args | dict(step=1))
    local = datetime.fromtimestamp(now, get_settings().tz).isoformat(sep=" ", timespec="seconds")
    assert csv.text.splitlines()[1].startswith(f"{local},{now * 1000},")
    assert csv.content.startswith(b"\xef\xbb\xbflocal_time,utc_ms,") and "'  =1+1" in csv.text and "'@x" in csv.text


@pytest.mark.parametrize("month,day,hours", [(3, 29, 7), (10, 25, 9)])
def test_shift_dst_and_starts(client, month, day, hours):
    now = datetime(2026, month, day, 7, 1)
    with SessionLocal() as db:
        point = WinccPoint(source="B", item_id=f"DEMO_PUMP_{month}", kind="bool")
        db.add(point)
        db.commit()
        pid = point.id
        r = WinccReport(kind="shift", lang="zh", name="DEMO_班报", point_ids=[pid])
        a, b, label = reports.period(db, r, now)
        assert str(now.date()) in label and "夜班" in label and b - a == hours * 3600
        store.history().merge(
            {
                a - 60: {pid: {59: 0.0}},
                a: {pid: {0: 1.0, 1: None, 59: 0.0}},
                a + 60: {pid: {0: 1.0, 1: 1.0}},
                b: {pid: {0: 1.0}},
            }
        )
        row = reports.preview(db, r, (a, b, label))["rows"][0]
        assert row["completeness"] == pytest.approx(5 / (hours * 3600))
        assert row["starts"] == 2 and row["run_hours"] == pytest.approx(3 / 3600)
        for kind in ("daily", "weekly", "monthly"):
            r.kind = kind
            r.time = "07:30"
            start, end, _ = reports.period(db, r, datetime(2026, month, day, 23, 1))
            assert start < end and end <= b + 16 * 3600


def test_feishu_failure_once(client, admin_h, monkeypatch):
    with SessionLocal() as db:
        point = WinccPoint(source="B", item_id="DEMO_REPORT", kind="number")
        db.add(point)
        db.commit()
    url = URL + "/reports"
    report = dict(name="DEMO_报表", kind="daily", point_ids=[point.id], enabled=True, feishu=True)
    previous = client.get(url, headers=admin_h).json()
    current = client.put(url, headers=admin_h, json=previous | {"items": [report]}).json()
    assert current["rev"] == previous["rev"] + 1
    stale = client.put(url, headers=admin_h, json=previous)
    assert stale.status_code == 409 and stale.json()["detail"] == "wincc reports were changed by someone else"
    assert client.get(url, headers=admin_h).json() == current
    saved = current["items"][0]
    item = url + "/" + str(saved["id"])
    assert client.get(item + "/preview", headers=admin_h).json()["rows"][0]["avg"] is None
    monkeypatch.setattr(feishu, "config", lambda db: (None, None))
    resp = client.post(item + "/send", headers=admin_h)
    assert resp.status_code == 400 and resp.json()["detail"] == "feishu is not configured"
    calls = []

    def fail(*args):
        calls.append(1)
        raise feishu.FeishuError("DEMO_SECRET")

    monkeypatch.setattr(feishu, "config", lambda db: ("DEMO_HOOK", None))
    monkeypatch.setattr(feishu, "post_message", fail)
    resp = client.post(item + "/send", headers=admin_h)
    assert resp.status_code == 502 and "DEMO_SECRET" not in resp.text
    reports.run_due(datetime(2026, 12, 26, 8))
    reports.run_due(datetime(2026, 12, 26, 9))
    assert len(calls) == 2
    monkeypatch.setattr(feishu, "post_message", lambda *args: None)
    assert client.post(item + "/send", headers=admin_h).json() == {"ok": True}
    cleared = client.put(url, headers=admin_h, json=current | {"items": []}).json()
    assert cleared == {"rev": current["rev"] + 1, "items": []}
