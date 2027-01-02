"""换码不能改变备件身份或账本。所有工作簿、账号和备件均在测试中创建。"""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app import assistant, audit, permissions
from app.db import SessionLocal
from app.models import (AuditLog, SpareBalance, SpareCodeHistory, SpareEquipment, SpareImportBatch,
                        SpareIssue, SpareMovement, SparePart, SpareUsage, User)
from . import test_spares_excel as imports
from .test_account_limits import custom, person
from .test_change_undo import edit, undo
from .test_spare_issues import check, quiet_health  # noqa: F401
from .test_spare_merge import apply, inspect, pairs
from .test_spares import BASE, api_part, api_receive, api_stock, api_usage, spare_workshop  # noqa: F401

URL = BASE + "/recode"
HEAD = ["旧编码", "新编码"]
STALE = "spare import changed; preview again"


def preview(client, w, *rows, data=None, lang="zh", status=200):
    content = data if data is not None else imports.workbook([HEAD, *rows])
    r = client.post(URL + "/preview", headers=w["h"], data={"lang": lang}, files={"file": ("demo.xlsx", content)})
    assert r.status_code == status, r.text
    return r.json()


def commit(client, w, plan, status=200):
    r = client.post(URL + "/commit", headers=w["h"], json={"token": plan["token"]})
    assert r.status_code == status, r.text
    return r.json()


def recode(client, w, *rows):
    plan = preview(client, w, *rows)
    assert plan["can_commit"], plan
    assert commit(client, w, plan) == {"changed": len(rows)}
    return plan


def search(client, w, code):
    r = client.get(BASE, headers=w["h"], params={"q": code})
    assert r.status_code == 200, r.text
    return [p["id"] for p in r.json()["items"]]


def history(w):
    with SessionLocal() as db:
        return list(db.scalars(select(SpareCodeHistory).where(
            SpareCodeHistory.department_id == w["id"]).order_by(SpareCodeHistory.id)))


@pytest.mark.parametrize("lang,labels", [
    ("zh", ["旧编码", "新编码", "确认", "名称", "型号"]),
    ("sr", ["Stara šifra", "Nova šifra", "Potvrda", "Naziv", "Model / tip"]),
    ("en", ["Old code", "New code", "Confirm", "Name", "Model"]),
])
def test_template_and_round_trip(client, spare_workshop, lang, labels):
    w = spare_workshop
    p = api_part(client, w, code="00007", name={"zh": "甲", "sr": "Deo", "en": "Part"}, model="=fake")
    api_part(client, w, code="inactive", is_active=False)
    r = client.get(URL + "/template", headers=w["h"], params={"lang": lang})
    assert r.status_code == 200
    wb = load_workbook(BytesIO(r.content))
    ws = wb.active
    assert list(ws.values) == [tuple(labels), ("00007", None, None, p["name"][lang], "=fake")]
    assert all(c.number_format == "@" for c in ws[2])
    assert ws["A2"].data_type == ws["E2"].data_type == "s"
    ws["B2"], ws["C2"], ws["D2"], ws["E2"] = "  000008 ", " DA ", "=1+1", "ignored"
    stream = BytesIO()
    wb.save(stream)
    plan = preview(client, w, data=stream.getvalue(), lang=lang)
    assert plan["rows"] == [{"row": 2, "old_code": "00007", "new_code": "000008", "name": p["name"],
                             "spare_id": p["id"], "model": "=fake", "action": "change", "errors": []}]
    assert commit(client, w, plan) == {"changed": 1}
    saved = api_stock(client, w, p)
    assert (saved["code"], saved["name"], saved["model"]) == ("000008", p["name"], "=fake")


