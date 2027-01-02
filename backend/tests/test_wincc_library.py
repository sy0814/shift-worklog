"""曲线组和模板共用的权限、接收范围和版本。只用虚构厂、账号和测点。"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import (AuditLog, Department, Plant, Role, User, WinccLibrary, WinccPoint, WinccSource,
                        Worker, Workshop)
from app.security import create_token
from app.wincc.health_templates import BUILTINS, Names, Template

URL = "/api/wincc/library"
DEMO = dict(name_zh="演示", name_en="Demo", name_sr="Primer")
PUMP = dict(kind="template", **BUILTINS["pump"])


@pytest.fixture
def site(rollback_case, admin_h):
    with SessionLocal.begin() as db:
        local = db.scalar(select(Plant).filter_by(code="concentrator"))
        other = Plant(code="demo_other", enabled=True, **DEMO)
        db.add(other)
        db.flush()
        workshop = Workshop(**DEMO)
        foreign = Workshop(plant=other.code, **DEMO)
        db.add_all([workshop, foreign])
        db.flush()
        dept = Department(code="DEMO-W", workshop_id=workshop.id, **DEMO)
        editor = Role(code="demo_editor", permissions={"wincc.edit": "all"}, **DEMO)
        viewer = Role(code="demo_viewer", permissions={"wincc.view": "all"}, **DEMO)
        none = Role(code="demo_none", permissions={}, **DEMO)
        outsider = Role(code="demo_other", plant_id=other.id, **DEMO)
        member = db.scalar(select(Role).filter_by(code="member"))
        member.permissions = {"wincc.view": "plant"}
        db.add_all([dept, editor, viewer, none, outsider])
        db.flush()

        def account(n, role, **place):
            person = Worker(name=f"示范人员{n}", role_id=role, **place)
            db.add(person)
            db.flush()
            u = User(username=f"demo_lib_{n}", password_hash="demo", full_name=person.name,
                     worker_id=person.id, role="staff")
            db.add(u)
            db.flush()
            return SimpleNamespace(id=u.id, worker=person.id, h={"Authorization": f"Bearer {create_token(u)}"})

        db.add_all([WinccSource(code=code, plant_id=pid, name="示例", allowed_ip="127.0.0.1")
                    for code, pid in [("L", local.id), ("F", other.id)]])
        a, b = [WinccPoint(source=code, item_id="DEMO_FLOW", kind="number") for code in ("L", "F")]
        db.add_all([a, b])
        db.flush()
        return SimpleNamespace(pid=local.id, other=other.id, shop=workshop.id, dept=dept.id, role=viewer.id,
                               member=member.id, outside_role=outsider.id, foreign=foreign.id,
                               owner=account(1, editor.id, department_id=dept.id),
                               editor=account(2, editor.id, department_id=dept.id),
                               reader=account(3, viewer.id, department_id=dept.id),
                               direct=account(4, viewer.id, workshop_id=workshop.id),
                               plant=account(5, viewer.id, plant_id=local.id),
                               remote=account(6, viewer.id, plant_id=other.id),
                               blocked=account(7, none.id, department_id=dept.id),
                               basic=account(8, None, department_id=dept.id),
                               remote_editor=account(9, editor.id, plant_id=other.id),
                               off=account(10, viewer.id, plant_id=local.id, is_active=False),
                               admin=SimpleNamespace(h=admin_h), point=a.id, remote_point=b.id)


def request(client, site, who, method="get", path="", status=200, plant=None, **kwargs):
    r = client.request(method, URL + path, headers=who.h, params={"plant_id": plant or site.pid,
                       **kwargs.pop("params", {})}, **kwargs)
    assert r.status_code == status, r.text
    return r.json() if status != 204 else None


def shared(client, site, who, kind="template", **kwargs):
    page = request(client, site, who, params=dict(kind=kind), **kwargs)
    return [x for x in page["items"] if not x["builtin"]]


def test_audience_intersection_named_and_visible_people(client, site):
    s = site
    people = request(client, s, s.owner, path="/people")
    users = {u["id"]: u for u in people["users"]}
    assert set(users) >= {s.owner.id, s.reader.id, s.direct.id, s.basic.id}
    assert not set(users) & {s.remote.id, s.off.id, s.blocked.id}
    assert users[s.reader.id] == dict(id=s.reader.id, workshop_id=s.shop, department_id=s.dept,
                                     name="示范人员3", role_id=s.role)
    assert users[s.basic.id]["role_id"] == s.member
    assert s.outside_role not in [r["id"] for r in people["roles"]]
    assert s.foreign not in [r["id"] for r in people["workshops"]]
    assert request(client, s, s.remote_editor, path="/people")["users"] == []
    request(client, s, s.reader, path="/people", status=403)
    request(client, s, s.reader, "post", json=PUMP, status=403)
    request(client, s, s.blocked, params={"kind": "template"}, status=403)
    assert not client.get("/api/wincc/meta", params={"plant_id": s.pid}, headers=s.reader.h).json()["health"]
    a = dict(workshops=[s.shop], roles=[s.role], users=[s.basic.id])
    item = request(client, s, s.owner, "post", json=PUMP | dict(audience=a))
    assert item["pushed"] and item["mine"] and item["can_edit"]
    assert client.get("/api/wincc/meta", params={"plant_id": s.pid}, headers=s.reader.h).json()["health"]
    for person in (s.reader, s.direct, s.basic):
        got, = shared(client, s, person)
        assert not got["can_edit"] and "audience" not in got and "owner" not in got
    for person in (s.editor, s.plant, s.remote):
        assert not shared(client, s, person)
    assert not shared(client, s, s.owner, plant=s.other)
    path = f"/{item['id']}"
    request(client, s, s.owner, "put", path, json=dict(rev=1, audience=dict(users=[s.reader.id])))
    assert shared(client, s, s.reader) and not shared(client, s, s.direct)
    request(client, s, s.owner, "put", path, json=dict(rev=2, audience=dict(roles=[s.role])))
    assert shared(client, s, s.plant) and not shared(client, s, s.remote)
    request(client, s, s.owner, "put", path, json=dict(rev=3, audience=dict(departments=[s.dept])))
    assert shared(client, s, s.basic) and not shared(client, s, s.direct)
    request(client, s, s.owner, "put", path, json=dict(rev=4, audience=dict(all=True)))
    assert shared(client, s, s.remote)
    request(client, s, s.blocked, params={"kind": "template"}, status=403)
    with SessionLocal.begin() as db:
        db.get(Role, s.role).permissions = {}
    request(client, s, s.reader, params={"kind": "template"}, status=403)


def test_only_owner_or_company_admin_on_published_items(client, site):
    s = site
    first = request(client, s, s.owner, "post", json=PUMP)
    path = f"/{first['id']}"
    assert not shared(client, s, s.admin)
    request(client, s, s.admin, "put", path, json=dict(rev=1, audience=dict(all=True)), status=404)
    request(client, s, s.admin, "delete", path, params=dict(rev=1), status=404)
    published = request(client, s, s.owner, "put", path, json=dict(rev=1, audience=dict(users=[s.editor.id])))
    assert (published["rev"], published["content_rev"]) == (2, 1)
    assert not shared(client, s, s.editor)[0]["can_edit"]
    request(client, s, s.editor, "put", path, json=dict(rev=2, audience=None), status=403)
    request(client, s, s.editor, "delete", path, params=dict(rev=2), status=403)
    request(client, s, s.owner, "delete", path, params=dict(rev=2), plant=s.other, status=404)
    got, = shared(client, s, s.admin)
    assert got["owner"] == "示范人员1" and got["can_delete"] and not got["mine"]
    edited = request(client, s, s.admin, "put", path, json=dict(rev=2, names=dict(sr="Пумпа")))
    assert edited["names"] == {"zh": "", "sr": "Pumpa", "en": ""} and edited["content_rev"] == 2
    request(client, s, s.owner, "put", path, json=dict(rev=2, names=dict(zh="旧")), status=409)
    request(client, s, s.admin, "put", path, json=dict(rev=3, audience=None))
    assert not shared(client, s, s.admin) and not shared(client, s, s.editor)
    assert shared(client, s, s.owner)[0]["rev"] == 4
    request(client, s, s.owner, "delete", path, params=dict(rev=4), status=204)
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).filter_by(entity="wincc_library", entity_id=str(first["id"]))
                          .order_by(AuditLog.id)).all()
        assert [log.action for log in logs] == ["create", "update", "update", "update", "delete"]
        assert all(log.extra["plant_id"] == s.pid for log in logs)
        assert "Pumpa" not in logs[-1].old_value


def test_stale_ids_never_widen_audience(client, site):
    s = site
    for a in ({}, dict(all=True, users=[s.reader.id]), dict(users=[s.remote.id]), dict(roles=[s.outside_role]),
              dict(users=[s.blocked.id]), dict(users=[s.off.id]), dict(workshops=[s.foreign]), dict(roles=[True])):
        request(client, s, s.owner, "post", json=PUMP | dict(audience=a), status=422)
    item = request(client, s, s.owner, "post", json=PUMP | dict(audience=dict(roles=[s.role])))
    path = f"/{item['id']}"
    gone = dict(workshops=[s.shop], departments=[], users=[], roles=[987654], all=False)
    with SessionLocal.begin() as db:
        db.get(WinccLibrary, item["id"]).audience = gone
    assert not shared(client, s, s.reader)
    request(client, s, s.owner, "put", path, json=dict(rev=1, audience=gone))
    request(client, s, s.owner, "put", path, json=dict(rev=2, audience=gone | dict(roles=[987655])), status=422)
    with SessionLocal.begin() as db:
        db.get(WinccLibrary, item["id"]).audience = gone | dict(workshops=[987654], roles=[s.role])
    assert not shared(client, s, s.reader)


def test_trends_and_private_copies(client, site):
    s = site
    body = dict(kind="trend", names=dict(zh="工况一"), data=dict(point_ids=[s.point], span=3600), audience=dict(all=True))
    for change in (dict(data=dict(point_ids=[s.remote_point], span=3600)), dict(names={}), dict(extra=1),
                   dict(data=dict(point_ids=[], span=3600)), dict(data=dict(point_ids=[s.point], span=1))):
        r = request(client, s, s.owner, "post", json=body | change, status=422)
        assert r["detail"] == "invalid library item"
    item = request(client, s, s.owner, "post", json=body)
    assert shared(client, s, s.reader, "trend")[0]["data"] == body["data"]
    url = "/api/wincc/trend-groups"
    params = dict(plant_id=s.pid)
    client.post(url, json=dict(name="自己的", **body["data"]), headers=s.reader.h, params=params).raise_for_status()
    request(client, s, s.admin, "delete", f"/{item['id']}", params=dict(rev=1), status=204)
    assert not shared(client, s, s.reader, "trend")
    assert client.get(url, headers=s.reader.h, params=params).json()["groups"][0]["point_ids"] == [s.point]


def test_builtins_and_reset(client, site):
    s = site
    originals = request(client, s, s.editor, params=dict(kind="template"))["items"]
    assert {r["ref"] for r in originals} == {"b:" + k for k in BUILTINS}
    assert request(client, s, s.reader, params=dict(kind="template"))["items"] == []
    for item in originals:
        assert item["builtin"] and not item["customized"] and not item["can_delete"]
        assert (item["id"], item["rev"], item["content_rev"]) == (None, 0, 1)
        assert item["can_edit"] == (item["ref"] != "b:ballmill")
        assert all(Names.model_validate(item["names"]).model_dump().values())
        data = Template.model_validate(item["data"]).model_dump()
        assert data == item["data"] and all(all(x["names"].values()) for x in data["items"] + data["diffs"])
    belt = BUILTINS["belt"]
    body = dict(rev=0, names=dict(en="Demo belt"), data=belt["data"])
    request(client, s, s.owner, "put", "/builtin/ballmill", json=body, status=404)
    path = "/builtin/belt"
    updated = request(client, s, s.owner, "put", path, json=body)
    assert updated["customized"] and updated["content_rev"] == 2 and not updated["can_delete"]
    request(client, s, s.owner, "put", path, json=body, status=409)
    request(client, s, s.editor, "delete", f"/{updated['id']}", params=dict(rev=1), status=404)
    assert request(client, s, s.owner, plant=s.other, params=dict(kind="template"))["items"] == originals
    restored = request(client, s, s.editor, "delete", path, params=dict(rev=1))
    assert restored == next(r for r in originals if r["ref"] == "b:belt")


def test_concurrent_updates_check_revision(client, admin_h):
    # 使用独立连接，不能共用 rollback_case 的单连接事务。
    item = client.post(URL, headers=admin_h, json=PUMP).json()
    path = URL + "/" + str(item["id"])

    def update(name):
        return client.put(path, json=dict(rev=item["rev"], names=dict(zh=name)), headers=admin_h).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(update, ("示例一", "示例二"))) == [200, 409]
    assert client.delete(path, headers=admin_h, params=dict(rev=1)).status_code == 409
    assert client.delete(path, headers=admin_h, params=dict(rev=2)).status_code == 204


def test_library_size_and_template_validation(client, site):
    s = site
    item = PUMP["data"]["items"][0]
    valid = dict(items=[item], diffs=[])
    for change in (dict(key="x" * 19), dict(key="X"), dict(names=dict(zh=" ")), dict(names=dict(en="x" * 61)),
                   dict(unit="u" * 13), dict(low=item["high"]), dict(tol=51), dict(judge="fall", limit=0),
                   dict(judge="unknown"), dict(min_delta=-1), dict(kind="bool", group="state", judge="rise", limit=5),
                   dict(extra=1), dict(words=["x"] * 9), dict(words=["x" * 41])):
        request(client, s, s.owner, "post", json=PUMP | dict(data=dict(items=[item | change])), status=422)
    diff = dict(key="range", names=dict(en="Range"), group="motor", op="spread", of=[item["key"]])
    for data in (valid | dict(unknown=True), dict(items=[]), dict(items=[item, item]),
                 dict(items=[item | dict(key=f"k{i}") for i in range(5)]),
                 valid | dict(diffs=[diff]), valid | dict(diffs=[diff | dict(op="diff", of=["a", "b"])])):
        request(client, s, s.owner, "post", json=PUMP | dict(data=data), status=422)
    with SessionLocal.begin() as db:
        db.add_all(WinccLibrary(plant_id=s.pid, kind="template", names=dict(zh=f"测试{i}"), data=valid,
                                owner_id=s.owner.id, updated_by=s.owner.id) for i in range(100))
    assert request(client, s, s.owner, "post", json=PUMP, status=409)["detail"] == "too many library items"
    request(client, s, s.owner, "post", json=PUMP, plant=s.other)
    request(client, s, s.owner, "post", json=dict(kind="trend", names=dict(zh="测试"),
                                                  data=dict(point_ids=[s.point], span=3600)))
