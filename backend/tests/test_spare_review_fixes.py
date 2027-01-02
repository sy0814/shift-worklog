"""补审 PR 208 / 210（Codex，2027-01-02）找出的问题：备件异常、撤销、搜索的范围和核对。a、b 同厂，c 是别的厂。"""
import json
from concurrent.futures import ThreadPoolExecutor, wait
from uuid import uuid4

import pytest
from sqlalchemy import select

from app import alerts, spare_service
from app.db import SessionLocal, engine
from app.models import AuditLog, Equipment, EquipmentPart, SpareIssue, SparePart, utcnow
from .test_account_limits import custom, ok
from .test_company_2b import equipment
from .test_plant_scope import factory, person  # noqa: F401
from .test_spares import api_part, spare_workshop  # noqa: F401

BASE = "/api/spares"


@pytest.fixture(autouse=True)
def quiet_health(monkeypatch):
    monkeypatch.setattr(alerts, "current", lambda _now: [])


def spare(client, site, **kw):
    return ok(client.post(BASE, headers=site.h, json=dict(name={"zh": "轴承"}, **kw)))


def add_part(client, h, eid, **kw):
    return ok(client.post(f"/api/equipment/{eid}/parts", headers=h, json=dict(name={"zh": "部件"}) | kw))[-1]


def rows(client, h, **params):
    return ok(client.get(BASE + "/issues", headers=h, params=dict(status="all", page_size=200) | params))["items"]


def find(client, h, **raw):
    return next(r for r in rows(client, h) if all(r["raw"].get(k) == v for k, v in raw.items()))


def self_check(client, h):
    ok(client.post(BASE + "/self-check", headers=h))


def edit(client, h, s, **body):
    r = client.patch(f"{BASE}/{s['id']}", headers=h, json=body)
    ok(r)
    return r.headers["X-Change-Id"]


def refused(r, status, detail):
    assert (r.status_code, r.json()["detail"]) == (status, detail), r.text


def plant_machine(plant):
    """没有车间、也没标全公司共用的设备（本厂共用）。"""
    with SessionLocal.begin() as db:
        e = Equipment(code=uuid4().hex[:8], name_zh="泵", source_lang="zh", plant_id=plant, created_by=1, updated_by=1)
        db.add(e)
        db.flush()
        return e.id


def test_search_cannot_probe_other_parts(client, admin_h, factory):  # noqa: F811
    a, _, c, *_ = factory
    p = add_part(client, c.h, equipment(client, c)["id"], name={"zh": "机密件"})
    h = person(a.team, custom(client, admin_h, **{"equipment.view": "plant", "spare.view": "dept", "spare.manage": "dept"})).h
    for raw in (dict(object_type="equipment_part", object_id=p["id"]), dict(object_type="equipment_part", equipment_id="abc")):
        ok(client.post(BASE + "/issues", headers=h, json=dict(problem="人工记的", raw=raw)))
    assert not rows(client, h, q="机密件")
    assert len(rows(client, h, q="人工记的")) == 2
    mine = add_part(client, a.h, equipment(client, a)["id"], name={"zh": "本厂件"}, model="S-1")
    self_check(client, a.h)
    assert [r["raw"]["object_id"] for r in rows(client, h, q="本厂件")] == [mine["id"]]


def test_self_check_links_are_fixed_and_scope_follows_the_real_machine(client, admin_h, factory):  # noqa: F811
    a, *_ = factory
    machine, other = equipment(client, a)["id"], equipment(client, a)["id"]
    add_part(client, a.h, machine, model="SECRET1")
    self_check(client, a.h)
    row = find(client, a.h, model="SECRET1")
    url = f"{BASE}/issues/{row['id']}"
    for value in (None, other):
        refused(client.patch(url, headers=a.h, json=dict(equipment_id=value)), 409, "self-check issue links are fixed")
    # 旧页面每次都带上原来的关联：照常能存备注
    assert ok(client.patch(url, headers=a.h, json=dict(note="看过", spare_id=None, equipment_id=machine)))["note"] == "看过"
    # 以前已经被改掉关联的：看不到原设备的人照样看不到
    with SessionLocal.begin() as db:
        db.get(SpareIssue, row["id"]).equipment_id = None
    h = person(a.team, custom(client, admin_h, **{"equipment.view": "none", "spare.view": "dept", "spare.manage": "dept"})).h
    assert all(r["id"] != row["id"] for r in rows(client, h))
    assert client.post(url + "/recheck", headers=h).status_code == client.get(url + "/explain", headers=h).status_code == 404
    assert ok(client.post(url + "/recheck", headers=a.h))["issue"]["equipment_id"] == machine