def test_first_matching_sheet_aliases_and_confirmation(client, spare_workshop):
    w = spare_workshop
    api_part(client, w, code="KEEP")
    wb = Workbook()
    wb.active.append(["备件编码", "型号"])
    wb.active.append(["KEEP", "ignored"])
    ws = wb.create_sheet()
    for _ in range(9):
        ws.append(["说明"])
    ws.append(["是否确认", "备用", "公司物料代码", "原编码"])
    for i, flag in enumerate(("是", "yeS", "Da", " y ", 1, True, "√")):
        api_part(client, w, code=f"Old{i}")
        ws.append([flag, "=1+1", f"00{i}", f"  Old{i}  "])
    ws.append(["TRUE", None, "KEEP", "KEEP"])
    ws.append([None, None, 123, "Old1"])
    ws.append(["no", None, "=1+2", "unknown"])
    ws.append([False, None, "00", "Old1"])
    wb.create_sheet().append(HEAD)
    wb.active = 2
    wb.active.append(["KEEP", "ignored"])
    buf = BytesIO()
    wb.save(buf)
    plan = preview(client, w, data=buf.getvalue())
    assert plan["counts"] == dict(change=7, error=0, skip=3, same=1)
    assert [r["row"] for r in plan["rows"]] == list(range(11, 22))
    assert all(not r["errors"] for r in plan["rows"])
    assert commit(client, w, plan) == {"changed": 7}
    assert len(history(w)) == 7
    for header in (["备件编码", "物料代码"], ["Spare code", "Material code"], ["Stara šifra", "Nova šifra"]):
        same = preview(client, w, data=imports.workbook([header, ["KEEP", "KEEP"]]))
        assert not same["can_commit"] and same["counts"]["same"] == 1
    for data in (imports.workbook([["x"]] * 10 + [HEAD, ["KEEP", "B"]]), imports.workbook([HEAD]),
                 imports.workbook([HEAD + ["物料代码"]]), b"invalid"):
        preview(client, w, data=data, status=400)


@pytest.mark.parametrize("lang,old_required,new_required", [
    ("zh", "请填写旧编码", "请填写新编码"),
    ("sr", "Unesite staru šifru", "Unesite novu šifru"),
    ("en", "Enter the old code", "Enter the new code"),
])
def test_blank_codes_on_confirmed_rows(client, spare_workshop, lang, old_required, new_required):
    w = spare_workshop
    api_part(client, w, code="0001")
    plan = preview(client, w, lang=lang, data=imports.workbook([
        HEAD + ["确认"], [None, "0002", "是"], ["0001", None, "Da"],
        ["  ", "\t", "Yes"], ["0001", None, "否"], [None, "0003", None],
    ]))
    assert not plan["can_commit"] and plan["counts"] == dict(change=0, same=0, skip=2, error=3)
    assert [row["errors"] for row in plan["rows"]] == [
        [old_required], [new_required], [old_required, new_required], [], [],
    ]
    # 没有「确认」列时默认全部确认，缺编码也应阻止同批的有效行。
    api_part(client, w, code="OK")
    plan = preview(client, w, [None, "0002"], ["0001", None], ["OK", "0003"], lang=lang)
    assert not plan["can_commit"] and plan["counts"]["change"] == 1
    assert [row["errors"] for row in plan["rows"]] == [[old_required], [new_required], []]


@pytest.mark.parametrize("lang,text,length", [
    ("zh", "文本", "80"), ("sr", "tekst", "80"), ("en", "text", "80"),
])
def test_code_validation_and_atomic_rejection(client, spare_workshop, lang, text, length):
    w = spare_workshop
    api_part(client, w, code="0001")
    p = api_part(client, w, code="OK")
    plan = preview(client, w, ["OK", "X" * 80], [1, "BAD1"], ["1e+18", "BAD2"], ["0001", "4.12E-03"],
                   ["none", 123], ["=1+1", "BAD3"], ["L" * 81, "L" * 82], [0, "BAD4"], ["BAD5", 0], lang=lang)
    assert not plan["can_commit"] and plan["counts"] == dict(change=1, same=0, skip=0, error=8)
    for i in (1, 2, 3, 4, 7, 8):
        assert text in " ".join(plan["rows"][i]["errors"])
    assert length in " ".join(plan["rows"][6]["errors"])
    commit(client, w, plan, 400)
    assert api_stock(client, w, p)["code"] == "OK" and not history(w)


def test_occupied_duplicates_and_skipped_owner(client, spare_workshop):
    w = spare_workshop
    for code in ("ONE", "TWO", "THREE", "FOUR"):
        api_part(client, w, code=code)
    api_part(client, w, code="STOP", name={"zh": "虚构停用件"}, is_active=False)
    plan = preview(client, w, ["ONE", "X"], ["ONE", "Y"], ["TWO", "Z"], ["THREE", "Z"],
                   ["FOUR", "STOP"], ["MISSING", "NEW"])
    assert plan["counts"]["error"] == 6
    for row in plan["rows"][:2]:
        assert "多次" in str(row["errors"])
    for row in plan["rows"][2:4]:
        assert "核对合并" in str(row["errors"])
    assert "虚构停用件" in str(plan["rows"][4]["errors"]) and "已停用" in str(plan["rows"][4]["errors"])
    assert "当前车间" in str(plan["rows"][5]["errors"])
    plan = preview(client, w, data=imports.workbook([HEAD + ["确认"], ["ONE", "TWO", "yes"], ["TWO", "FREE", "no"]]))
    assert "TWO" in str(plan["rows"][0]["errors"]) and plan["rows"][1]["action"] == "skip"
    commit(client, w, plan, 400)


