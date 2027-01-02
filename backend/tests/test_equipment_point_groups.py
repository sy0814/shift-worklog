import json
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

import pytest
from sqlalchemy import select

from app import permissions
from app.db import SessionLocal, begin_sqlite_write
from app.equipment_point_groups import build_groups, initials, parse_name, quantity, split
from app.models import (
    AppSetting, AuditLog, Department, Equipment, EquipmentPart, EquipmentPoint, Plant, PlantSetting,
    Role, User, WinccPoint, WinccScreen, WinccSource,
)
from app.routers.equipment_point_groups import ABBR
from app.wincc import output, store
from .test_equipment_points import _commit_during_request

URL = "/api/equipment-points"


@pytest.mark.parametrize("tag,prefix,suffix", [
    ("QTK-ZJB9_Status_word", "QTK-ZJB9", "Status_word"),
    ("QTK-ZJB-09_YX", "QTK-ZJB-09", "YX"),
    ("QTK-ZJB_09_GZ", "QTK-ZJB_09", "GZ"),
    ("WTK-88SB_03_dlxs", "WTK-88SB_03", "dlxs"),
    ("QTK-12SB3_dlxs", "QTK-12SB3", "dlxs"),
    ("FIT-9001-N-ACC_1", "FIT-9001", "N-ACC_1"),
    ("fit_9001a-N-AIS", "fit_9001a", "N-AIS"),
    ("LIT901.PV", "LIT901", "PV"),
    ("DEMO_泵_09.run", "DEMO_泵_09", "run"),
    ("DEMO_A12B3_2_RUN", "DEMO_A12B3", "2_RUN"),
    ("DEMO_X99-AI.fault", "DEMO_X99-AI", "fault"),
    ("DEMO_RUN", "DEMO_RUN", ""),
])
def test_split(tag, prefix, suffix):
    assert split(tag) == (prefix, suffix)


@pytest.mark.parametrize("prefix,suffix,text,unit,want", [
    ("QTK-12SB3", "dlxs", "", "", "current"),
    ("QTK-ZJB9", "STATUS_word", "运行", "", "status"),
    ("QTK-ZJB9", "plfk", "", "", "speed"),
    ("QTK-ZJB9", "电流显示", "", "", "current"),
    ("QTK-ZJB9", "XDLXS", "", "", "other"),
    ("QTK-ZJB9", "truncated", "", "", "other"),
    ("QTK-ZJB9", "YX", "", "", "run"),
    ("DEMO_RUN", "", "", "", "run"),
    ("QTK-ZJB9", "gz", "", "", "fault"),
    ("QTK-ZJB9", "", "DEMO 电流显示", "", "current"),
    ("FIT-9001", "N-ACC_1", "流量", "", "total"),
    ("FIT-9001", "N-AIS", "", "", "instant"),
    ("FIT-9001", "N-ACCX", "", "", "flow"),
    ("LIT-902", "AIS", "", "", "level"),
    ("PIT-903", "", "", "", "pressure"),
    ("TIT-904", "", "", "", "temperature"),
    ("DEMO9", "VIB", "", "", "vibration"),
    ("DEMO9", "", "", "kW", "power"),
])
def test_quantity(prefix, suffix, text, unit, want):
    assert quantity([text], suffix, prefix, unit, "bool") == want


@pytest.mark.parametrize("name", ["5#渣浆泵", "5号渣浆泵", "渣浆泵5", "渣浆泵5#", " 05 ＃ 渣浆泵 "])
def test_name(name):
    types, number = parse_name(name)
    assert number == "5" and "ZJB" in types
    assert {"ZXB", "CXB"} <= parse_name("重型泵5")[0]
    assert 1 < len(initials("重" * 100)) <= 64


def _device(i, name="9#渣浆泵", area="前脱矿", **attrs):
    return dict(id=i, code=f"DEMO-{i}", name={"zh": name}, area={"zh": area},
                plant_id=1, company_shared=False) | attrs


