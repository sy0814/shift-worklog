"""WinCC 的列表、整批保存和单条链接都以同一个厂为界。仅用虚构测点。"""
from base64 import b64encode
from datetime import datetime

import pytest
from sqlalchemy import select

from app import secretbox, translation_service, translations
from app.db import SessionLocal
from app.models import (
    AuditLog, Plant, WinccAlarm, WinccAlarmLog, WinccEvent, WinccPoint, WinccReport, WinccScreen, WinccSource,
)
from app.wincc import ai, reports, store
from app.wincc.receiver import millis, source_version
from .test_account_limits import custom, ok
from .test_plant_scope import at, denied, factory, person
from .test_wincc_hourly import _panel
from .test_wincc_parts import item

API = "/api/wincc"


def reading(unit, code):
    unit.code = code
    unit.q = {"plant_id": unit.plant}
    with SessionLocal.begin() as db:
        source = WinccSource(code=code, name="Demo " + code, enabled=True, plant_id=unit.plant,
                             allowed_ip="192.0.2.1", key_enc=secretbox.encrypt(b64encode(b"D" * 32).decode()))
        point = WinccPoint(source=code, item_id="Demo_" + code, kind="number", name_en="Pump " + code, unit="A")
        db.add_all([source, point])
        db.flush()
        unit.pid = point.id
        content = dict(source=code, at=900, text="Alarm " + code, sev=1, acked=False, src="", cond="", cls="", typ="", area="")
        db.add(WinccAlarm(**content, key="a" * 16, since=900, started=900, packet_order=bytes(16),
                          version=source_version(source)))
        db.add(WinccAlarmLog(**content, kind="in", eid="a" * 16))
        db.add(WinccEvent(source=code, at=900, kind="hi", point_id=point.id, value=21))


@pytest.fixture
def pair(factory, monkeypatch):
    a, _, b, manager, _ = factory
    reading(a, "X")
    reading(b, "Y")
    now = millis()
    raw = {u.code: dict(last_at=now, sample_at=now, values={str(u.pid): [u.pid, 192, now]},
                        alarms={str(u.pid): "hi"}) for u in (a, b)}
    monkeypatch.setattr(store.history(), "live", lambda: raw)
    monkeypatch.setattr(translation_service, "enqueue_translations", lambda: None)
    return a, b, manager.h


def test_old_single_plant_requests_ignore_stale_department(client, admin_h, rollback_case):
    h = admin_h | {"X-Department": "999999"}
    with SessionLocal() as db:
        pid = db.scalar(select(Plant.id).where(Plant.code == "concentrator"))
    assert ok(client.get(API + "/meta", headers=h))["plant_id"] == pid
    ok(client.put(API + "/settings", headers=h, json=dict(rev=0, sources=[dict(code="A", name="Demo")])))
    with SessionLocal.begin() as db:
        p = WinccPoint(source="A", item_id="Old", kind="number")
        db.add(p)
    ok(client.put(API + "/points", headers=h, json=[dict(id=p.id, unit="A")]))
    old = ok(client.post(API + "/screens", headers=h, json=dict(data={"items": [{"wait": {"run": ["Z", "old"]}}]})))
    assert ok(client.get(API + "/screens", headers=h))[0] == old
    ok(client.put(API + "/reports", headers=h, json=dict(rev=0, items=[dict(name="Old", kind="daily", point_ids=[p.id])])))
    ok(client.post("/api/transfers", headers=h, json=dict(kind="wincc_points")))


