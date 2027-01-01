"""设备部件 ↔ 备件打通（用户 2026-12-15）：型号 + 厂家一样就是同一种；图片共用；对不上的在异常提醒里报。"""
import io
from uuid import uuid4

from PIL import Image
from sqlalchemy import event, insert

from app.db import SessionLocal
from app.models import SparePart

from .test_spares import BASE, api_part, api_receive, spare_workshop  # noqa: F401
from .test_spare_issue_permissions import role_headers, workshop
from .test_spare_issues import check, issues


def png():
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


def add_part(client, w, **fields):
    eid = w["equipment"]["id"]
    response = client.post(f"/api/equipment/{eid}/parts", headers=w["h"],
                           json={"name": {"zh": "部件 " + uuid4().hex[:6]}, **fields})
    assert response.status_code == 201, response.text
    return response.json()[-1]


def parts(client, w):
    response = client.get(f"/api/equipment/{w['equipment']['id']}/parts", headers=w["h"])
    assert response.status_code == 200, response.text
    return {p["id"]: p for p in response.json()}


def codes(client, w):
    return {(r["raw"].get("object_type"), r["raw"].get("object_id"), r["raw"].get("check_code")): r
            for r in issues(client, w) if r["origin"] == "self_check" and r["status"] == "open"}


def test_same_model_filters_and_scope(client, spare_workshop, admin_h):  # noqa: F811
    w = spare_workshop
    target = "Tß-\t2 3"
    b = api_part(client, w, code="B", model="tSS-\u00a02\n3", manufacturer="Maker B", minimum_qty=3)["id"]
    stocked = api_part(client, w, code="A", model="Tß-2\u30003", equipment_ids=[])
    api_receive(client, w, stocked)
    a = stocked["id"]
    c = api_part(client, w, code="C", model=target, is_active=False)["id"]
    api_part(client, w, code="D", model="TSS-230")
    api_part(client, w, code="E", model="TSS.23")
    api_part(client, w, code="F", model="N/A")
    api_part(client, workshop(client, admin_h), model=target)

    def matches(**params):
        response = client.get(BASE, headers=w["h"], params={"same_model": target, **params})
        assert response.status_code == 200, response.text
        data = response.json()
        return data["total"], [row["id"] for row in data["items"]]

    assert matches() == (2, [a, b])
    assert matches(page=2, page_size=1) == (2, [b])
    assert matches(page=3, page_size=1) == (2, [])
    assert matches(include_inactive=True) == (3, [a, b, c])
    assert matches(q="Maker B", equipment_id=w["equipment"]["id"], stock_status="low") == (1, [b])
    assert matches(incomplete="manufacturer", stock_status="in_stock") == (1, [a])
    assert matches(equipment_id=w["equipment"]["id"], stock_status="in_stock") == (0, [])
    for value in ("", " \t", "-", "—", " N/a ", "未知", "待确认", "未填写"):
        assert matches(same_model=value) == (0, [])
    assert client.get(BASE, headers=w["h"]).json()["total"] == 5
    assert matches(same_model="a" * 200) == (0, [])
    assert client.get(BASE, headers=w["h"], params={"same_model": "a" * 201}).status_code == 422
    denied = role_headers(client, w, admin_h, **{"spare.view": "none"})
    for value in (target, "-"):
        assert client.get(BASE, headers=denied, params={"same_model": value}).status_code == 403


def test_same_model_scans_past_first_batch_but_loads_only_current_page(client, spare_workshop):  # noqa: F811
    w = spare_workshop
    uid = client.get("/api/auth/me", headers=w["h"]).json()["id"]
    with SessionLocal.begin() as db:
        db.execute(insert(SparePart), [
            dict(department_id=w["id"], code=f"Z{i:04}", name_zh="虚构备件", created_by=uid, updated_by=uid,
                 model="AB 123" if i in (0, 1001, 1002) else "AB 123-X") for i in range(1003)])
    loaded = []

    def record(part, _context):
        loaded.append(part.code)

    event.listen(SparePart, "load", record)
    try:
        response = client.get(BASE, headers=w["h"], params={"same_model": "ab123", "page_size": 1, "page": 2})
    finally:
        event.remove(SparePart, "load", record)
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 3
    assert [row["code"] for row in response.json()["items"]] == loaded == ["Z1001"]


def test_match_by_model_and_manufacturer_and_share_photo(client, spare_workshop):
    w = spare_workshop
    spare = api_part(client, w, model="6ES7 321-1BL00-0AA0", manufacturer="Siemens")
    assert client.post(f"{BASE}/{spare['id']}/photo", headers=w["h"],
                       files={"file": ("a.png", png(), "image/png")}).status_code == 200
    same = add_part(client, w, model="6es7321-1bl00-0aa0", manufacturer=" siemens ")  # 大小写、空格不算
    no_maker = add_part(client, w, model="6ES7 321-1BL00-0AA0")                      # 没填厂家：只看型号
    other_maker = add_part(client, w, model="6ES7 321-1BL00-0AA0", manufacturer="ABB")
    placeholder = add_part(client, w, model="待确认")
    rows = parts(client, w)
    assert [s["id"] for s in rows[same["id"]]["spares"]] == [spare["id"]]
    assert [s["id"] for s in rows[no_maker["id"]]["spares"]] == [spare["id"]]
    assert rows[other_maker["id"]]["spares"] == [] and rows[placeholder["id"]]["spares"] == []
    # 部件没传图片 → 用备件的图片，不能当成自己的删掉
    assert rows[same["id"]]["photo_from_spare"] and f"/api/spares/{spare['id']}/photo" in rows[same["id"]]["photo_url"]
    assert client.get(rows[same["id"]]["photo_url"]).status_code == 200
    assert rows[other_maker["id"]]["photo_url"] is None
    # 备件这边：用在哪些部件上
    detail = client.get(f"{BASE}/{spare['id']}", headers=w["h"]).json()
    assert {u["part_id"] for u in detail["used_in"]} == {same["id"], no_maker["id"]}
    assert not detail["photo_from_part"]
    listed = client.get(BASE, headers=w["h"]).json()["items"]
    assert {u["part_id"] for u in next(p for p in listed if p["id"] == spare["id"])["used_in"]} == {same["id"], no_maker["id"]}