def _point(i, tag="QTK-ZJB9_YX", text="", **attrs):
    return dict(id=i, item_id=tag, source="Y", source_name="DEMO", alias="", name={"zh": text},
                kind="bool", unit="", plant_id=1, linked=[], hidden_links=0) | attrs


def test_grouping_roles_and_evidence():
    equipment = [_device(1), _device(2, "19#渣浆泵"), _device(3, plant_id=2)]
    points = [_point(1, "qtk-ZJB9_status_word", "运行"), _point(2, "QTK-ZJB9_GZ", "9#渣浆泵故障"),
              _point(3, "QTK-ZJB9_YX", kind="number"), _point(4, source="Z", plant_id=2)]
    a, b = build_groups(equipment, points)
    assert a["key"] != b["key"] and a["prefix"] == "qtk-ZJB9"
    assert a["best"] == 1 and b["best"] == 3
    assert a["candidates"] == [dict(equipment_id=1, why=["abbr", "comment"])]
    assert [p["role"] for p in a["points"]] == ["other", "fault", "other"]
    assert b["points"][0]["role"] == "run"


def test_serial_ambiguity_and_area():
    # 即使备注、画面和编号都指向另一序号，也不推荐。
    wrong = _device(1, "19号渣浆泵", code="ZJB9")
    group, = build_groups([wrong], [_point(1, text="19号渣浆泵")], screens={1: ["ZJB9"]})
    assert group["best"] is None and group["candidates"] == []
    group, = build_groups([_device(i) for i in range(12)], [_point(1)])
    assert len(group["candidates"]) == 8 and group["best"] is None
    group, = build_groups([_device(1), _device(2)], [_point(1, linked=[2])])
    assert group["best"] == 2 and group["candidates"][0]["why"] == ["linked", "abbr"]
    for area, code, best in [("", "DEMO-3", None), ("前脱矿", "DEMO-3", None),
                             ("前脱矿", "DEMO-12", None), ("", "QTK-12", None),
                             ("前脱矿车间 12", "DEMO-3", 1)]:
        group, = build_groups([_device(1, "3号水泵", area, code=code)], [_point(1, "QTK-12SB3_dlxs")])
        assert group["candidates"][0]["equipment_id"] == 1 and group["best"] == best
    group, = build_groups([_device(1)], [_point(1, "QTK-ZJB9_12_RUN")])
    assert group["candidates"] and group["best"] is None


def test_code_boundaries_and_comment():
    e = _device(1, "泵", code="DEMO-9")
    for tag in ("DEMO_90_RUN", "DEMO_9A_RUN", "DEMO_9_2_RUN"):
        group, = build_groups([e], [_point(1, tag, "泵")])
        assert not group["candidates"]
    group, = build_groups([e], [_point(1, "DEMO_009_RUN", "DEMO-9 运行")])
    assert group["best"] == 1 and group["candidates"][0]["why"] == ["code", "comment"]
    group, = build_groups([_device(1)], [_point(1, "DEMO_OTHER", "19#渣浆泵")])
    assert not group["candidates"]


def test_custom_names_and_areas():
    equipment = [_device(1, "示范泵9", "示范区")]
    items = [dict(abbr="SF", name="示范"), dict(abbr="DEMO", name="示范区"), dict(abbr="DP1", name="示范泵")]
    group, = build_groups(equipment, [_point(1, "DEMO-DP19_YX")], items)
    assert group["best"] == 1 and group["candidates"] == [dict(equipment_id=1, why=["abbr"])]
    group, = build_groups(equipment, [_point(1, "DEMO-SFB9_YX")], items)
    assert not group["candidates"]
    group, = build_groups([_device(1), _device(2, "示范泵9")], [_point(1)], [dict(abbr="zjb", name="示范泵")])
    assert group["best"] == 2 and len(group["candidates"]) == 1