def test_undo_leaves_other_plants_alone(client, admin_h, factory):  # noqa: F811
    a, b, c, *_ = factory
    eid = plant_machine(a.plant)
    p = add_part(client, admin_h, eid, model="XP-1")
    spares = {u.dept: spare(client, u, model="XP-1") for u in (b, c)}
    for u in (b, c):
        self_check(client, u.h)
    far = find(client, c.h, object_id=spares[c.dept]["id"], check_code="no_part")
    ok(client.patch(f"{BASE}/issues/{far['id']}", headers=c.h, json=dict(status="resolved")))
    with SessionLocal.begin() as db:
        db.get(SpareIssue, far["id"]).ack_signature = None
    x = client.patch(f"/api/equipment/{eid}/parts/{p['id']}", headers=admin_h, json=dict(quantity=1, model="XP-2"))
    self_check(client, b.h)
    near = find(client, b.h, object_id=spares[b.dept]["id"], check_code="no_part")
    assert near["status"] == "open"
    ok(client.post(f"/api/undo/part/{p['id']}/{x.headers['X-Change-Id']}", headers=admin_h))
    status = lambda u, r: next(y["status"] for y in rows(client, u.h) if y["id"] == r["id"])  # noqa: E731
    assert (status(b, near), status(c, far)) == ("resolved", "resolved")


def test_candidates_use_the_same_range_and_rights_as_the_check(client, admin_h, factory):  # noqa: F811
    a, _, c, manager, _ = factory
    near = plant_machine(a.plant)
    for eid in (near, plant_machine(c.plant)):
        add_part(client, admin_h, eid, model="QQ-100")
    spare(client, a, model="QQ-101")
    self_check(client, a.h)
    row = find(client, a.h, check_code="no_part")
    for h in (admin_h | a.h, manager.h):
        found = ok(client.get(f"{BASE}/issues/{row['id']}/explain", headers=h))["candidates"]
        assert [(x["part"]["equipment"]["id"], x["part"]["can_manage"]) for x in found] == [(near, True)]


def test_unit_and_minimum_must_fit(client, factory):  # noqa: F811
    a = factory[0]
    s = spare(client, a, model="m", unit="piece", minimum_qty=1)
    change = edit(client, a.h, s, unit="m")
    low = edit(client, a.h, s, minimum_qty=1.5)
    detail = "spare minimum does not fit unit"
    refused(client.post(f"/api/undo/spare/{s['id']}/{change}", headers=a.h), 409, detail)
    refused(client.patch(f"{BASE}/{s['id']}", headers=a.h, json=dict(unit="piece")), 409, detail)
    now = ok(client.get(f"{BASE}/{s['id']}", headers=a.h))
    assert (now["unit"], float(now["minimum_qty"])) == ("m", 1.5)
    ok(client.post(f"/api/undo/spare/{s['id']}/{low}", headers=a.h))
    ok(client.post(f"/api/undo/spare/{s['id']}/{change}", headers=a.h))
    # 反方向：先改掉小数，再改单位，撤销最低库存也要核对
    t = spare(client, a, model="n", unit="m", minimum_qty=1.5)
    low = edit(client, a.h, t, minimum_qty=2)
    edit(client, a.h, t, unit="piece")
    refused(client.post(f"/api/undo/spare/{t['id']}/{low}", headers=a.h), 409, detail)


def test_old_machine_translation_does_not_hide_a_manual_edit(client, factory):  # noqa: F811
    a = factory[0]
    s = spare(client, a, model="tr")
    def translated():  # noqa: E306
        with SessionLocal.begin() as db:
            db.add(AuditLog(entity="spare_part", entity_id=str(s["id"]), action="translate", new_value=json.dumps({"name_en": "Pump"})))
    body = dict(name={"zh": "新"}, expected=dict(name={"zh": "轴承"}))
    translated()
    edit(client, a.h, s, name={"zh": "轴承", "en": "Pump"})
    refused(client.patch(f"{BASE}/{s['id']}", headers=a.h, json=body), 409, "record changed by others")
    translated()  # 最后一次是系统补的：照常能存
    edit(client, a.h, s, **body)