def test_spare_uses_part_photo(client, spare_workshop):
    w = spare_workshop
    part = add_part(client, w, model="MX-" + uuid4().hex[:6], manufacturer="ACME")
    eid = w["equipment"]["id"]
    assert client.post(f"/api/equipment/{eid}/parts/{part['id']}/photo", headers=w["h"],
                       files={"file": ("a.png", png(), "image/png")}).status_code == 200
    spare = api_part(client, w, model=part["model"], manufacturer="acme")
    assert spare["photo_from_part"] and f"/parts/{part['id']}/photo" in spare["photo_url"]
    assert parts(client, w)[part["id"]]["photo_from_spare"] is False


def test_self_check_reports_unmatched_parts_and_spares(client, spare_workshop):
    w = spare_workshop
    lonely = add_part(client, w, model="LONE-" + uuid4().hex[:6], manufacturer="X")
    no_model = add_part(client, w)
    roller = add_part(client, w, no_spare=True)           # 滚筒这类：勾了「不需要备件」
    orphan = api_part(client, w, model="ORPHAN-" + uuid4().hex[:6], equipment_ids=[])
    matched = api_part(client, w, model=lonely["model"], manufacturer="X")
    check(client, w)
    found = codes(client, w)
    assert ("equipment_part", lonely["id"], "no_spare") not in found      # 有对应备件了
    assert ("equipment_part", no_model["id"], "no_model") in found
    assert not any(k[1] == roller["id"] and k[0] == "equipment_part" for k in found)
    assert ("part", orphan["id"], "no_part") in found
    assert ("part", matched["id"], "no_part") not in found
    row = found[("equipment_part", no_model["id"], "no_model")]
    assert row["equipment_id"] == w["equipment"]["id"] and row["raw"]["part_name"]["zh"].startswith("部件")
    # 停用备件 → 部件重新报「没有对应的备件」；勾「不需要备件」→ 自检关掉
    assert client.patch(f"{BASE}/{matched['id']}", headers=w["h"], json={"is_active": False}).status_code == 200
    check(client, w)
    assert ("equipment_part", lonely["id"], "no_spare") in codes(client, w)
    eid = w["equipment"]["id"]
    assert client.patch(f"/api/equipment/{eid}/parts/{lonely['id']}", headers=w["h"], json={"no_spare": True}).status_code == 200
    assert client.patch(f"/api/equipment/{eid}/parts/{no_model['id']}", headers=w["h"],
                        json={"model": "NM-1", "manufacturer": "Y"}).status_code == 200
    api_part(client, w, model="nm-1", manufacturer="y")
    check(client, w)
    left = codes(client, w)
    assert ("equipment_part", lonely["id"], "no_spare") not in left
    assert ("equipment_part", no_model["id"], "no_model") not in left
    got = parts(client, w)[no_model["id"]]
    assert got["manufacturer"] == "Y" and got["model"] == "NM-1"


def test_decommissioned_equipment_needs_manual_unlink_with_note(client, spare_workshop, admin_h):
    w = spare_workshop
    eid = w["equipment"]["id"]
    model = "OLD-" + uuid4().hex[:6]
    add_part(client, w, model=model)
    spare = api_part(client, w, model=model)
    check(client, w)
    assert not any(k[1] == spare["id"] for k in codes(client, w))
    # 设备取消了，备件还在
    assert client.patch(f"/api/equipment/{eid}", headers=w["h"], json={"is_active": False}).status_code == 200
    check(client, w)
    found = codes(client, w)
    assert ("part", spare["id"], "no_part") in found and ("part", spare["id"], "equipment_mapping") in found
    # 一直报，直到人工「取消关联并备注」
    check(client, w)
    assert ("part", spare["id"], "no_part") in codes(client, w)
    assert client.post(f"{BASE}/{spare['id']}/unlink", headers=w["h"], json={"note": "   "}).status_code == 400
    assert client.post(f"{BASE}/{spare['id']}/unlink", headers=w["h"], json={}).status_code == 422
    done = client.post(f"{BASE}/{spare['id']}/unlink", headers=w["h"], json={"note": "该设备已取消"})
    assert done.status_code == 200, done.text
    assert done.json()["equipment_ids"] == [] and done.json()["no_part_note"] == "该设备已取消"
    rows = [r for r in issues(client, w) if r["spare_id"] == spare["id"] and r["origin"] == "self_check"]
    assert rows and all(r["status"] == "resolved" and "该设备已取消" in r["note"] for r in rows)
    check(client, w)
    assert not any(k[1] == spare["id"] and k[0] == "part" for k in codes(client, w))
    # 清空原因 → 又会提醒
    assert client.patch(f"{BASE}/{spare['id']}", headers=w["h"], json={"no_part_note": ""}).status_code == 200
    check(client, w)
    assert ("part", spare["id"], "no_part") in codes(client, w)