@pytest.mark.parametrize("fmt", ["{}#渣浆泵", "渣浆泵{}"])
def test_index_performance(fmt):
    equipment = [_device(i, fmt.format(i)) for i in range(1, 1501)]
    points = [_point(i, f"QTK-ZJB{i}_dlxs", fmt.format(i) + " 电流", kind="number") for i in range(1, 5001)]
    start = perf_counter()
    groups = build_groups(equipment, points)
    assert perf_counter() - start < 2
    assert len(groups) == 5000 and groups[1499]["best"] == 1500 and not groups[1500]["candidates"]


@pytest.fixture
def demo(rollback_case):
    with SessionLocal.begin() as db:
        leader = db.scalar(select(User).filter_by(username="t1_leader1"))
        home = permissions.who(db, leader).dept_id
        dept = Department(code="DEMO_DEP", name_zh="示范车间", name_sr="Demo", name_en="Demo")
        plant = Plant(code="DEMO_PLANT", name_zh="示范厂", name_sr="Demo", name_en="Demo")
        db.add_all([dept, plant])
        db.flush()
        db.add_all([WinccSource(code=code, name="DEMO_" + code, allowed_ip="", deleted=code == "Z")
                    for code in ("Y", "Z")])
        rows = {
            "pump": Equipment(code="DEMO-9", name_zh="9#渣浆泵", department_id=home, area_zh="前脱矿"),
            "other": Equipment(code="DEMO-8", name_zh="示范泵", department_id=dept.id),
            "foreign": Equipment(code="DEMO-7", name_zh="9#渣浆泵", plant_id=plant.id),
            "shared": Equipment(code="DEMO-6", name_zh="9#渣浆泵", plant_id=plant.id, company_shared=True),
            "retired": Equipment(code="DEMO-5", name_zh="9#渣浆泵", department_id=home, is_active=False),
        }
        for e in rows.values():
            e.created_by = e.updated_by = leader.id
            e.source_lang = "zh"
        rows.update({
            "run": WinccPoint(source="Y", item_id="QTK-ZJB9_YX", kind="bool"),
            "amps": WinccPoint(source="Y", item_id="QTK-ZJB9_dlxs", kind="number", unit="A"),
            "off": WinccPoint(source="Y", item_id="DEMO_8_OFF", kind="bool", active=False),
            "gone": WinccPoint(source="Z", item_id="DEMO_8_YX", kind="bool"),
        })
        db.add_all(rows.values())
        db.flush()
        return {key: row.id for key, row in rows.items()}


def _grant(**perms):
    with SessionLocal.begin() as db:
        role = db.scalar(select(Role).filter_by(code="leader"))
        role.permissions = role.permissions | {"wincc.link": "all"} | perms


def _bulk(client, headers, *items):
    return client.post(URL + "/bulk", headers=headers, json=dict(items=[
        dict(equipment_id=eid, points=[dict(point_id=pid, role=role) for pid, role in rows])
        for eid, *rows in items]))


def test_permissions(client, leader_h, demo):
    d = demo
    for path in ("/groups", "/abbr"):
        assert client.get(URL + path, headers=leader_h).status_code == 403
    body = dict(rev=0, items=[])
    assert client.put(URL + "/abbr", headers=leader_h, json=body).status_code == 403
    assert _bulk(client, leader_h, (d["pump"], (d["run"], "run"))).status_code == 403
    _grant(**{"equipment.manage": "none"})
    assert client.get(URL + "/groups", headers=leader_h).status_code == 403
    assert client.get(URL + "/abbr", headers=leader_h).status_code == 200
    assert client.put(URL + "/abbr", headers=leader_h, json=body).status_code == 403
    _grant(**{"equipment.manage": "dept"})
    with SessionLocal.begin() as db:
        db.get(Equipment, d["pump"]).is_active = False
    assert client.get(URL + "/groups", headers=leader_h).status_code == 403
    assert _bulk(client, leader_h, (d["other"], (d["run"], "run"))).status_code == 403