def test_list_and_explain_show_the_same_spare(client, factory):  # noqa: F811
    a = factory[0]
    machines = [equipment(client, a)["id"] for _ in range(2)]
    one, two = [spare(client, a, model=f"m{i}", equipment_ids=[e]) for i, e in enumerate(machines)]
    for e in machines:
        ok(client.patch(f"/api/equipment/{e}", headers=a.h, json=dict(is_active=False)))
    self_check(client, a.h)
    row = find(client, a.h, check_code="equipment_mapping", object_id=one["id"])
    refused(client.patch(f"{BASE}/issues/{row['id']}", headers=a.h, json=dict(spare_id=two["id"])), 409, "self-check issue links are fixed")
    with SessionLocal.begin() as db:  # 以前人工改错过关联的
        db.get(SpareIssue, row["id"]).spare_id = two["id"]
    now = find(client, a.h, check_code="equipment_mapping", object_id=one["id"])
    shown = ok(client.get(f"{BASE}/issues/{row['id']}/explain", headers=a.h))
    assert [e["id"] for e in now["invalid_equipment"]] == [e["id"] for e in shown["equipment"]] == [machines[0]]
    # 关联对不上：列表不给「修改备件」「取消关联」，展开里改的是对的那个；旧页面带着原来的关联照样能存备注
    assert now["spare_id"] is now["spare"] is None and shown["spare"]["id"] == one["id"]
    for old in (None, two["id"]):
        ok(client.patch(f"{BASE}/issues/{row['id']}", headers=a.h, json=dict(note="看过", spare_id=old)))
    r = ok(client.post(BASE + "/issues/batch", headers=a.h, json=dict(ids=[row["id"]], action="unlink", note="核对")))
    assert (r["changed"], r["skipped"]) == (0, 1)
    # 重查后改回来，就能正常取消关联并关掉
    assert ok(client.post(f"{BASE}/issues/{row['id']}/recheck", headers=a.h))["issue"]["spare_id"] == one["id"]
    ok(client.post(f"{BASE}/{one['id']}/unlink", headers=a.h, json=dict(note="核对")))
    assert find(client, a.h, check_code="equipment_mapping", object_id=one["id"])["status"] == "resolved"


def test_deleted_records_are_found_and_cannot_be_undone(client, admin_h, factory):  # noqa: F811
    a = factory[0]
    s = spare(client, a, model="d")
    edit(client, a.h, s, name={"zh": "独名备件"})
    machine = equipment(client, a)
    p = add_part(client, a.h, machine["id"])
    assert client.delete(f"{BASE}/{s['id']}", headers=a.h).status_code == 204
    assert client.delete(f"/api/equipment/{machine['id']}/parts/{p['id']}", headers=a.h).status_code == 204
    gone = equipment(client, a)  # 连设备一起删掉的，照样按设备编号找得到
    add_part(client, a.h, gone["id"])
    assert client.delete(f"/api/equipment/{gone['id']}", headers=a.h).status_code == 204
    search = lambda q: [(i["entity"], i["action"]) for i in ok(client.get("/api/audit", headers=admin_h, params=dict(q=q)))["items"]]  # noqa: E731
    assert ("spare_part", "delete") in search("独名备件")
    assert ("equipment_part", "delete") in search(machine["code"])
    assert ("equipment_part", "delete") in search(gone["code"])


def test_reused_ids_are_not_the_same_record(client, admin_h, factory):  # noqa: F811
    """SQLite 会把删掉的最大编号给新建的用；用补一条删除记录来模拟，两种数据库都能测。"""
    a = factory[0]
    machine = equipment(client, a)["id"]
    s = spare(client, a, model="r", equipment_ids=[machine])
    h = person(a.team, custom(client, admin_h, **{"equipment.view": "plant", "spare.view": "dept", "spare.manage": "dept"})).h
    change = edit(client, h, s, equipment_ids=[], model="r2")
    def deleted(entity, ident):  # noqa: E306
        with SessionLocal.begin() as db:
            db.add(AuditLog(entity=entity, entity_id=str(ident), action="delete", user_id=1, old_value="{}"))
    url = f"/api/undo/spare/{s['id']}/{change}"
    deleted("equipment", machine)
    plan = ok(client.get(url, headers=h))
    assert plan["missing"] == 1 and [x["field"] for x in plan["changes"]] == ["model"]
    # 编号被别的厂的新设备用了：看不到它的人照样能撤销其他栏目
    with SessionLocal.begin() as db:
        db.get(Equipment, machine).plant_id = factory[2].plant
        db.get(Equipment, machine).department_id = factory[2].dept
    assert ok(client.get(url, headers=h))["missing"] == 1
    deleted("spare_part", s["id"])
    refused(client.post(url, headers=h), 404, "change not found")


