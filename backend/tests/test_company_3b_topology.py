"""两个厂版本号、设备编号、照片编号和原文相同时仍然互相独立。"""
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import assistant, permissions, security, topology_store
from app.db import SessionLocal
from app.models import AiQuestion, AuditLog, Plant, Role, User, utcnow
from .test_account_limits import custom, names, ok
from .test_camera_topology import _jpeg
from .test_plant_scope import at, denied, factory, person
from .test_topology import _full

NET = "/api/topology"
CAM = "/api/camera-topology"


def data(name):
    ledger = _full()
    ledger["sheets"]["devices"]["rows"][0]["备注"] = name
    return ledger


def photo(client, h, pid, color, photo_id="D01"):
    return client.put(f"{CAM}/photos/{photo_id}", headers=h, params={"plant_id": pid},
                      files={"file": ("demo.jpg", _jpeg(color), "image/jpeg")})


def camera(name):
    return dict(nodes=[dict(id="D01", code="D01", parent=None, ip="", name=name, en=name, sr=name, photoRefs=["D01"])],
                texts={"相同": dict(source_lang="zh", zh="相同", sr=name, en=name)})


def test_single_plant_ignores_unavailable_department(client, admin_h, rollback_case, monkeypatch):
    pid = ok(client.get(NET, headers=admin_h))["plant_id"]
    dept = ok(client.post("/api/departments", headers=admin_h, json=names("Second")))["id"]
    worker = person(1, custom(client, admin_h, **{"ai.ask": "dept", "topology.edit": "all", "camera.edit": "all"}))
    monkeypatch.setattr(assistant, "ask", lambda ctx, *_: ("Demo", 1))
    for version, header in enumerate((str(dept), "999999")):
        h = worker.h | {"X-Department": header}
        for url, body in [(NET, dict(data=data("Test"))), (CAM, dict(nodes=[]))]:
            assert ok(client.get(url, headers=h))["plant_id"] == pid
            assert ok(client.put(url, headers=h, json=body | dict(base_version=version)))["version"] == version + 1
            assert client.get(url, headers=h, params={"plant_id": pid + 1}).status_code == 409
            assert client.put(url, headers=h, json=body | dict(plant_id=pid + 1, base_version=version + 1)).status_code == 409
        assert ok(client.post("/api/assistant/ask", headers=h, json={"question": "Demo"}))["answer"] == "Demo"
    stale = admin_h | {"X-Department": "999999"}
    assert ok(client.get("/api/analysis/schedule", headers=stale))["plant_id"] == pid
    assert ok(client.get("/api/analysis", headers=stale)) == []


def test_single_plant_company_staff_history_and_rating(client, admin_h, rollback_case, monkeypatch):
    role = custom(client, admin_h, **{"ai.ask": "dept"})
    direct, other = person(role=role), person(role=role)
    monkeypatch.setattr(assistant, "ask", lambda ctx, *_: ("Demo", 1))
    api = "/api/assistant"
    pid = ok(client.get(NET, headers=admin_h))["plant_id"]
    qid = ok(client.post(api + "/ask", headers=direct.h, json={"question": "Demo"}))["id"]
    row, = ok(client.get(api + "/history", headers=direct.h))
    assert row["id"] == qid and row["plant_id"] == pid
    rating = f"{api}/{qid}/rating"
    assert client.post(rating, headers=direct.h, json={"rating": 1}).status_code == 204
    assert ok(client.get(api + "/history", headers=direct.h))[0]["rating"] == 1
    assert ok(client.get(api + "/history", headers=other.h)) == []
    assert client.post(rating, headers=other.h, json={"rating": -1}).status_code == 404
    history = [{"id": qid, "role": "assistant", "content": "Demo"}]
    ok(client.post(api + "/ask", headers=direct.h, json={"question": "More", "history": history}))
    with SessionLocal() as db:
        second = db.scalar(select(Plant.id).where(Plant.code == "mining"))
    person(plant_id=second)
    assert ok(client.get(api + "/history", headers=direct.h)) == []
    assert client.post(rating, headers=direct.h, json={"rating": -1}).status_code == 404