def test_groups_access_and_screens(client, leader_h, admin_h, demo):
    d = demo
    _grant()
    with SessionLocal.begin() as db:
        for key in ("other", "foreign"):
            db.add(EquipmentPoint(equipment_id=d[key], point_id=d["run"], role="fault"))
        db.add(WinccScreen(name_zh="未授权画面", data=dict(items=[
            dict(label_zh="9#渣浆泵 仅内部", bind={"run": d["run"]}),
            dict(label_en="DEMO-6", vars=[{"point": d["amps"]}]),
            dict(label_zh="示范泵", bind={"runBit": d["run"]}),
        ])))
    response = client.get(URL + "/groups", headers=leader_h)
    assert response.status_code == 200 and "仅内部" not in response.text
    assert [e["id"] for e in response.json()["equipment"]] == [d["pump"]]
    group, = response.json()["groups"]
    # 关联指向其他设备（含本人不可见的），不预选。候选仍只输出能管理的设备。
    assert group["source_name"] == "DEMO_Y" and group["best"] is None
    assert group["candidates"] == [dict(equipment_id=d["pump"], why=["abbr"])]
    run, amps = group["points"]
    assert run["linked"] == [d["other"]] and run["hidden_links"] == 1
    assert run["role"] == "run" and run["linked_roles"] == {str(d["other"]): "fault"} and amps["linked_roles"] == {}
    assert response.json()["equipment"][0]["linked_count"] == 0 and group["plant_id"]
    assert amps["quantity"] == "current" and amps["role"] == "other"
    _grant(**{"wincc.view": "all"})
    with SessionLocal.begin() as db:
        pid = db.get(WinccSource, "Y").plant_id
        db.merge(PlantSetting(plant_id=pid, key="wincc_view", value={"default": {"screens": []}}))
    assert client.get(URL + "/groups", headers=leader_h).json()["groups"] == [group]
    result = client.get(URL + "/groups", headers=admin_h).json()
    assert d["retired"] not in {e["id"] for e in result["equipment"]}
    why = {c["equipment_id"]: c["why"] for c in result["groups"][0]["candidates"]}
    assert why == {d["pump"]: ["screen", "abbr"], d["shared"]: ["screen", "abbr"], d["other"]: ["linked"]}


def test_bulk_add_only_and_audit(client, admin_h, demo):
    d = demo
    with SessionLocal.begin() as db:
        part = EquipmentPart(equipment_id=d["pump"], name_zh="泵体")
        db.add(part)
        db.flush()
        db.add(EquipmentPoint(equipment_id=d["pump"], point_id=d["run"], part_id=part.id, role="run"))
    items = [(d["pump"], (d["run"], "fault"), (d["amps"], "other"))]
    assert _bulk(client, admin_h, *items).json() == dict(added=1, skipped=1)
    assert _bulk(client, admin_h, *items).json() == dict(added=0, skipped=2)
    with SessionLocal() as db:
        link = db.get(EquipmentPoint, (d["pump"], d["run"]))
        assert (link.role, link.part_id) == ("run", part.id)
        log, = db.scalars(select(AuditLog).filter_by(field="wincc_points", entity_id=str(d["pump"])))
        assert json.loads(log.old_value) == []
        assert json.loads(log.new_value) == [dict(point="Y:QTK-ZJB9_dlxs", role="other", part=None)]
    assert _bulk(client, admin_h, (d["shared"], (d["run"], "run"))).json()["added"] == 1


