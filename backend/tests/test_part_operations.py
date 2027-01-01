"""设备部件的主要技术参数、批量操作。"""
import json

from sqlalchemy import select

from app import translation_service
from app.db import SessionLocal
from app.models import AuditLog, EquipmentPart, EquipmentPoint

from .test_equipment_parts import edit, part
from .test_equipment_points import points  # noqa: F401
from .test_equipment_stats import eq
from .test_spare_issues import user_headers
from .test_spares import spare_workshop  # noqa: F401
from .test_translation import new_task


def test_created_id_is_ours_even_if_another_part_arrives(client, admin_h, monkeypatch):
    eid = eq(client, admin_h, "CREATE-ID", "测试样机")
    part(client, admin_h, eid, {"zh": "原有部件"})
    url = f"/api/equipment/{eid}/parts"

    def add_another(_pid):
        # 模拟本次提交后、生成完整列表前，另一位用户又添加了一条。
        with SessionLocal.begin() as db:
            db.add(EquipmentPart(equipment_id=eid, name_zh="后来新增", sort_order=99))

    monkeypatch.setattr(translation_service, "enqueue_part", add_another)
    response = client.post(url, headers=admin_h, json={"name": {"zh": "本次新增"}})
    assert response.status_code == 201
    rows = response.json()
    assert rows == client.get(url, headers=admin_h).json()
    assert [r["name"]["zh"] for r in rows] == ["原有部件", "本次新增", "后来新增"]
    assert response.headers["X-Created-Id"] == str(rows[1]["id"])
    rejected = client.post(url, headers=admin_h, json={"name": {}})
    assert rejected.status_code == 400 and "X-Created-Id" not in rejected.headers


def test_parameters(client, admin_h):
    src = eq(client, admin_h, "PARAM-A", "样机甲")
    dst = eq(client, admin_h, "PARAM-B", "样机乙")
    url = f"/api/equipment/{src}/parts"
    original = "24 V\n0.5 A"
    body = {"name": {"zh": "样件"}, "technical_parameters": original}
    assert client.post(url, headers=admin_h, json=body | {"technical_parameters": "x" * 10001}).status_code == 422
    added = client.post(url, headers=admin_h, json=body).json()[0]
    pid = added["id"]
    assert added["technical_parameters"] == original
    copied = client.post(f"/api/equipment/{dst}/parts/copy", headers=admin_h, json={"equipment_id": src}).json()
    assert copied[0]["technical_parameters"] == original
    assert part(client, admin_h, src, {"zh": "空白样件"})["technical_parameters"] == ""

    def change(**kwargs):
        return client.patch(f"{url}/{pid}", headers=admin_h, json=kwargs)

    assert change(model="M").json()[0]["technical_parameters"] == original
    assert change(technical_parameters="x" * 10001).status_code == 422
    clear = change(technical_parameters="", expected={"technical_parameters": original})
    assert clear.json()[0]["technical_parameters"] == ""
    assert change(technical_parameters="x", expected={"technical_parameters": original}).status_code == 409
    undo = f"/api/undo/part/{pid}/" + clear.headers["X-Change-Id"]
    assert client.get(undo, headers=admin_h).json()["changes"] == [
        {"field": "technical_parameters", "old": "", "new": original}]
    assert client.post(undo, headers=admin_h).is_success
    assert client.get(url, headers=admin_h).json()[0]["technical_parameters"] == original
    saved = change(technical_parameters="1 V")
    assert change(technical_parameters="2 V").is_success
    assert client.post(f"/api/undo/part/{pid}/" + saved.headers["X-Change-Id"], headers=admin_h).status_code == 409
    with SessionLocal() as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.entity == "equipment_part",
                                                 AuditLog.entity_id == str(pid)).order_by(AuditLog.id)).all()
        assert json.loads(rows[0].new_value)["technical_parameters"] == original
        assert any(r.field == "technical_parameters" and r.action == "undo" and r.new_value == original for r in rows)


def test_batch(client, admin_h, leader_h, points):  # noqa: F811
    eid = eq(client, admin_h, "BATCH-1", "测试泵")
    a, b, c, d = [part(client, admin_h, eid, {"zh": name})["id"] for name in ("转子", "机壳", "电缆", "叶轮")]
    edit(client, leader_h, new_task(client, leader_h, equipment_id=eid)["id"], equipment_part_id=a)
    with SessionLocal.begin() as db:
        db.add(EquipmentPoint(equipment_id=eid, part_id=b, point_id=points["run"]))
    url = f"/api/equipment/{eid}/parts/batch"

    def batch(action, ids, done, skipped):
        r = client.post(url, headers=leader_h, json={"ids": ids, "action": action})
        assert r.status_code == 200, r.text
        assert "X-Change-Id" not in r.headers
        out = r.json()
        assert out["done"] == done
        assert out["skipped"] == [{"id": i, "reason": why} for i, why in skipped]
        assert out["parts"] == client.get(url.removesuffix("/batch"), headers=leader_h).json()
        return {p["id"]: p for p in out["parts"]}

    rows = batch("deactivate", [a, b, c], 2, [(c, "unused")])
    assert not rows[a]["is_active"] and not rows[b]["is_active"] and rows[c]["is_active"]
    batch("deactivate", [a], 0, [(a, "same")])
    rows = batch("reactivate", [c, b, a], 2, [(c, "same")])
    assert all(row["is_active"] for row in rows.values())
    assert batch("no_spare", [a, a], 1, [])[a]["no_spare"]
    batch("no_spare", [b, a], 1, [(a, "same")])
    assert not batch("need_spare", [b, d], 1, [(d, "same")])[b]["no_spare"]
    assert set(batch("delete", [c, a, b], 1, [(a, "used"), (b, "used")])) == {a, b, d}
    with SessionLocal() as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.entity == "equipment_part",
            AuditLog.entity_id.in_(list(map(str, (a, b, c, d)))), AuditLog.action.in_(["delete", "update"]))).all()
        assert len(rows) == 8 and all("change" not in (row.extra or {}) for row in rows)
        assert any(row.action == "delete" and row.entity_id == str(c) for row in rows)


def test_batch_scope_and_validation(client, admin_h, spare_workshop):  # noqa: F811
    w = spare_workshop
    eid = w["equipment"]["id"]
    other = eq(client, w["h"], "BATCH-2", "测试电机")
    a, b = [part(client, w["h"], i, {"zh": "电缆"})["id"] for i in (eid, other)]
    url = f"/api/equipment/{eid}/parts"

    def batch(ids, h=w["h"], action="delete"):
        return client.post(url + "/batch", headers=h, json={"ids": ids, "action": action})

    assert batch([a], user_headers(client, w, admin_h)).status_code == 403
    assert batch([a, b]).status_code == 404
    assert batch([a, 999999]).status_code == 404
    assert batch([]).status_code == batch([a] * 501).status_code == batch([a], action="unknown").status_code == 422
    assert batch([True]).status_code == 422
    assert [p["id"] for p in client.get(url, headers=w["h"]).json()] == [a]