def test_points_history_alarm_diagnostics_and_export(client, admin_h, pair, monkeypatch):
    a, b, h = pair
    for path in ("/meta", "/points", "/live", "/events", "/faults", "/faults/history", "/trend-groups", "/view",
                 "/screens", "/texts", "/reports", "/reports/belts", "/parts"):
        denied(client.get(API + path, headers=h, params=b.q))
        assert client.get(API + path, headers=admin_h).status_code == 409
    assert client.put(API + "/points", headers=at(h, a), json=[dict(id=a.pid, unit="W")]).status_code == 409
    assert client.get(API + "/points", params=a.q, headers=b.h).status_code == 409
    assert client.get(API + "/points", headers=at(h, b)).status_code == 409
    assert ok(client.get(API + "/meta", headers=h))["sources"] == [dict(code="X", name="Demo X")]
    assert [r["id"] for r in ok(client.get(API + "/points", headers=h))] == [a.pid]
    stale = store.history().live()["X"]
    stale["values"][str(b.pid)] = [23, 192, millis()]
    stale["alarms"][str(b.pid)] = "hi"
    live = ok(client.get(API + "/live", headers=h))
    assert list(live["values"]) == list(live["alarms"]) == [str(a.pid)]
    assert live["faults"]["total"] == 1 and live["faults"]["latest"]["source"] == "X"
    with SessionLocal.begin() as db:
        db.add(WinccEvent(source="X", at=901, kind="hi", point_id=b.pid))
    assert [r["point_id"] for r in ok(client.get(API + "/events", headers=h))] == [a.pid]
    for url in ("/faults", "/faults/history"):
        assert [r["text"] for r in ok(client.get(API + url, headers=h))["items"]] == ["Alarm X"]
    for query in ({"source": "Y"}, {"q": "alarm y"}):
        assert not ok(client.get(API + "/faults/history", headers=h, params=query))["items"]
    diag = API + "/sources/diagnostics"
    denied(client.get(diag, headers=h, params=a.q))
    assert [r["code"] for r in ok(client.get(diag, headers=a.h))] == ["X"]

    for path, verb in (("/points", "put"), ("/points/import", "post")):
        batch = [dict(id=u.pid, unit="W") for u in (a, b)]
        data = batch if verb == "put" else dict(items=batch)
        denied(client.request(verb, API + path, headers=h, params=a.q, json=data))
        assert ok(client.get(API + "/points", headers=h))[0]["unit"] == "A"
        assert client.request(verb, API + path, headers=h, params=b.q, json=data).status_code == 403
    ok(client.post(API + "/points/import", headers=h, params=a.q, json=dict(items=[dict(id=a.pid, unit="W")])))
    assert ok(client.get(API + "/points", headers=b.h))[0]["unit"] == "A"
    assert client.put(API + "/points", headers=h, params=a.q, json=[dict(id=a.pid, plant_id=b.plant)]).status_code == 409
    denied(client.put(API + "/points", headers=h, params=a.q, json=[dict(id=a.pid, source=b.code, unit="V")]))

    def trend(ids, *args):
        assert ids == [a.pid]
        return {"series": [dict(id=a.pid, t=[1000], avg=[2], min=[1], max=[3])]}

    monkeypatch.setattr(store.history(), "trend", trend)
    q = dict(start=1000, end=61000, step=60)
    for url in ("/trend", "/export.csv"):
        denied(client.get(API + url, headers=h, params=q | {"points": f"{a.pid},{b.pid}"}))
        result = client.get(API + url, headers=h, params=q | {"points": a.pid})
        assert result.status_code == 200
        if url.endswith("csv"):
            assert "Demo_X" in result.text and "Demo_Y" not in result.text
    for kind in ("wincc_points", "wincc_html", "wincc_checks", "wincc_import", "wincc_backup"):
        ok(client.post("/api/transfers", headers=h, json=a.q | {"kind": kind}))
        denied(client.post("/api/transfers", headers=h, json=b.q | {"kind": kind}))
    denied(client.get("/api/audit?entity=wincc_point", headers=h))


def test_point_import_does_not_fill_other_plant(client, pair):
    a, b, h = pair
    with SessionLocal.begin() as db:
        translations.remember(db, "示范泵", dict(zh="示范泵", sr="Probna pumpa", en="Demo pump"))
        p = db.get(WinccPoint, b.pid)
        p.name_zh = p.name_sr = p.name_en = "示范泵"
    ok(client.post(API + "/points/import", headers=h, params=a.q, json=dict(items=[dict(id=a.pid, text="示范泵")])))
    with SessionLocal() as db:
        assert db.get(WinccPoint, a.pid).name_en == "Demo pump"
        assert db.get(WinccPoint, b.pid).name_en == "示范泵"


def test_curves_and_scoped_edit_permission(client, admin_h, pair):
    a, b, _ = pair
    role = custom(client, admin_h, **{"wincc.view": "all", "wincc.edit": "plant", "wincc.export": "plant", "wincc.import": "plant"})
    h = person(a.team, role).h
    meta = ok(client.get(API + "/meta", headers=h, params=b.q))
    assert not (meta["can_edit"] or meta["can_export"] or meta["can_import"])
    denied(client.put(API + "/points", headers=h, params=b.q, json=[dict(id=b.pid, unit="V")]))
    denied(client.post("/api/transfers", headers=h, params=b.q, json=dict(kind="wincc_points")))
    path = API + "/trend-groups"
    for u in (a, b):
        data = dict(point_ids=[u.pid], span=3600)
        u.group = ok(client.post(path, headers=h, params=u.q, json=data | dict(name="Demo")))
        ok(client.put(path + "/last", headers=h, params=u.q, json=data))
    assert ok(client.get(path, headers=h, params=a.q)) == dict(groups=[a.group], last=dict(point_ids=[a.pid], span=3600))
    url = path + "/" + str(b.group["id"])
    denied(client.put(url, headers=h, params=a.q, json=dict(name="Renamed")))
    denied(client.delete(url, headers=h, params=a.q))
    denied(client.put(path + "/last", headers=h, params=a.q, json=data))
    denied(client.post(path, headers=h, params=a.q, json=data | dict(name="Other")))
    assert ok(client.get(path, headers=h, params=b.q))["groups"] == [b.group]