def test_people_who_moved_to_another_plant_are_not_named(client, admin_h, factory):  # noqa: F811
    a, _, c, *_ = factory
    h = person(a.team, custom(client, admin_h, **{"spare.view": "dept"})).h
    for unit, shown in ((c, False), (a, True)):
        who = person(unit.team)
        with SessionLocal.begin() as db:
            row = SpareIssue(department_id=a.dept, source_key=f"check:workers:worker:{who.id}:role_missing", origin="self_check",
                             visibility="department", category="system", problem="角色不存在", note="", status="open",
                             created_by=1, updated_by=1, created_at=utcnow(), updated_at=utcnow(),
                             raw=dict(module="workers", object_type="worker", object_id=who.id, check_code="role_missing"))
            db.add(row)
            db.flush()
            ident = row.id
        assert bool(ok(client.get(f"{BASE}/issues/{ident}/explain", headers=h))["object"]) is shown


def test_recheck_ignores_a_reused_part_number(client, factory):  # noqa: F811
    a = factory[0]
    first, second = equipment(client, a)["id"], equipment(client, a)["id"]
    p = add_part(client, a.h, first, model="RU-1")
    self_check(client, a.h)
    row = find(client, a.h, object_id=p["id"], check_code="no_spare")
    with SessionLocal.begin() as db:  # 相当于原来的删掉了，同一个编号给了另一台设备的新部件
        db.get(EquipmentPart, p["id"]).equipment_id = second
    assert ok(client.get(f"{BASE}/issues/{row['id']}/explain", headers=a.h))["part"] is None
    r = ok(client.post(f"{BASE}/issues/{row['id']}/recheck", headers=a.h))
    assert not r["present"] and r["issue"]["equipment_id"] == r["issue"]["raw"]["equipment_id"] == first


def test_nul_in_manual_data_does_not_break_the_list(client, factory):  # noqa: F811
    a = factory[0]
    ok(client.post(BASE + "/issues", headers=a.h, json=dict(problem="人工记的", raw={"object_type": "x\u0000y"})))
    assert ok(client.get(BASE + "/issues/kinds", headers=a.h))
    assert rows(client, a.h)[0]["raw"]["object_type"] == "xy"


def test_duplicate_issue_never_links_an_unrelated_spare(client, factory):  # noqa: F811
    a = factory[0]
    pair = [spare(client, a, model="DUP-1", manufacturer="Acme", order_number="77") for _ in range(2)]
    other = spare(client, a, model="other")
    self_check(client, a.h)
    row = find(client, a.h, check_code="duplicate")
    assert row["spare_id"] in [p["id"] for p in pair]
    with SessionLocal.begin() as db:
        db.get(SpareIssue, row["id"]).spare_id = other["id"]
    assert find(client, a.h, check_code="duplicate")["spare"] is None


def test_postgres_undo_and_link_edit_wait_instead_of_deadlocking(client, spare_workshop):  # noqa: F811
    """撤销部件修改先锁车间：别人占着车间时不能已经占住设备，否则会和改适用设备互相等。"""
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite 整库一把写锁")
    h, machine = spare_workshop["h"], spare_workshop["equipment"]["id"]
    p = add_part(client, h, machine, model="L-1")
    x = client.patch(f"/api/equipment/{machine}/parts/{p['id']}", headers=h, json=dict(quantity=1, model="L-2"))
    s = api_part(client, spare_workshop, model="L-9")
    with ThreadPoolExecutor(2) as pool, SessionLocal() as db:
        spare_service.lock_catalog(db, s["department_id"])
        jobs = [pool.submit(client.post, f"/api/undo/part/{p['id']}/{x.headers['X-Change-Id']}", headers=h),
                pool.submit(client.patch, f"{BASE}/{s['id']}", headers=h, json=dict(equipment_ids=[machine]))]
        assert not wait(jobs, timeout=1).done
        # 两个都在等车间，设备和备件都还没被占住
        db.scalar(select(Equipment.id).where(Equipment.id == machine).with_for_update(nowait=True))
        db.scalar(select(SparePart.id).where(SparePart.id == s["id"]).with_for_update(nowait=True))
        db.rollback()
        assert [j.result().status_code for j in jobs] == [200, 200]