def test_save_status_bits_and_old_page(client, admin_h, demo):
    eid, pid = demo["pump"], demo["amps"]
    url = f"/api/equipment/{eid}/wincc-points"
    rev = client.get(url, headers=admin_h).json()["rev"]
    item = dict(point_id=pid, role="other")

    def save(rev, **bits):
        return client.put(url, headers=admin_h, json=dict(rev=rev, items=[item | bits]))

    def bulk(**bits):
        data = dict(items=[dict(equipment_id=eid, points=[item | bits])])
        return client.post(URL + "/bulk", headers=admin_h, json=data)

    for invalid in (dict(run_bit=-1), dict(fault_bit=32), dict(run_bit=True), dict(run_bit=1.5),
                    dict(run_bit="1"), dict(run_bit=0, fault_bit=0), dict(run_bit=0, role="run"),
                    dict(fault_bit=1, role="fault"), dict(point_id=demo["run"], run_bit=1)):
        for response in (save(rev, **invalid), bulk(**invalid)):
            assert response.status_code == 400 and response.json()["detail"] == "invalid status word bits"
    assert bulk(run_bit=0, fault_bit=31).json() == dict(added=1, skipped=0)
    assert bulk(run_bit=1).json() == dict(added=0, skipped=1)
    assert bulk(run_bit=1, fault_bit=1).status_code == 400
    assert save(rev).status_code == 409
    rev = client.get(url, headers=admin_h).json()["rev"]
    assert save(rev).json()["rev"] == rev
    assert save(rev, fault_bit=0).status_code == 400
    part = client.post(f"/api/equipment/{eid}/parts", headers=admin_h, json={"name": {"zh": "泵体"}}).json()[0]
    result = save(rev, part_id=part["id"]).json()
    word, = [p for p in result["items"] if p["linked"]]
    assert (word["run_bit"], word["fault_bit"]) == (0, 31)
    rev = result["rev"]
    result = save(rev, part_id=part["id"], fault_bit=None).json()
    word, = [p for p in result["items"] if p["linked"]]
    assert result["rev"] != rev and (word["run_bit"], word["fault_bit"]) == (0, None)
    assert save(rev, run_bit=2).status_code == 409
    with SessionLocal() as db:
        logs = list(db.scalars(select(AuditLog).filter_by(field="wincc_points").order_by(AuditLog.id)))
        assert len(logs) == 3
        assert json.loads(logs[0].new_value)[0]["run_bit"] == 0
        assert json.loads(logs[-1].old_value)[0]["fault_bit"] == 31
        assert json.loads(logs[-1].new_value)[0]["fault_bit"] is None


def test_status_hints_and_visibility(client, admin_h, leader_h, demo, monkeypatch):
    pid, eid = demo["amps"], demo["pump"]
    url = f"/api/equipment/{eid}/wincc-points"
    _grant()
    with SessionLocal.begin() as db:
        db.get(WinccPoint, pid).name_zh = "状态字"
        db.get(WinccPoint, demo["run"]).name_zh = "状态字"
        src = db.get(WinccSource, "Y")
        src.enabled, src.key_enc = True, "DEMO_KEY"
        db.add_all([EquipmentPoint(equipment_id=demo[key], point_id=pid, run_bit=i)
                    for i, key in enumerate(("pump", "foreign"))])
        a = WinccScreen(name_zh="DEMO_A", data=dict(items=[dict(bind=dict(run=pid, runBit=0))],
                                                    pipes=[dict(bind=dict(fault=pid, faultBit=31))]))
        b = WinccScreen(name_zh="DEMO_B", data=dict(items=[
            dict(bind=dict(run=pid, runBit=7, fault=pid, faultBit=31, invF=True))]))
        db.add_all([a, b])
    now = 1000000
    monkeypatch.setattr(output, "millis", lambda: now)
    sample = [-2.0, 192, now]
    live = dict(last_at=now, sample_at=now, values={str(pid): sample, str(demo["run"]): [1, 192, now]})
    calls = []

    class History:
        def live(self):
            calls.append(1)
            return {"Y": live}

    monkeypatch.setattr(store, "history", History)

    def check(headers, bits, value):
        points = client.get(url, headers=headers).json()["items"]
        grouped = client.get(URL + "/groups", headers=headers).json()["groups"][0]["points"]
        for group in (points, grouped):
            by_id = {p["id"]: p for p in group}
            assert by_id[pid]["bits"] == bits and by_id[pid]["value"] == value
            assert by_id[demo["run"]]["bits"] is None and by_id[demo["run"]]["value"] is None
        assert by_id[pid]["linked_bits"] == {str(eid): dict(run=0, fault=None)}
        assert by_id[pid]["linked_roles"] == {str(eid): "other"}

    default = dict(run=1, fault=2, source="default")
    check(leader_h, default, None)
    assert not calls
    _grant(**{"wincc.view": "all"})
    with SessionLocal.begin() as db:
        db.merge(PlantSetting(plant_id=src.plant_id, key="wincc_view", value={"default": {"screens": []}}))
    check(leader_h, default, -2)
    with SessionLocal.begin() as db:
        db.get(PlantSetting, (src.plant_id, "wincc_view")).value = {"default": {"screens": [a.id]}}
    check(leader_h, dict(run=0, fault=31, source="screen"), -2)
    check(admin_h, dict(run=None, fault=None, source="screen"), -2)
    for bind, run, fault in [(dict(fault=pid, faultBit=1), None, 1), (dict(run=pid, runBit=2), 2, None),
                             (dict(run=pid, runBit=0, inv=True), None, 2), (dict(run=pid, runBit=0), 0, 2)]:
        with SessionLocal.begin() as db:
            db.get(WinccScreen, a.id).data = dict(items=[dict(bind=bind)])
        check(leader_h, dict(run=run, fault=fault, source="screen"), -2)
    for value, quality, at, received in [(1.5, 192, now, now), (3, 0, now, now), (3, 192, now - 6000, now),
                                         (3, 192, now, now - 6000), (None, 192, now, now)]:
        live["sample_at"] = received
        sample[:] = [value, quality, at]
        check(leader_h, dict(run=0, fault=2, source="screen"), None)
    live["sample_at"] = now
    del live["values"][str(pid)]
    check(leader_h, dict(run=0, fault=2, source="screen"), None)