def test_screens_links_parts_text_and_views(client, pair):
    a, b, h = pair
    path = API + "/screens"
    part = ok(client.post(API + "/parts", headers=h, params=a.q, json=item()))
    for u, name in ((a, "模拟甲"), (b, "模拟乙")):
        shape = dict(id="pump", type="part_" + part["uid"], bind={"run": u.pid})
        u.body = dict(name_zh=name, data=dict(items=[shape]), html="<p>" + name + "</p>")
        u.screen = ok(client.post(path, headers=u.h, params=u.q, json=u.body))
        u.sid = u.screen["id"]
        u.url = f"{path}/{u.sid}"
        u.check = dict(version=u.screen["version"], item_id="pump", result="ok", note=name)
        ok(client.put(u.url + "/checks", headers=u.h, params=u.q, json=u.check))
        u.view = ok(client.put(API + "/views", headers=u.h, params=u.q,
                               json=dict(rev=0, items={str(u.shop): {"screens": [u.sid]}})))
    assert ok(client.get(path, headers=h)) == [a.screen]
    assert ok(client.get(a.url + "/html", headers=h))["html"] == a.body["html"]
    assert [r["note"] for r in ok(client.get(path + "/checks", headers=h))] == ["模拟甲"]
    denied(client.get(b.url + "/html", headers=h))
    denied(client.put(b.url + "/checks", headers=h, params=a.q, json=b.check))
    denied(client.delete(b.url, headers=h, params=a.q))
    update = a.body | {"base_version": a.screen["version"]}
    denied(client.put(b.url, headers=h, params=a.q, json=update))
    assert client.put(path + "/order", headers=h, params=a.q, json={"ids": [a.sid, b.sid]}).status_code == 409
    ok(client.put(path + "/order", headers=h, params=a.q, json={"ids": [a.sid]}))
    assert ok(client.get(path, headers=b.h)) == [b.screen]
    parts = ok(client.get(API + "/parts", headers=h))
    assert next(x for x in parts if x["uid"] == part["uid"])["used"] == 1
    assert ok(client.get(API + "/view", headers=h))["settings"]["screens"] == [a.sid]
    assert ok(client.get(API + "/views", headers=h)) == a.view
    for key, sid in [(b.shop, a.sid), (a.shop, b.sid)]:
        bad = dict(rev=a.view["rev"], items={str(key): {"screens": [sid]}})
        assert client.put(API + "/views", headers=h, params=a.q, json=bad).status_code in (404, 422)
    assert ok(client.get(API + "/views", headers=b.h)) == b.view
    for entry in ({"bind": {"value": b.pid}}, {"vars": [{"id": "v", "point": b.pid}]},
                  {"wait": {"run": ["Y", "Demo_Y"]}}, {"vars": [{"id": "v", "wait": ["Y", "Future"]}]}):
        data = {"items": [entry | {"type": "part_" + part["uid"]}]}
        denied(client.put(a.url, headers=h, params=a.q, json=update | {"data": data}))
        denied(client.post(path, headers=h, params=a.q, json={"data": {"pipes": [entry]}}))
    for dry in (True, False):
        def send(**changes):
            imp = a.body | dict(tags={str(a.pid): ["X", "Demo_X"]}) | changes
            return client.post(path + "/import", headers=h, params=a.q, json=dict(dry_run=dry, items=[imp]))

        denied(send(target_id=b.sid, base_version=b.screen["version"]))
        denied(send(tags={str(a.pid): ["Y", "Demo_Y"]}))
        assert ok(send())["results"][0]["bound"] == 1
    tx = API + "/texts"
    texts = ok(client.get(tx, headers=h))["items"]
    assert {t["text"] for t in texts} == {"模拟甲"}
    foreign = ok(client.get(tx, headers=b.h))["items"][0]
    denied(client.put(f"{tx}/{foreign['id']}", headers=h, params=a.q, json=dict(zh="泵", sr="Pumpa", en="Pump")))