@pytest.mark.parametrize("url,module", [(NET, "topology"), (CAM, "camera")])
def test_maps(client, admin_h, factory, url, module):
    a, b, other, manager, _ = factory
    h = at(manager.h, b)
    assert client.get(url, headers=admin_h).status_code == 409
    assert ok(client.get(url, headers=h))["plant_id"] == a.plant
    assert ok(client.get(url, headers=admin_h, params={"plant_id": other.plant}))["version"] == 0
    for unit, name in [(a, "A"), (other, "B")]:
        if url == CAM:
            ok(photo(client, unit.h, unit.plant, "red" if unit == a else "blue"))
            body = camera(name)
        else:
            body = dict(data=data(name), template=name)
        save = body | dict(plant_id=unit.plant, base_version=0)
        assert ok(client.put(url, headers=unit.h, json=save))["version"] == 1
        assert client.put(url, headers=unit.h, json=save).status_code == 409
        assert client.put(url, headers=unit.h, json=body | dict(base_version=1)).status_code == 409
        wrong = save | dict(plant_id=other.plant if unit == a else a.plant, base_version=1)
        assert client.put(url, headers=unit.h, json=wrong).status_code == 409
    assert client.put(url + f"?plant_id={a.plant}", headers=admin_h, json=wrong | {"plant_id": other.plant}).status_code == 409
    for path in ["", "/versions", "/versions/1"] + (["/template"] if url == NET else []):
        denied(client.get(url + path, headers=manager.h, params={"plant_id": other.plant}))
    own = ok(client.get(url, headers=h))
    assert own["can_edit"] and own["can_export"] and own["can_import"]
    assert own["plant_id"] == a.plant and own["version"] == 1
    assert ok(client.get(url + "/versions", headers=h))[0]["version"] == 1
    before = ok(client.get(url + "/versions/1", headers=h))
    if url == CAM:
        assert before["nodes"][0]["name"] == "A" and own["texts"]["相同"]["en"] == "A"
        assert ok(client.get(url, headers=other.h))["texts"]["相同"]["en"] == "B"
    else:
        assert before["data"]["sheets"]["devices"]["rows"][0]["备注"] == "A"
        assert ok(client.get(url + "/template", headers=h)) == {"template": "A"}
    denied(client.put(url, headers=manager.h, json=body | dict(plant_id=other.plant, base_version=1)))
    for operation in (["json", "import", "backup"] if url == CAM else ["xlsx", "import"]):
        body = {"kind": module + "_" + operation}
        denied(client.post("/api/transfers", headers=manager.h, json=body | {"plant_id": other.plant}))
        assert client.post("/api/transfers", headers=h, json=body).status_code == 409
        ok(client.post("/api/transfers", headers=h, json=body | {"plant_id": a.plant}))
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.entity.in_(("topology", "camera_topology", "camera_photo")))).all()
        assert logs and all(r.extra["plant_id"] in (a.plant, other.plant) for r in logs)
        assert all(r.extra["plant_id"] == a.plant for r in logs if r.user_id == manager.uid)
    denied(client.get("/api/audit", headers=h))
    denied(client.get("/api/audit/detail?ids=1", headers=h))


def test_photos_only_in_their_plant(client, factory):
    a, _, other, manager, rid = factory
    h = manager.h
    red = ok(photo(client, h, a.plant, "red"))["url"]
    blue = ok(photo(client, other.h, other.plant, "blue"))["url"]
    ok(photo(client, other.h, other.plant, "blue", "D02"))
    denied(photo(client, h, other.plant, "green"))
    assert client.get(red, headers=h).content == _jpeg("red")
    assert client.get(blue, headers=other.h).content == _jpeg("blue")
    for url in [red, red + "&thumb=1"]:
        assert client.get(url).status_code == 404
        assert client.get(url.replace(f"plant_id={a.plant}", f"plant_id={other.plant}"), headers=h).status_code == 404
    assert client.get(blue, headers=h).status_code == 404
    assert set(ok(client.get(CAM, headers=h))["photos"]) == {"D01"}  # 尚未保存过图
    denied(client.post(CAM + "/translate", headers=h, json={"text": "柜", "plant_id": other.plant}))
    body = camera("A") | dict(plant_id=a.plant, base_version=0)
    body["nodes"][0]["photoRefs"] = ["D02"]
    missing = client.put(CAM, headers=h, json=body)
    body["nodes"][0]["photoRefs"] = ["D03"]
    assert missing.status_code == 422 and missing.json() == client.put(CAM, headers=h, json=body).json()
    with SessionLocal.begin() as db:
        db.get(Role, rid).permissions = {"camera.edit": "none", "camera.view": "none"}
    assert client.get(red, headers=h).status_code == 404