def test_reverse_is_not_suggested_for_run_or_fault(client, admin_h, demo):
    eid, switch, word = demo["pump"], demo["run"], demo["amps"]
    with SessionLocal.begin() as db:
        db.get(WinccPoint, switch).name_zh = "示范泵反向运行"
        screen = WinccScreen(name_zh="DEMO", data={})
        db.add(screen)
    for bit, run, fault in [(1, None, 2), (2, 1, None), (31, 1, 2)]:
        with SessionLocal.begin() as db:
            db.get(WinccScreen, screen.id).data = dict(items=[
                dict(bind=dict(back=switch, backRun=True)),
                dict(bind=dict(back=word, backBit=bit, invB=True))])
        single = client.get(f"/api/equipment/{eid}/wincc-points", headers=admin_h).json()["items"]
        groups = client.get(URL + "/groups", headers=admin_h).json()["groups"]
        for points in (single, [p for g in groups for p in g["points"]]):
            by_id = {p["id"]: p for p in points}
            assert by_id[switch]["role"] == by_id[switch]["quantity"] == "other"
            assert by_id[word]["quantity"] == "status"
            assert by_id[word]["bits"] == dict(run=run, fault=fault, source="screen")
    # 画面只影响建议，不改原来手工确认过的关联。
    with SessionLocal.begin() as db:
        db.add(EquipmentPoint(equipment_id=eid, point_id=switch, role="run"))
    single = client.get(f"/api/equipment/{eid}/wincc-points", headers=admin_h).json()["items"]
    assert next(p["role"] for p in single if p["id"] == switch) == "run"


def test_bulk_rejects_and_rolls_back(client, admin_h, demo):
    d = demo
    item = (d["pump"], (d["run"], "run"))
    for bad in [(d["other"], (d["amps"], "fault")), (d["other"], (d["run"], "run")),
                (d["pump"], (d["amps"], "other")), (d["retired"], (d["amps"], "other")),
                (d["foreign"], (d["amps"], "other")), (d["other"], (d["gone"], "run")),
                (d["other"], (d["off"], "other")), (d["other"], (2**30, "other"))]:
        assert _bulk(client, admin_h, bad, item).status_code == 400, bad
    with SessionLocal() as db:
        assert not db.scalar(select(EquipmentPoint))
        assert not db.scalar(select(AuditLog).filter_by(field="wincc_points"))