def test_shared_part_versions_do_not_list_other_plant_staff(client, admin_h, pair):
    a, b, h = pair
    role = custom(client, admin_h, **{"wincc.edit": "plant"})
    other = person(b.team, role)
    part = ok(client.post(API + "/parts", headers=other.h, json=item() | b.q))
    path = API + "/parts/" + part["uid"]
    ok(client.put(path, headers=h, params=a.q, json=item(active=True, base_version=part["version"], name_en="Pump")))
    for headers, visible in [(h, [True, False]), (other.h, [False, True]), (admin_h, [True, True])]:
        rows = ok(client.get(path + "/versions", headers=headers, params=a.q if headers == admin_h else None))
        assert [bool(r["by"]) for r in rows] == visible


def test_hourly_panel_checks_total_and_weight(client, pair):
    a, b, h = pair
    for u in (a, b):
        data = _panel().data
        for shape in data["items"]:
            if "bind" in shape:
                shape["bind"]["value"] = u.pid
        body = dict(name_en="Belt " + u.code, data=data)
        u.sid = ok(client.post(API + "/screens", headers=u.h, params=u.q, json=body))["id"]
    belts = API + "/reports/belts"
    assert [x["id"] for x in ok(client.get(belts, headers=h))] == [a.sid]
    data["items"][2]["bind"]["value"] = a.pid  # 乙厂的重量点 + 甲厂的累计点
    denied(client.post(API + "/screens", headers=b.h, params=b.q, json=body))
    with SessionLocal.begin() as db:
        db.get(WinccScreen, b.sid).data = data  # 模拟旧版留下的混合记录
    assert ok(client.get(belts, headers=b.h)) == []
    assert [x["id"] for x in ok(client.get(belts, headers=h))] == [a.sid]


def test_report_replacement_and_shift_time(client, pair):
    a, b, h = pair
    path = API + "/reports"
    for u, hour in ((a, 6), (b, 8)):
        ok(client.put("/api/shifts/config", headers=u.h, params=u.q, json=dict(
            day_start=f"0{hour}:00", middle_start=f"{hour+8}:00", night_start=f"{hour+15}:00")))
        entry = dict(name="Pump " + u.code, kind="shift", point_ids=[u.pid], lang="en")
        u.report = ok(client.put(path, headers=u.h, params=u.q, json=dict(rev=0, items=[entry])))
        u.rid = u.report["items"][0]["id"]
    assert ok(client.get(path, headers=h)) == a.report
    for suffix, method in (("preview", "GET"), ("send", "POST"), ("ai", "POST")):
        denied(client.request(method, f"{path}/{b.rid}/{suffix}", headers=h, params=a.q))
    with SessionLocal.begin() as db:
        now = datetime(2030, 5, 2, 7, 30)
        for u, start, end in ((a, 21, 6), (b, 16, 23)):
            r = db.get(WinccReport, u.rid)
            window = reports.period(db, r, now)
            assert window[:2] == (reports._epoch(datetime(2030, 5, 1, start)),
                                  reports._epoch(datetime(2030, 5, 2 if u is a else 1, end)))
            db.add(WinccEvent(source=u.code, at=window[0] * 1000, kind="hi", point_id=u.pid))
            db.flush()
            body = reports.preview(db, r, window)
            assert [row["point_id"] for row in body["rows"]] == [u.pid]
            for row in body["rows"]:
                row["analysis_allowed"] = True
            content, _ = ai.payload(db, r, body, {"rows": []})
            assert content["points"][0]["times_over_limit"] == 1
    local = a.report["items"][0]
    for bad in (local | {"id": b.rid}, local | {"point_ids": [b.pid]}):
        res = client.put(path, headers=h, params=a.q, json=dict(rev=1, items=[bad]))
        assert res.status_code in (404, 422) and "Pump Y" not in res.text
    assert client.put(path, headers=h, params=a.q, json=b.q | dict(rev=1, items=[])).status_code == 409
    ok(client.put(path, headers=h, params=a.q, json=dict(rev=1, items=[])))
    assert ok(client.get(path, headers=b.h)) == b.report
    assert not ok(client.get(path, headers=h))["items"]
    with SessionLocal() as db:
        changes = db.scalars(select(AuditLog).filter_by(entity="wincc_report", action="delete")).all()
        assert changes and all(str(x.entity_id) != str(b.rid) for x in changes)