def test_new_division_with_direct_staff_only(client, admin_h, rollback_case):
    home = ok(client.get(CAM, headers=admin_h))["plant_id"]
    link = ok(photo(client, admin_h, home, "red"))["url"]
    # 旧网页直接把返回的签名链接给 img，原图、缩略图都没有登录头。
    for src in (link, link + "&thumb=1"):
        response = client.get(src)
        assert response.status_code == 200 and response.headers["cache-control"] == "private, max-age=43200"
    another = person(1)
    other_url = ok(client.get(CAM, headers=another.h))["photos"]["D01"]["url"]
    assert link != other_url and client.get(other_url).content == _jpeg("red")
    old = security.jwt.encode({"camera": "D01", "exp": utcnow() + timedelta(minutes=5)},
                              security.get_settings().secret_key + ":camera-photo", algorithm=security.ALGORITHM)
    old_link = f"{CAM}/photos/D01?t={old}"
    assert client.get(old_link).content == client.get(old_link, headers=admin_h).content == _jpeg("red")
    with SessionLocal() as db:
        pid = db.scalar(select(Plant.id).where(Plant.code == "mining"))
    staff = person(role=custom(client, admin_h, **{"camera.edit": "all"}), plant_id=pid)
    assert ok(client.get(CAM, headers=staff.h))["plant_id"] == pid
    assert client.put(CAM, headers=staff.h, json=dict(base_version=0, nodes=[])).status_code == 409
    assert client.get(link).status_code == 404
    assert client.get(old_link).status_code == client.get(old_link, headers=admin_h).status_code == 404
    assert client.get(link, headers=staff.h).status_code == 404
    assert client.get(link, headers=admin_h).content == _jpeg("red")


def test_history_and_transfer_requirements(client, admin_h, factory, monkeypatch):
    a, _, other, manager, rid = factory
    monkeypatch.setattr(topology_store, "KEEP", 1)
    monkeypatch.setattr("app.routers.camera_topology.KEEP", 2)
    for u in (a, other):
        ok(photo(client, u.h, u.plant, "red"))
        for i in range(3 if u is a else 1):
            common = dict(plant_id=u.plant, base_version=i)
            ok(client.put(NET, headers=u.h, json=common | dict(data=data(str(i)))))
            ok(client.put(CAM, headers=u.h, json=common | camera(str(i)) | dict(separate=True)))
    for url in (NET, CAM):
        assert [v["version"] for v in ok(client.get(url + "/versions", headers=other.h))] == [1]
        assert client.get(url + "/versions/1", headers=manager.h).status_code == 404
    with SessionLocal.begin() as db:
        r = db.get(Role, rid)
        r.permissions = r.permissions | {"topology.view": "all", "camera.view": "all"}
    for url in (NET, CAM):
        target = f"{url}?plant_id={other.plant}"
        got = ok(client.get(target, headers=manager.h))
        assert not any(got[key] for key in ("can_export", "can_import", "can_edit"))
    denied(client.post("/api/transfers", headers=manager.h, json=dict(kind="camera_json", plant_id=other.plant)))
    denied(client.post(NET + "/cable-numbers/preview", headers=manager.h,
                       json=dict(data=data("A"), plant_id=other.plant)))
    direct = person(role=rid, plant_id=a.plant)
    assert ok(client.get(NET, headers=direct.h))["plant_id"] == a.plant
    nobody = person(role=custom(client, admin_h, **{"topology.view": "plant"}))
    denied(client.get(NET, headers=nobody.h, params={"plant_id": a.plant}))