def ledger(ids):
    with SessionLocal() as db:
        return [set(db.execute(select(m.__table__).where(m.spare_id.in_(ids))))
                for m in (SpareBalance, SpareUsage, SpareMovement, SpareEquipment)]


def test_swap_chain_ledger_idempotency_and_audit(client, spare_workshop):
    w = spare_workshop
    a, b = [api_part(client, w, code=c, note={"zh": "虚构备注"}) for c in ("DEMO-A", "DEMO-B")]
    api_receive(client, w, a, 10)
    api_receive(client, w, b, 6)
    api_usage(client, w, a, quantity=2)
    u = api_usage(client, w, b, quantity=1)
    assert client.post(f"{BASE}/usages/{u['id']}/confirm", headers=w["h"]).status_code == 200
    with SessionLocal.begin() as db:
        db.get(SparePart, a["id"]).photo_path = "synthetic.jpg"
    before, ids = api_stock(client, w, a), [a["id"], b["id"]]
    snapshot = ledger(ids)
    plan = preview(client, w, [a["code"], b["code"]], [b["code"], a["code"]])
    assert not history(w)
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda _: commit(client, w, plan), range(2))) == [{"changed": 2}] * 2
    assert commit(client, w, plan) == {"changed": 2}
    assert search(client, w, a["code"]) == [b["id"]]
    assert api_stock(client, w, a)["previous_codes"] == [a["code"]]
    assert len(history(w)) == 2
    with SessionLocal() as db:
        batch = db.get(SpareImportBatch, plan["token"])
        rows = db.scalars(select(AuditLog).where(
            AuditLog.entity == "spare_part", AuditLog.field == "code",
            AuditLog.extra["batch"].as_string() == batch.id)).all()
        assert len(rows) == 2
        assert {(r.entity_id, r.old_value, r.new_value) for r in rows} == {
            (str(a["id"]), "DEMO-A", "DEMO-B"), (str(b["id"]), "DEMO-B", "DEMO-A")}
        assert all(h.batch_id == batch.id and h.user_id == batch.user_id and h.changed_at for h in history(w))
        assert db.get(SparePart, a["id"]).photo_path == "synthetic.jpg"
    recode(client, w, ["DEMO-A", "DEMO-B"], ["DEMO-B", "DEMO-C"])
    saved = api_stock(client, w, a)
    assert saved["code"] == "DEMO-C" and saved["previous_codes"] == ["DEMO-B", "DEMO-A"]
    assert api_stock(client, w, b)["code"] == "DEMO-B"
    assert ledger(ids) == snapshot
    for key in ("name", "model", "note", "equipment", "unit", "balances", "minimum_qty"):
        assert saved[key] == before[key]
    again = imports.preview(client, w, [["备件编码", "型号"], ["DEMO-B", "现码优先"]])
    assert again["valid"] and imports.commit(client, w, again).status_code == 200
    assert api_stock(client, w, b)["model"] == "现码优先"
    assert api_stock(client, w, a)["model"] == a["model"]