def test_bulk_lock_order(client, admin_h, demo, monkeypatch):
    """两次请求的设备顺序相反，也应先锁小编号，后到的跳过已有点。"""
    from app.routers import equipment_points

    locked = []
    original = equipment_points._equipment

    def record(db, who, eid, lock=False):
        if lock:
            locked.append(eid)
        return original(db, who, eid, lock)

    monkeypatch.setattr(equipment_points, "_equipment", record)
    a, b = sorted((demo["pump"], demo["other"]))
    items = [(a, (demo["run"], "run")), (b, (demo["amps"], "other"))]
    assert _bulk(client, admin_h, *reversed(items)).json() == dict(added=2, skipped=0)
    assert locked == [a, b]
    assert _bulk(client, admin_h, *items).json() == dict(added=0, skipped=2)


def test_limits(client, admin_h, demo):
    d = demo
    assert _bulk(client, admin_h, *((i,) for i in range(201))).status_code == 422
    assert _bulk(client, admin_h, (d["pump"], *((i, "other") for i in range(5001)))).status_code == 422
    with SessionLocal.begin() as db:
        points = [WinccPoint(source="Y", item_id=f"DEMO_{i}_YX", kind="bool") for i in range(199)]
        db.add_all(points)
        db.flush()
        db.add_all([EquipmentPoint(equipment_id=d["pump"], point_id=p.id) for p in points])
    assert _bulk(client, admin_h, (d["pump"], (d["run"], "run"))).json()["added"] == 1
    r = _bulk(client, admin_h, (d["pump"], (d["amps"], "other")))
    assert r.status_code == 400 and r.json()["detail"] == "too many wincc points for equipment"


def test_abbr_validation_and_priority(client, admin_h, demo):
    url = URL + "/abbr"
    assert client.get(url, headers=admin_h).json() == dict(rev=0, items=[])
    item = dict(abbr="zjb", name="示范泵")
    for invalid in (dict(abbr="A-B"), dict(abbr="A" * 13), dict(abbr=""), dict(name=" "), dict(name="泵" * 41)):
        assert client.put(url, headers=admin_h, json=dict(rev=0, items=[item | invalid])).status_code == 422
    for invalid in ([item, item | dict(abbr="ZJB")], [dict(abbr=str(i), name="泵") for i in range(501)]):
        assert client.put(url, headers=admin_h, json=dict(rev=0, items=invalid)).status_code == 422
    items = [dict(abbr="Q", name="示范"), item]
    saved = client.put(url, headers=admin_h, json=dict(rev=0, items=items))
    assert saved.json() == client.get(url, headers=admin_h).json() == dict(rev=1, items=items)
    with SessionLocal.begin() as db:
        db.get(Equipment, demo["other"]).name_zh = "示范泵9"
        assert db.scalar(select(AuditLog).filter_by(entity_id=ABBR))
    group, = client.get(URL + "/groups", headers=admin_h).json()["groups"]
    assert dict(equipment_id=demo["other"], why=["abbr"]) in group["candidates"]


