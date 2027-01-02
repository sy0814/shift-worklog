"""库存操作和自检、合并同时进行（2027-01-02）：自检占着车间时，库存操作要先等车间，不能先占住备件。

以前先锁备件、写流水时才等车间，而自检占着车间、写异常时又要等备件，互相等（死锁）；
取消申请只改申请和预留、不写流水，自检读到一半时能提交，会误报预留数。"""
from concurrent.futures import ThreadPoolExecutor, wait
from uuid import uuid4

import pytest
from sqlalchemy import select

from app import translation_service
from app.db import SessionLocal, engine
from app.models import Department, SpareMovement, SparePart, SpareUsage
from .test_account_limits import ok
from .test_spares import api_part, spare_workshop  # noqa: F401

BASE = "/api/spares"


def stock(client, site):
    """一个有 10 件库存、一笔待确认、一笔已确认申请的备件"""
    h, part = site["h"], api_part(client, site)
    url = f"{BASE}/{part['id']}"

    def key():
        return str(uuid4())

    moved = ok(client.post(url + "/receive", headers=h, json=dict(client_id=key(), location="A1", quantity=10)))
    balance = ok(client.get(url, headers=h))["balances"][0]

    def ask():
        return ok(client.post(BASE + "/usages", headers=h, json=dict(
            client_id=key(), spare_id=part["id"], balance_id=balance["id"], quantity=1, additional=True, note="测试")))["id"]

    pending, done = ask(), ask()
    ok(client.post(f"{BASE}/usages/{done}/confirm", headers=h))
    version = ok(client.get(url, headers=h))["balances"][0]["version"]
    return part["id"], {
        "receive": (url + "/receive", dict(client_id=key(), location="A1", quantity=1)),
        "count": (url + "/count", dict(client_id=key(), balance_id=balance["id"], quantity=9, expected_version=version, note="盘点")),
        "transfer": (url + "/transfer", dict(client_id=key(), from_balance_id=balance["id"], location="B1", quantity=1)),
        "request": (BASE + "/usages", dict(client_id=key(), spare_id=part["id"], balance_id=balance["id"], quantity=1,
                                          additional=True, note="测试")),
        "confirm": (f"{BASE}/usages/{pending}/confirm", None),
        "cancel": (f"{BASE}/usages/{pending}/cancel", None),
        "return": (f"{BASE}/usages/{done}/return", dict(client_id=key(), quantity=1)),
        "edit": (url, dict(note={"zh": "只改备注"})),
        "issue": (BASE + "/issues", dict(problem="人工记的", category="other", spare_id=part["id"])),
        "reverse": (f"{BASE}/movements/{moved['id']}/reverse", dict(client_id=key(), note="冲正")),
    }, (pending, done, moved["id"])


@pytest.mark.parametrize("name", ["receive", "count", "transfer", "request", "confirm", "cancel", "return", "reverse", "edit", "issue"])
def test_stock_change_waits_for_self_check_without_holding_rows(client, spare_workshop, name):  # noqa: F811
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite 整库一把写锁")
    spare_id, calls, (pending, done, moved) = stock(client, spare_workshop)
    if name == "reverse":  # 先把出去的退回，冲正入库才够数
        ok(client.post(f"{BASE}/usages/{pending}/cancel", headers=spare_workshop["h"]))
        ok(client.post(f"{BASE}/usages/{done}/return", headers=spare_workshop["h"], json=dict(client_id=str(uuid4()), quantity=1)))
    url, body = calls[name]
    with ThreadPoolExecutor(1) as pool, SessionLocal() as db:
        dept = db.scalar(select(SparePart.department_id).where(SparePart.id == spare_id))
        db.scalar(select(Department.id).where(Department.id == dept).with_for_update())  # 自检、合并的锁
        job = pool.submit(client.patch if name == "edit" else client.post, url, headers=spare_workshop["h"], json=body)
        try:
            assert not wait([job], timeout=.7).done, "没有等自检"
            # 在等车间，备件、申请、流水都还没被占住
            for query in (select(SparePart.id).where(SparePart.id == spare_id), select(SpareUsage.id).where(SpareUsage.id.in_([pending, done])),
                          select(SpareMovement.id).where(SpareMovement.id == moved)):
                db.scalars(query.with_for_update(nowait=True)).all()
        finally:
            db.rollback()
        assert job.result(timeout=20).status_code in (200, 201), job.result().text


def test_reversing_both_ends_of_a_transfer_together(client, spare_workshop):  # noqa: F811
    """两个人同时各冲正移库的一头：一个成功，另一个拿到同一次冲正的结果，不会互相等，也不会冲两次。"""
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite 整库一把写锁")
    h, (spare_id, calls, _) = spare_workshop["h"], stock(client, spare_workshop)
    url, body = calls["transfer"]
    for _ in range(5):
        ok(client.post(url, headers=h, json=body | dict(client_id=str(uuid4()))))
        pair = ok(client.get(BASE + "/movements", headers=h, params=dict(spare_id=spare_id)))["items"][:2]
        before = ok(client.get(f"{BASE}/{spare_id}", headers=h))["balances"]
        with ThreadPoolExecutor(2) as pool:
            codes = [j.result(timeout=20).status_code for j in [pool.submit(
                client.post, f"{BASE}/movements/{m['id']}/reverse", headers=h, json=dict(client_id=str(uuid4()), note="冲正"))
                for m in pair]]
        assert codes == [200, 200]
        after = {b["location"]: float(b["quantity"]) for b in ok(client.get(f"{BASE}/{spare_id}", headers=h))["balances"]}
        moved = {b["location"]: float(b["quantity"]) for b in before}
        assert (after["A1"], after["B1"]) == (moved["A1"] + 1, moved["B1"] - 1)


def test_translation_waits_without_holding_the_part(client, spare_workshop, monkeypatch):  # noqa: F811
    """后台补译名称、备注分两次写同一行，也要先等车间。"""
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite 整库一把写锁")
    part = api_part(client, spare_workshop, name={"zh": "轴承"}, note={"zh": "备注"})
    monkeypatch.setattr(translation_service, "_translate_equipment_field",
                        lambda field, text: {"zh": text, "sr": field + " sr", "en": field + " en"})
    with ThreadPoolExecutor(1) as pool, SessionLocal() as db:
        db.scalar(select(Department.id).where(Department.id == part["department_id"]).with_for_update())
        job = pool.submit(translation_service._translate_spare, part["id"])
        try:
            assert not wait([job], timeout=.7).done
            db.scalar(select(SparePart.id).where(SparePart.id == part["id"]).with_for_update(nowait=True))
        finally:
            db.rollback()
        assert job.result(timeout=20) == "done"
