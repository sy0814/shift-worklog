"""角色与权限范围分开判断。所有姓名、编号均为测试数据。"""

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog, Department, Plant, Worker, Workshop
from .test_account_limits import custom, names, ok, role_id, upload
from .test_plant_scope import at, denied, factory, person


def plant_role(client, unit, name):
    return ok(client.post("/api/roles", headers=unit.h, json=names(name, plant_id=unit.plant)))


def test_single_plant_company_staff_see_department_roles(client, admin_h, rollback_case):
    direct = person()
    here = ok(client.post("/api/roles", headers=admin_h, json=names("Here")))["id"]
    dept = ok(client.post("/api/departments", headers=admin_h, json=names("Second")))["id"]
    other = ok(client.post("/api/roles", headers=admin_h, json=names("Other", department_id=dept)))["id"]
    for include_all in (False, True):
        rows = {r["id"]: r for r in ok(client.get("/api/roles", headers=direct.h, params={"all": include_all}))}
        assert rows[here]["permissions"]
        assert (other in rows) == include_all
        if include_all:
            assert rows[other]["permissions"] == {}


def test_direct_staff_without_a_department(client, admin_h, rollback_case):
    with SessionLocal() as db:
        mine = db.scalar(select(Plant.id).where(Plant.code == "mining"))
    role = ok(client.post("/api/roles", headers=admin_h, json=names("Local", plant_id=mine)))
    shared = custom(client, admin_h, **{"task.view": "all"})
    person(1, shared)
    direct = person(role=shared, plant_id=mine)
    rows = {r["id"]: r for r in ok(client.get("/api/roles", headers=direct.h))}
    assert rows[shared]["people"] == 1
    assert role["id"] in rows
    rows = ok(client.get("/api/roles", headers=direct.h | {"X-Department": "1"}))
    assert all(r["id"] != role["id"] for r in rows)


def test_scope_and_visibility(client, admin_h, factory):
    a, b, other, manager, _ = factory
    h = manager.h
    x = plant_role(client, a, "Local")
    y = plant_role(client, other, "Foreign")
    foreign = ok(client.post("/api/roles", headers=other.h, json=names("Private")))
    assert x["department_id"] is None and x["plant_id"] == a.plant
    for header in (h, at(h, b), at(h, other)):
        for all_roles in (True, False):
            rows = ok(client.get("/api/roles", headers=header, params={"all": all_roles}))
            ids = {r["id"] for r in rows}
            assert x["id"] in ids and {y["id"], foreign["id"]}.isdisjoint(ids)
    assert all(r["id"] != x["id"] for r in ok(client.get("/api/roles", headers=other.h)))
    for args in (dict(plant_id=a.plant), dict(plant_id=other.plant), dict(copy_from_role_id=y["id"])):
        denied(client.post("/api/roles", headers=h, json=names("Local", **args)))
    for r in [x, y, foreign]:
        url = f"/api/roles/{r['id']}"
        denied(client.patch(url, headers=h, json={"revision": 999, "plant_id": None}))
        denied(client.delete(url, headers=h))
    for args in (dict(plant_id=a.plant, department_id=a.dept), dict(plant_id=-1)):
        assert client.post("/api/roles", headers=a.h, json=names("Invalid", **args)).status_code == 400
    member = role_id(client, admin_h, "member")
    assert client.patch(f"/api/roles/{member}", headers=a.h, json={"plant_id": a.plant, "revision": 1}).status_code == 400
    ok(client.patch(f"/api/roles/{x['id']}", headers=a.h, json={"revision": 1, "permissions": {"task.view": "all"}}))
    review = ok(client.get("/api/roles/wide-review", headers=admin_h))
    assert next(r for r in review if r["role_id"] == x["id"])["plant_id"] == a.plant
    denied(client.get("/api/roles/wide-review", headers=h))
    url = f"/api/roles/{x['id']}"
    assert ok(client.post(url + "/wide-review", headers=admin_h, json={"revision": 2}))["reviewed"]
    ok(client.patch(url, headers=admin_h, json={"revision": 2, "plant_id": other.plant}))
    review = ok(client.get("/api/roles/wide-review", headers=admin_h))
    assert not next(r for r in review if r["role_id"] == x["id"])["reviewed"]
    ok(client.patch(url, headers=admin_h, json={"revision": 3, "plant_id": a.plant}))
    ok(client.post("/api/area-admins", headers=a.h, json={"user_id": manager.uid, "plant_id": a.plant}))
    for params in ({"plant": "mining"}, {"workshop": a.shop}):
        info = ok(client.get("/api/area-roster", params=params, headers=h))
        assert all(u["plant_id"] == a.plant for u in info["units"])
        ids = {r["id"] for r in info["roles"]}
        assert x["id"] in ids and y["id"] not in ids
    denied(client.get("/api/area-roster?plant=market", headers=h))