def test_abbr_concurrent(client, admin_h):
    url = URL + "/abbr"
    initial = client.get(url, headers=admin_h).json()
    assert initial["rev"] == 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda code: client.put(url, headers=admin_h, json=dict(
            rev=0, items=[dict(abbr=code, name="示范泵")])), ["DM1", "DM2"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    with SessionLocal() as db:
        begin_sqlite_write(db)
        row = db.get(AppSetting, ABBR, with_for_update=True)
        row.value = dict(rev=2, items=[])
        db.flush()
        result = _commit_during_request(db, "app_settings", lambda: client.put(
            url, headers=admin_h, json=dict(rev=1, items=[])))
        assert result.status_code == 409
        assert result.json()["detail"] == "wincc abbreviations were changed by someone else"
        assert client.get(url, headers=admin_h).json() == row.value


def test_bits_reveal_status_word(client, admin_h, demo):
    """名称看不出是状态字：画面设过位，或已经按位关联的，也当状态字。"""
    pid, eid = demo["amps"], demo["pump"]
    url = f"/api/equipment/{eid}/wincc-points"

    def point():
        item = next(p for p in client.get(url, headers=admin_h).json()["items"] if p["id"] == pid)
        groups = client.get(URL + "/groups", headers=admin_h).json()["groups"]
        grouped = next(p for g in groups for p in g["points"] if p["id"] == pid)
        return item, grouped

    for p in point():
        assert p["quantity"] == "current" and p["bits"] is None
    with SessionLocal.begin() as db:
        db.add(EquipmentPoint(equipment_id=eid, point_id=pid, run_bit=4))
    for p in point():  # 批量页面给另一台设备关联时也要认得
        assert p["quantity"] == "status" and p["bits"] == dict(run=1, fault=2, source="default")
    plant = client.get(URL + "/groups", headers=admin_h).json()["groups"][0]["plant_id"]
    with SessionLocal.begin() as db:
        db.delete(db.get(EquipmentPoint, (eid, pid)))
        screen = WinccScreen(plant_id=plant, name_zh="DEMO", data=dict(items=[
            dict(bind=dict(run=pid, runBit=7, fault=pid, faultBit=8))]))
        db.add(screen)
    for p in point():
        assert p["quantity"] == "status" and p["bits"] == dict(run=7, fault=8, source="screen")
    with SessionLocal.begin() as db:  # 设了位又反相：是状态字，但那一位不猜
        db.get(WinccScreen, screen.id).data = dict(items=[dict(bind=dict(run=pid, runBit=0, inv=True))])
    for p in point():
        assert p["quantity"] == "status" and p["bits"] == dict(run=None, fault=2, source="screen")
    # 反相的位不猜，也不能被另一个信号的默认值占用
    for bind in (dict(run=pid, runBit=2, inv=True), dict(fault=pid, faultBit=1, invF=True)):
        with SessionLocal.begin() as db:
            db.get(WinccScreen, screen.id).data = dict(items=[dict(bind=bind)])
        for p in point():
            assert p["bits"] == dict(run=None, fault=None, source="screen")
    with SessionLocal.begin() as db:  # 几张画面不一致：同样不能占用
        db.get(WinccScreen, screen.id).data = dict(items=[dict(bind=dict(run=pid, runBit=b)) for b in (2, 5)])
    for p in point():
        assert p["bits"] == dict(run=None, fault=None, source="screen")
    with SessionLocal.begin() as db:  # 只设了反相、没设位的，看不出是状态字
        db.get(WinccScreen, screen.id).data = dict(items=[dict(bind=dict(run=pid, inv=True))])
    for p in point():
        assert p["quantity"] == "current" and p["bits"] is None


def test_bits_survive_when_point_turns_bool(client, admin_h, demo):
    """采集端把状态字改成开关量：改别的点时不带位，原来的位保留；明确传 null 才清。"""
    pid, eid = demo["amps"], demo["pump"]
    url = f"/api/equipment/{eid}/wincc-points"
    with SessionLocal.begin() as db:
        db.add(EquipmentPoint(equipment_id=eid, point_id=pid, run_bit=0, fault_bit=31))
        db.get(WinccPoint, pid).kind = "bool"

    def put(*items):
        rev = client.get(url, headers=admin_h).json()["rev"]
        assert client.put(url, headers=admin_h, json=dict(rev=rev, items=list(items))).status_code == 200
        with SessionLocal() as db:
            row = db.get(EquipmentPoint, (eid, pid))
            return row.run_bit, row.fault_bit

    kept = dict(point_id=pid, role="other")
    assert put(kept, dict(point_id=demo["run"], role="run")) == (0, 31)
    assert put(kept | dict(run_bit=None, fault_bit=None)) == (None, None)
