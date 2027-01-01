"""同一台共用设备在两个厂可以有不同的测点、快照和停机记录。"""

from zipfile import ZipFile

from sqlalchemy import select

from app import fault_snapshots as fs
from app.db import SessionLocal
from app.models import EquipmentPoint, FaultSnapshot, WinccAnomaly, WinccPoint, utcnow
from app.wincc import anomalies
from .test_account_limits import ok
from .test_company_2b import equipment
from .test_company_3c_wincc import API, pair
from .test_plant_scope import denied, factory, task

BULK = "/api/equipment-points"
SNAPS = "/api/fault-snapshots"


def test_equipment_points_and_bulk(client, pair):
    a, b, h = pair
    for u in (a, b):
        u.eid = equipment(client, u)["id"]
        u.url = f"/api/equipment/{u.eid}/wincc-points"
    local = ok(client.get(a.url, headers=h))
    assert [p["id"] for p in local["items"]] == [a.pid]
    denied(client.get(b.url, headers=h))
    denied(client.get(b.url, headers=a.h))
    base = dict(rev=local["rev"], items=[dict(point_id=a.pid)])
    denied(client.put(b.url, headers=h, params=a.q, json=base))
    assert client.put(a.url, headers=h, json=base).status_code == 409
    bad = base | dict(items=[dict(point_id=i) for i in (a.pid, b.pid)])
    res = client.put(a.url, headers=h, params=a.q, json=bad)
    assert res.status_code == 400 and res.json()["detail"] == "unknown wincc point"
    result = ok(client.get(BULK + "/groups", headers=h))
    assert [e["id"] for e in result["equipment"]] == [a.eid]
    assert {p["id"] for g in result["groups"] for p in g["points"]} == {a.pid}
    denied(client.get(BULK + "/groups", headers=h, params=b.q))

    def bulk(*items):
        return client.post(BULK + "/bulk", headers=h, params=a.q, json=dict(items=[
            dict(equipment_id=eid, points=[dict(point_id=pid)]) for eid, pid in items]))

    denied(bulk((a.eid, a.pid), (b.eid, b.pid)))
    assert bulk((a.eid, b.pid)).status_code == 400
    assert ok(bulk((a.eid, a.pid))) == {"added": 1, "skipped": 0}
    linked = ok(client.get(a.url, headers=h))
    assert linked["items"][0]["linked"]
    assert not ok(client.get(b.url, headers=b.h))["items"][0]["linked"]
    ok(client.put(a.url, headers=h, params=a.q, json=dict(rev=linked["rev"], items=[])))


def test_shared_device_curves_and_replacement(client, pair, tmp_path, monkeypatch):
    a, b, h = pair
    monkeypatch.setattr(fs.storage_service, "upload_root", lambda: tmp_path)
    monkeypatch.setattr(fs, "_task_cursor", None)
    queued = []
    monkeypatch.setattr(fs, "enqueue", lambda ident, rev: queued.append(ident))
    eid = equipment(client, a, company_shared=True)["id"]
    url = f"/api/equipment/{eid}/wincc-points"
    for u in (a, b):
        head = ok(client.get(url, headers=u.h))
        assert [i["id"] for i in head["items"]] == [u.pid]
        ok(client.put(url, headers=u.h, params=u.q, json=dict(rev=head["rev"], items=[dict(point_id=u.pid)])))
        u.tid = ok(client.post("/api/tasks", headers=u.h, json=task(
            u.team, kind="fault", status="done", equipment_id=eid)))["id"]
    with SessionLocal.begin() as db:
        fs._discover(db, utcnow())
        db.flush()
        for u in (a, b):
            row = db.scalars(select(FaultSnapshot).filter_by(root_task_id=u.tid)).one()
            assert [p["id"] for p in row.points] == [u.pid]
            u.sid = row.id
            u.at = fs.ms(row.fault_at)
            row.path = f"wincc_snapshots/{row.id}.bin"
            path = fs.file_path(row.path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with ZipFile(path, "w") as archive:
                archive.comment = fs.VERSION
                archive.writestr(f"{u.pid}/sec", fs.FORMATS["sec"].pack(u.at - 1000, 12.0))
    items = ok(client.get(SNAPS, headers=h, params=dict(equipment_id=eid)))["items"]
    assert [r["id"] for r in items] == [a.sid] and items[0]["can_edit"]
    assert ok(client.get(SNAPS, headers=h, params=dict(task_id=b.tid))) == {"items": []}
    for u in (a, b):
        u.url = f"{SNAPS}/{u.sid}"
        u.data = dict(precision="sec", start=u.at - 1000, end=u.at)
        series = ok(client.get(u.url + "/data", headers=u.h, params=u.data))["series"]
        assert series[0]["id"] == u.pid and series[0]["avg"] == [12.0]
    denied(client.get(b.url + "/data", headers=h, params=b.data))
    denied(client.get(b.url + "/data", headers=a.h, params=b.data))
    denied(client.post(b.url + "/recapture", headers=h, params=a.q, json=dict(rev=1)))
    denied(client.put(b.url, headers=h, params=a.q, json=dict(rev=1, fault_at=b.at)))
    assert not queued
    assert [r["id"] for r in ok(client.post(a.url + "/recapture", headers=h, params=a.q, json=dict(rev=1)))["points"]] == [a.pid]
    assert queued == [a.sid]
    local = ok(client.get(url, headers=h))
    ok(client.put(url, headers=h, params=a.q, json=dict(rev=local["rev"], items=[])))
    assert ok(client.get(url, headers=b.h))["items"][0]["linked"]
    # 留存文件即使已解绑也能读。旧记录若夹了别厂的来源，整份不显示、不读文件也不补抓。
    ok(client.get(a.url + "/data", headers=h, params=a.data))
    with SessionLocal.begin() as db:
        row = db.get(FaultSnapshot, a.sid)
        row.points = row.points + db.get(FaultSnapshot, b.sid).points
    assert not ok(client.get(SNAPS, headers=h, params=dict(task_id=a.tid)))["items"]
    denied(client.get(a.url + "/data", headers=h, params=a.data))
    denied(client.post(a.url + "/recapture", headers=h, params=a.q, json=dict(rev=2)))


def test_anomalies_follow_source_even_for_shared_equipment(client, pair):
    a, b, h = pair
    eid = equipment(client, b, company_shared=True)["id"]
    with SessionLocal.begin() as db:
        for u, hour in ((a, 3600), (b, 7200)):
            db.get(WinccPoint, u.pid).kind = "bool"
            db.add(EquipmentPoint(equipment_id=eid, point_id=u.pid, role="run"))
            anomalies._record(db, eid, None, "stop", hour, plant_id=u.plant)
            db.flush()
        for u in (a, b):
            u.aid = db.scalars(select(WinccAnomaly.id).filter_by(plant_id=u.plant, equipment_id=eid)).one()
            assert [p.id for p in anomalies._devices(db, u.plant)[eid][0]] == [u.pid]
    path = API + "/anomalies"
    data = ok(client.get(path, headers=h))
    assert [e["equipment_id"] for e in data["equipment"]] == [eid]
    assert [r["id"] for r in data["items"]] == [a.aid]
    denied(client.get(path, headers=h, params=b.q))
    denied(client.post(f"{path}/{b.aid}", headers=h, params=a.q, json={"verdict": "real"}))
    ok(client.post(f"{path}/{a.aid}", headers=h, params=a.q, json={"verdict": "real"}))
    assert ok(client.get(path, headers=b.h))["items"][0]["verdict"] == ""