def test_assignment_and_move(client, admin_h, factory):
    a, b, other, manager, _ = factory
    x = plant_role(client, a, "Local")["id"]
    y = plant_role(client, other, "Foreign")["id"]
    w = person(a.team)
    url = f"/api/workers/{w.id}"
    for header in (admin_h, manager.h):
        denied(client.patch(url, headers=header, json={"role_id": y}))
        denied(client.post("/api/workers", headers=header, json={"team_id": b.team, "name": "T", "role_id": y}))

    def change(**body):
        return ok(client.patch(url, headers=admin_h, json=body))["role_id"]
    assert change(role_id=x) == x
    assert change(team_id=b.team) == x
    assert change(direct=True, workshop_id=a.shop) == x
    assert change(direct=True, plant_id=a.plant) == x
    assert change(direct=True, plant_id=other.plant) is None
    assert change(role_id=y) == y
    assert change(direct=True) is None
    denied(client.patch(url, headers=admin_h, json={"role_id": x}))
    assert change(team_id=a.team, role_id=x) == x
    assert change(team_id=other.team, role_id=y) == y
    assert change(team_id=a.team) is None
    team = person(b.team, x)
    shop = person(role=x, workshop_id=b.shop)
    inactive = person(role=x, department_id=b.dept)
    with SessionLocal.begin() as db:
        db.get(Worker, inactive.id).is_active = False
    r = client.patch(f"/api/roles/{x}", headers=admin_h, json={"revision": 1, "plant_id": other.plant})
    assert r.status_code == 409 and r.json()["detail"] == "role used outside this plant"
    with SessionLocal.begin() as db:
        db.get(Workshop, b.shop).plant = "market"
    with SessionLocal.begin() as db:
        assert db.get(Department, b.dept).plant_id == other.plant
        for worker in [team, shop, inactive, w]:
            assert db.get(Worker, worker.id).role_id is None
            assert db.scalar(select(AuditLog.id).where(AuditLog.entity == "worker",
                             AuditLog.entity_id == str(worker.id), AuditLog.field == "role_id", AuditLog.new_value.is_(None)))
    ok(client.patch(f"/api/roles/{x}", headers=admin_h, json={"revision": 1, "plant_id": other.plant}))


def test_import_does_not_assign_roles(client, factory):
    a, b, other, manager, _ = factory
    x = plant_role(client, a, "Local")["id"]
    y = plant_role(client, other, "Foreign")["id"]
    head = ["工号", "姓名", "角色编号", "role_id", "Role ID", "ID uloge"]
    row = ["test-01", "Example", x, y, x, y]
    for preview in (True, False):
        result = upload(client, at(manager.h, b), head, row, dry_run=preview)
        assert result["errors"] == ["unknown column: " + ", ".join(head[2:])]
        assert result["created"] == result["updated"] == 0
        result = upload(client, b.h, head, row, dry_run=preview)
        assert result["created"] == 1 and result["columns_added"] == head[2:]
    with SessionLocal() as db:
        worker = db.scalar(select(Worker).where(Worker.employee_no == row[0]))
        assert worker.role_id is None
    ok(client.patch(f"/api/workers/{worker.id}", headers=b.h, json={"role_id": x}))
    assert upload(client, b.h, head, [*row[:2], y, y, y, y])["updated"] == 1
    with SessionLocal() as db:
        assert db.get(Worker, worker.id).role_id == x


def test_old_column_named_role_id(client, factory):
    a, _, other, _, _ = factory
    foreign = plant_role(client, other, "Foreign")
    col = ok(client.post("/api/workers/fields", headers=a.h, json={"label": "Role ID"}))
    rows = [["Name", "Role ID"], ["Example", foreign["id"]]]
    assert upload(client, a.h, *rows)["created"] == 1
    with SessionLocal() as db:
        w = db.scalar(select(Worker).where(Worker.name == "Example", Worker.department_id == a.dept))
        assert w.role_id is None and w.extra[str(col["id"])] == str(foreign["id"])