def test_network_ai_rechecks_plant_permission_and_changes(client, factory, monkeypatch):
    a, _, other, manager, rid = factory
    h = manager.h
    for u, name in [(a, "Local"), (other, "Remote")]:
        ok(client.put(NET, headers=u.h, json=dict(base_version=0, plant_id=u.plant, data=data(name))))

    def ask(ctx, question, history):
        assert "Local" in assistant.run_tool(ctx, "network_device", json.dumps({"device": "甲区/1#柜/1#交换机"}))
        result = assistant.tool_propose_network_changes(ctx, [dict(action="update", item="link", target="T-001",
                                                                    values={"a_port": question})])
        assert result["accepted"]
        return "Local", 1

    monkeypatch.setattr(assistant, "ask", ask)
    def propose(port):
        result = ok(client.post("/api/assistant/ask", headers=h, json=dict(question=port, plant_id=a.plant)))
        assert result["proposal"]["plant_id"] == result["sources"][0]["plant_id"] == a.plant
        assert "base_version" not in result["proposal"]
        return f"/api/assistant/{result['id']}/proposal"

    url = propose("6")
    confirm = dict(accept=True, plant_id=a.plant)
    assert client.post(url, headers=h, json=confirm | dict(plant_id=other.plant)).status_code == 409
    assert client.post(url, headers=h, json=dict(accept=True)).status_code == 409
    ok(client.put(NET, headers=other.h, json=dict(base_version=1, plant_id=other.plant, data=data("Other"))))
    assert ok(client.post(url, headers=h, json=confirm))["version"] == 2
    url = propose("5")
    ledger = ok(client.get(NET, headers=h))["data"]
    ledger["sheets"]["devices"]["rows"][-1]["备注"] = "Other edit"
    ok(client.put(NET, headers=h, json=dict(base_version=2, plant_id=a.plant, data=ledger)))
    assert ok(client.post(url, headers=h, json=confirm))["version"] == 4
    ledger = ok(client.get(NET, headers=h))["data"]
    assert ledger["sheets"]["devices"]["rows"][-1]["备注"] == "Other edit"
    assert ledger["sheets"]["links"]["rows"][0]["A端端口"] == "05口"
    url = propose("6")
    ledger["sheets"]["links"]["rows"][0]["A端端口"] = "04口"
    ok(client.put(NET, headers=h, json=dict(base_version=4, plant_id=a.plant, data=ledger)))
    assert client.post(url, headers=h, json=confirm).status_code == 409
    assert ok(client.get(NET, headers=h))["version"] == 5
    url = propose("6")
    with SessionLocal.begin() as db:
        r = db.get(Role, rid)
        r.permissions = r.permissions | {"topology.edit": "none"}
        user = db.get(User, manager.uid)
        ctx = assistant.Ctx(db, user, permissions.who(db, user), a.dept, "zh", plant_id=other.plant)
        assert "permission" in assistant.tool_network_overview(ctx)["note"]
        assert db.scalar(select(AiQuestion.topology_plant_id).where(AiQuestion.user_id == manager.uid)) == a.plant
    denied(client.post(url, headers=h, json=confirm))
    with SessionLocal.begin() as db:
        r = db.get(Role, rid)
        r.permissions = r.permissions | {"topology.view": "none"}
    assert ok(client.get("/api/assistant/history", headers=h)) == []
    denied(client.post(url, headers=h, json=dict(accept=False, plant_id=a.plant)))


def test_followups_keep_network_visibility(client, admin_h, factory, monkeypatch):
    a, _, other, manager, rid = factory
    ok(client.put(NET, headers=a.h, json=dict(base_version=0, plant_id=a.plant, data=data("Local"))))
    calls = []

    def ask(ctx, question, history):
        calls.append(history)
        if not history:
            assistant.run_tool(ctx, "network_overview", "{}")
        return "Demo", 1

    monkeypatch.setattr(assistant, "ask", ask)
    api = "/api/assistant/ask"
    body = dict(question="Demo", plant_id=a.plant)
    qid = ok(client.post(api, headers=manager.h, json=body))["id"]
    body["history"] = [dict(id=qid, role="assistant", content="Demo")]
    ok(client.post(api, headers=manager.h, json=body))
    assert "id" not in calls[1][0]
    assert client.post(api, headers=admin_h, json=body | dict(plant_id=other.plant)).status_code == 409
    assert len(ok(client.get("/api/assistant/history", headers=manager.h))) == 2
    with SessionLocal.begin() as db:
        r = db.get(Role, rid)
        r.permissions = r.permissions | {"topology.view": "none"}
    assert not ok(client.get("/api/assistant/history", headers=manager.h))
    assert client.post(api, headers=manager.h, json=body).status_code == 409
    assert len(calls) == 2