def test_stale_and_failed_transaction(client, spare_workshop, monkeypatch):
    w = spare_workshop
    a, b = [api_part(client, w, code=c) for c in ("A1", "B1")]
    rows = (["A1", "B1"], ["B1", "C1"])
    plan = preview(client, w, *rows)
    edit(client, w, b, model="CHANGED")
    assert commit(client, w, plan, 409)["detail"] == STALE
    assert api_stock(client, w, a)["code"] == "A1"
    stale = preview(client, w, ["A1", "D1"])
    api_part(client, w, code="D1")
    assert commit(client, w, stale, 409)["detail"] == STALE
    plan = preview(client, w, *rows)
    original = audit.log

    def fail(db, **kw):
        if kw.get("field") == "code" and kw["entity_id"] == b["id"]:
            raise RuntimeError("test rollback")
        original(db, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(audit, "log", fail)
        with pytest.raises(RuntimeError, match="test rollback"):
            commit(client, w, plan)
    assert not history(w) and [api_stock(client, w, p)["code"] for p in (a, b)] == ["A1", "B1"]
    assert commit(client, w, plan) == {"changed": 2}


def test_history_search_import_guards_and_undo(client, spare_workshop):
    w = spare_workshop
    old = "PAST_%01"
    a = api_part(client, w, code=old)
    b = api_part(client, w, code="OTHER")
    issue = client.post(BASE + "/issues", headers=w["h"], json={
        "origin": "import", "spare_id": a["id"], "problem": "核对虚构参数", "raw": {"code": old}}).json()
    catalog = imports.preview(client, w, [["备件编码", "型号"], [old, "Old preview"]])
    change, saved = edit(client, w, a, code="COMPANY-1")
    assert saved["previous_codes"] == [old] and search(client, w, old) == [a["id"]]
    assert imports.commit(client, w, catalog).status_code == 409
    r = client.get(BASE + "/export", headers=w["h"], params={"q": old})
    assert [r[0] for r in list(load_workbook(BytesIO(r.content)).active.values)[1:]] == ["COMPANY-1"]
    found = client.get(BASE + "/issues", headers=w["h"], params={"q": old}).json()["items"]
    assert len(found) == 1 and found[0]["id"] == issue["id"] and found[0]["spare"]["code"] == "COMPANY-1"
    assert found[0]["raw"] == {"code": old}
    assert client.get(BASE + "/issues", headers=w["h"], params={"q": "AST_%0"}).json()["total"] == 1
    with SessionLocal() as db:
        ctx = SimpleNamespace(db=db, who=permissions.who(db, db.get(User, history(w)[0].user_id)),
                              dept=w["id"], lang="zh")
        assert [p["code"] for p in assistant.tool_search_spares(ctx, old)["items"]] == ["COMPANY-1"]
    assert client.post(BASE, headers=w["h"], json={"code": old, "name": {"zh": "虚构重复"}}).status_code == 409
    assert client.patch(f"{BASE}/{b['id']}", headers=w["h"], json={"code": old}).status_code == 409
    assert not preview(client, w, [b["code"], old])["can_commit"]
    for mode, fields, values, lang, msg in [
        ("catalog", ["名称", "型号"], ["虚构件", "M"], "zh", "该编码已更换为 COMPANY-1"),
        ("initial", ["库位", "数量"], ["BIN", 3], "sr", "Šifra je promenjena u COMPANY-1"),
        ("count", ["库位", "实盘数量", "库存版本", "差异原因"], ["BIN", 0, 0, "demo"], "en", "replaced by COMPANY-1"),
    ]:
        plan = imports.preview(client, w, [["备件编码", *fields], [old, *values]], mode=mode, lang=lang)
        assert not plan["valid"] and msg in str(plan["rows"][0]["errors"])
        assert imports.commit(client, w, plan).status_code == 400
    assert undo(client, w["h"], "spare", a["id"], change).status_code == 200
    assert not history(w) and api_stock(client, w, a)["previous_codes"] == []
    assert not search(client, w, "COMPANY-1")
    api_part(client, w, code="COMPANY-1")


def test_repeated_codes_and_undo_restore_exact_previous_history(client, spare_workshop):
    w = spare_workshop
    a = api_part(client, w, code="BACK-A")
    recode(client, w, ["BACK-A", "BACK-B"])
    recode(client, w, ["BACK-B", "BACK-A"])
    _, saved = edit(client, w, a, code="BACK-B")
    assert saved["previous_codes"] == ["BACK-A"]
    change, saved = edit(client, w, a, code="BACK-A")
    assert saved["previous_codes"] == ["BACK-B"]
    assert [h.old_code for h in history(w)] == ["BACK-A", "BACK-B", "BACK-A", "BACK-B"]
    assert undo(client, w["h"], "spare", a["id"], change).status_code == 200
    assert [h.old_code for h in history(w)] == ["BACK-A", "BACK-B", "BACK-A"]
    recode(client, w, ["BACK-B", "BACK-C"])
    assert api_stock(client, w, a)["previous_codes"] == ["BACK-B", "BACK-A"]
    assert client.delete(f"{BASE}/{a['id']}", headers=w["h"]).status_code == 204
    assert not history(w)
    found = client.get("/api/audit", headers=w["h"], params={"q": "BACK-A", "entity": "spare_part"}).json()
    assert found["items"][0]["action"] == "delete"
    api_part(client, w, code="BACK-A")


def test_merge_transfers_history_and_archived_codes_stay_reserved(client, spare_workshop):
    w = spare_workshop
    keep, other = [api_part(client, w, code=c) for c in ("PRIMARY", "OLD-OTHER")]
    check(client, w)
    pair, = pairs(client, w)
    pending_merge = inspect(client, w, pair, keep)
    recode(client, w, ["OLD-OTHER", "ARCHIVED"])
    assert apply(client, w, pending_merge).status_code == 409
    by_old = client.get(BASE + "/issues", headers=w["h"], params={"q": "OLD-OTHER", "duplicates_only": True}).json()
    assert by_old["total"] == 1
    pending_change = preview(client, w, ["ARCHIVED", "AFTER"])
    proposal = inspect(client, w, pair, keep)
    assert proposal["source"]["code"] == "ARCHIVED"
    assert apply(client, w, proposal).status_code == 200
    assert commit(client, w, pending_change, 409)["detail"] == STALE
    recode(client, w, ["PRIMARY", "MAIN"])
    saved = api_stock(client, w, keep)
    assert saved["previous_codes"] == ["PRIMARY", "OLD-OTHER"] and saved["merged_codes"] == ["ARCHIVED"]
    assert all(h.spare_id == keep["id"] for h in history(w))
    assert search(client, w, other["code"]) == search(client, w, "ARCHIVED") == [keep["id"]]
    for row in (["ARCHIVED", "X"], ["MAIN", "ARCHIVED"]):
        plan = preview(client, w, row)
        assert not plan["can_commit"] and "主编码 MAIN" in str(plan["rows"][0]["errors"])
    plan = imports.preview(client, w, [["备件编码", "名称", "型号"], ["OLD-OTHER", "虚构", "MODEL"]])
    assert not plan["valid"] and "已更换为 MAIN" in str(plan["errors"])
    assert client.delete(f"{BASE}/{keep['id']}", headers=w["h"]).status_code == 409


def test_permissions_workshop_and_mode_isolation(client, spare_workshop, admin_h):
    w = spare_workshop
    a = api_part(client, w, code="LOCAL")
    foreign = client.post("/api/departments", headers=admin_h, json={"name_zh": "虚构车间" + uuid4().hex[:6]}).json()
    other = {"h": admin_h | {"X-Department": str(foreign["id"])}, "equipment": w["equipment"]}
    same_code = api_part(client, other, code="LOCAL", equipment_ids=[])
    api_part(client, other, code="FOREIGN", equipment_ids=[])
    plan = preview(client, w, ["LOCAL", "FOREIGN"])
    assert plan["can_commit"] and not preview(client, w, ["FOREIGN", "OTHER"])["can_commit"]
    commit(client, other, plan, 404)
    assert imports.commit(client, w, plan).status_code == 404
    regular = imports.preview(client, w, [["备件编码", "型号"], ["LOCAL", "test"]])
    commit(client, w, regular, 404)
    for actions in (["import"], ["manage"], ["import", "manage"]):
        role = custom(client, admin_h, **{"spare.view": "dept", **{"spare." + k: "dept" for k in actions}})
        _, _, h = person(client, w["h"], role, w["team"])
        actor = {"h": h}
        assert client.get(URL + "/template", headers=h).status_code == (200 if "import" in actions else 403)
        if len(actions) == 1:
            preview(client, actor, ["LOCAL", "TEST"], status=403)
            commit(client, actor, plan, 403)
        else:
            commit(client, actor, plan, 404)
            assert preview(client, actor, ["LOCAL", "TEST"])["can_commit"]
    assert commit(client, w, plan) == {"changed": 1}
    assert api_stock(client, w, a)["code"] == "FOREIGN"
    assert api_stock(client, other, same_code)["code"] == "LOCAL"
    assert search(client, w, "LOCAL") == [a["id"]] and search(client, other, "LOCAL") == [same_code["id"]]
    assert imports.preview(client, other, [["备件编码", "型号"], ["LOCAL", "valid"]])["valid"]


@pytest.mark.parametrize("legacy", [True, False])
def test_uncoded_upload_replay_follows_id_even_after_swap(client, spare_workshop, legacy):
    w = spare_workshop
    content = imports.workbook([["名称", "规格型号"], ["虚构旧件", "REPLAY-M"]])
    first = imports.preview(client, w, data=content)
    code = first["rows"][0]["code"]
    assert imports.commit(client, w, first).status_code == 200
    if legacy:
        with SessionLocal.begin() as db:
            batch = db.get(SpareImportBatch, first["token"])
            batch.payload = {k: v for k, v in batch.payload.items() if k != "created_ids"}
    api_part(client, w, code="REPLAY-NEW", model="different")
    recode(client, w, [code, "REPLAY-NEW"], ["REPLAY-NEW", code])
    again = imports.preview(client, w, data=content)
    assert again["valid"] and again["rows"][0]["code"] == "REPLAY-NEW"
    assert again["rows"][0]["action"] == "unchanged"
    assert imports.commit(client, w, first).status_code == 200
    assert imports.commit(client, w, again).status_code == 200
