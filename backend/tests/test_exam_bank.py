"""题库只使用合成题目和内存生成的图片。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as ExcelImage
from PIL import Image

from app import exam_bank, exam_excel, migrate, permissions, security
from app.db import SessionLocal
from app.models import (AuditLog, Department, ExamImportBatch, ExamQuestionVersion, ExamReview,
                        Role, User, Worker, utcnow)
from .test_migrations import engine

BASE = "/api/exams"
QUESTIONS = BASE + "/questions"
ORIGINAL = ["Question ID", "Category", "Type", "Difficulty", "Question", "Options", "Candidate Answer"]
STANDARD = ["Checked", "Question EN", "ID", "Type", "Options EN", "Answer", "Question SR",
            "Options SR", "Note", "Unknown", "Image"]
CHOICE = dict(code="T1", type="single", category={"en": "Shapes"}, stem={"en": "Pick", "sr": "Бирај"},
              options=[dict(key="A", en="One", sr="Један"), dict(key="B", en="Two", sr="Два")], answer="B")


@pytest.fixture
def shop(admin_h):
    with SessionLocal() as db:
        d = Department(code=uuid4().hex[:14], name_en="Test", name_zh="测", name_sr="Test")
        db.add(d)
        db.commit()
        return {**admin_h, "X-Department": str(d.id)}


def png(color="red"):
    out = BytesIO()
    Image.new("RGB", (15, 10), color).save(out, "PNG")
    return out.getvalue()


def add_image(ws, cell, color="red"):
    ws.add_image(ExcelImage(BytesIO(png(color))), cell)


def workbook(headers, *rows):
    book = Workbook()
    book.active.title = "Questions"
    for row in (headers, *rows):
        book.active.append(row)
    return book


def preview(client, headers, book):
    if isinstance(book, Workbook):
        out = BytesIO()
        book.save(out)
        book = out.getvalue()
    response = client.post(BASE + "/import/preview", headers=headers, files={"file": ("q.xlsx", book)})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def commit(client, headers, result):
    return client.post(BASE + "/import/commit", headers=headers, json={"token": result["token"]})


def create(client, headers, data=CHOICE):
    response = client.post(QUESTIONS, headers=headers, json=data)
    assert response.status_code == 200, response.text
    return response.json()


def upload(client, headers, q, color="red"):
    return client.post(f"{QUESTIONS}/{q['id']}/image", headers=headers,
                       data={"version": q["version"]}, files={"file": ("photo.png", png(color))})


def test_migration(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0057")
        roles = sa.Table("roles", sa.MetaData(), autoload_with=conn)
        for code in ("dept_admin", "other"):
            if not conn.scalar(sa.select(roles.c.id).where(roles.c.code == code)):
                conn.execute(roles.insert().values(code=code, name_zh="x", name_sr="x", name_en="x",
                    login_mode="pin", show_on_top=False, sort_order=9, is_builtin=False, permissions={"x": "team"}))
        before = dict(conn.execute(sa.select(roles.c.code, roles.c.permissions)).all())
        command.upgrade(cfg, "0058")
        after = dict(conn.execute(sa.select(roles.c.code, roles.c.permissions)).all())
        assert after == {k: v | {"exam.manage": "dept" if k == "dept_admin" else "none"} for k, v in before.items()}
        command.downgrade(cfg, "0057")
        assert before == dict(conn.execute(sa.select(roles.c.code, roles.c.permissions)).all())


def test_isolation(client, shop, admin_h, leader_h):
    assert permissions.DEPT_ADMIN_PERMS["exam.manage"] == "dept"
    assert [x["key"] for x in client.get("/api/roles/presets", headers=admin_h).json()["exam"]] == ["off", "assign", "full"]
    with SessionLocal() as db:
        role = db.scalar(sa.select(Role).where(Role.code == "dept_admin"))
        worker = Worker(name="Bank Tester", role_id=role.id, department_id=int(shop["X-Department"]))
        db.add(worker)
        db.flush()
        u = User(username=uuid4().hex, full_name="Tester", password_hash="unused", role="staff", worker_id=worker.id)
        db.add(u)
        db.commit()
        manager = {"Authorization": "Bearer " + security.create_token(u)}
        wid = worker.id
    q = upload(client, manager, create(client, manager)).json()
    url = f"{QUESTIONS}/{q['id']}"
    for h in (leader_h, admin_h):
        r = client.get(url, headers=h)
        assert r.status_code == 404 and r.headers["Cache-Control"] == "no-store"
        assert client.get(q["image_url"], headers=h).status_code == 404
        assert client.put(url, headers=h, json=q).status_code == 404
    assert client.get(QUESTIONS, headers=leader_h).status_code == 404
    assert client.get(BASE + "/export", headers=leader_h).status_code == 404
    assert client.get(QUESTIONS, headers=manager | {"X-Department": "1"}).status_code == 404
    assert client.get(q["image_url"]).status_code == 200
    p = preview(client, manager, workbook(STANDARD, ["", "yes?", "t", "tf"]))
    assert commit(client, shop, p).status_code == 404
    assert commit(client, admin_h, p).status_code == 404
    with SessionLocal() as db:
        db.get(Worker, wid).role_id = None
        db.commit()
    assert client.get(q["image_url"]).status_code == 404
    assert commit(client, manager, p).status_code == 404


def test_review_versions_and_images(client, shop):
    q = create(client, shop, CHOICE | {"answer": None})
    assert q["stem"]["sr"] == "Biraj" and q["options"][1]["sr"] == "Dva"
    url = f"{QUESTIONS}/{q['id']}"

    def approve(langs, confirm=False):
        return client.post(url + "/approve", headers=shop,
                           json={"version": q["version"], "langs": langs, "confirm_all_correct": confirm})

    assert approve(["en"]).json()["detail"] == "exam answer required"
    q = client.put(url, headers=shop, json=q | {"type": "multi", "answer": ["B", "A"]}).json()
    assert q["version"] == 2 and "all_correct" in q["warnings"]
    assert approve(["zh"]).json()["detail"] == "exam translation incomplete"
    assert approve(["sr"]).json()["detail"] == "exam all options correct"
    q = approve(["en", "sr"], True).json()
    assert q["status"] == "approved" and q["reviewed_by"] and q["reviewed_at"]
    assert client.put(url, headers=shop, json=q).json() == q
    assert client.put(url, headers=shop, json=q | {"version": 2}).status_code == 409
    assert client.post(url + "/disable", headers=shop, json={"version": 2}).json()["detail"] == "exam question changed"
    with SessionLocal() as db:
        v = db.scalars(sa.select(ExamQuestionVersion).where(ExamQuestionVersion.question_id == q["id"])
                       .order_by(ExamQuestionVersion.version)).all()
        assert len(v) == 2 and v[0].content["answer"] is None
        assert db.scalar(sa.select(ExamReview).where(ExamReview.version_id == v[1].id)).approved_langs == ["en", "sr"]
    q = upload(client, shop, q).json()
    assert q["status"] == "draft" and q["reviewed_by"] is None
    old = q["image_url"]
    assert client.get(old).headers["cache-control"] == "no-store"
    assert client.get(old.replace(f"/{q['id']}/", "/999/")).status_code == 404
    assert upload(client, shop, q).json()["version"] == q["version"]
    q = upload(client, shop, q, "blue").json()
    assert client.get(old).status_code == 404
    q = client.delete(url + "/image", headers=shop, params={"version": q["version"]}).json()
    assert q["image_url"] is None
    q = client.post(url + "/disable", headers=shop, json=q).json()
    assert q["status"] == "disabled"
    assert client.post(url + "/enable", headers=shop, json=q).json()["status"] == "draft"


def test_original(client, shop):
    book = workbook(ORIGINAL)
    for i, sep in enumerate((" | ", "; ", "\n")):
        book.active.append([f"X{i}", "Class", "Single choice", "Easy", "Pick", f"A. a; b | c{sep}B. b", "A"])
    for i, kind in enumerate(("True / False", "True/False")):
        book.active.append([f"Y{i}", "Test", kind, "Medium", "shown?", "True / False", True])
    book.active.append(["Z", "Class", "Fill in the blank", "Hard", "___", "secret", "secret"])
    dw = book.create_sheet("Paper")
    dw.append(["Question ID", "Drawing / System", "Question Type", "Level", "Question", "Options / Response", "Drawing Excerpt"])
    for n, level in enumerate(("Junior", "Senior"), 2):
        dw.append([f"D{n}", "Art", "Multiple choice", level, "Drawing", "A. x\nB. y"])
    add_image(dw, "G3", "blue")
    add_image(dw, "G2")
    sym = book.create_sheet("Icons")
    sym.append(["Question ID", "Picture", "Question", "A", "B", "C", "D"])
    sym.append(["S", "", "Picture?", "x", "y", "z", "w"])
    add_image(sym, "B2")
    p = preview(client, shop, book)
    assert p["valid"] and p["total"] == p["summary"]["no_answer"] == 9
    assert p["summary"]["images"] == 3 and "secret" not in str(p)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: commit(client, shop, p).json(), range(2)))
    assert results[0] == results[1] == dict(created=9, updated=0, unchanged=0, approved=0)
    rows = {x["code"]: x for x in client.get(QUESTIONS, headers=shop).json()["items"]}
    for i in range(3):
        assert [o["en"] for o in rows[f"X{i}"]["options"]] == ["a; b | c", "b"]
    for i in range(2):
        assert rows[f"Y{i}"]["options"] == [] and "missing_image" in rows[f"Y{i}"]["warnings"]
    assert rows["Z"]["answer"] is None and rows["Z"]["options"] == [] and "answer_in_options" in rows["Z"]["warnings"]
    assert rows["S"]["difficulty"] is None and rows["S"]["category"]["en"] == "Symbol Identification"
    assert rows["D2"]["difficulty"] == "easy" and rows["D3"]["difficulty"] == "hard"
    for code, expected in (("D2", (255, 0, 0)), ("D3", (0, 0, 255))):
        image = Image.open(BytesIO(client.get(rows[code]["image_url"]).content))
        assert image.getpixel((0, 0))[:3] == expected
    exported = client.get(BASE + "/export", headers=shop).content
    assert preview(client, shop, exported)["summary"]["unchanged"] == 9


def test_checked_export_and_filters(client, shop):
    book = workbook(STANDARD,
        ["EN,SR,ALL", "Pick", "Q1", "multi", "A. x\nB. y", "B,A", "Који", "A. а\nB. б", "note"],
        ["EN", "Yes?", "Q2", "tf", "", False],
        ["EN", "___ and ___", "Q3", "blank", "", "abc || ABC\nsecret-value"],
        ["", "Picture", "Q4", "tf", "", "TRUE"])
    add_image(book.active, "K5")
    book.create_sheet("Reference").append(["Anything"])
    p = preview(client, shop, book)
    assert p["valid"] and p["summary"]["approve"] == 3
    assert commit(client, shop, p).json() == dict(created=4, updated=0, unchanged=0, approved=3)
    q = create(client, shop, CHOICE | {"stem": {"en": "=1+2", "zh": "测试"}, "note": "@cmd"})
    q = client.post(f"{QUESTIONS}/{q['id']}/disable", headers=shop, json=q).json()
    items = client.get(QUESTIONS, headers=shop, params={"q": "koji", "status": "approved"}).json()
    assert items["total"] == 1 and items["counts"] == dict(all=5, draft=1, approved=3, disabled=1, no_answer=0)
    item = items["items"][0]
    assert item["reviewed_by"] and item["approved_langs"] == ["en", "sr"] and "note" in item["warnings"]
    assert client.get(QUESTIONS, headers=shop, params={"q": "测试", "image": False}).json()["total"] == 1
    rows = client.get(QUESTIONS, headers=shop).json()["items"]
    assert rows[1]["answer"] is False and rows[3]["answer"] is True
    assert rows[2]["answer"] == [["abc", "ABC"], ["secret-value"]]
    out = client.get(BASE + "/export", headers=shop)
    sheet = load_workbook(BytesIO(out.content)).active
    assert sheet["G6"].data_type == "s" and sheet["G6"].value == "=1+2"
    assert sheet["R2"].value == "EN,SR,ALL" and len(sheet._images) == 1
    again = preview(client, shop, out.content)
    assert again["summary"]["unchanged"] == 5 and again["valid"]
    assert commit(client, shop, again).json() == dict(created=0, updated=0, unchanged=5, approved=0)
    assert client.get(f"{QUESTIONS}/{q['id']}", headers=shop).json()["status"] == "disabled"
    export = client.get(BASE + "/export", headers=shop, params={"image": True, "type": "tf"})
    assert preview(client, shop, export.content)["total"] == 1
    with SessionLocal() as db:
        logs = list(db.scalars(sa.select(AuditLog).where(AuditLog.entity == "exam_question")))
        assert any(log.extra and log.extra.get("source") == "import" and log.extra["approved_langs"] for log in logs)
        assert all("secret-value" not in str((log.extra, log.old_value, log.new_value)) for log in logs)


def test_original_merge_and_stale_import(client, shop):
    q = upload(client, shop, create(client, shop, CHOICE | {"explanation": {"zh": "解释"}})).json()
    book = workbook(ORIGINAL, ["T1", "Shapes", "Single choice", "Medium", "Changed", "A. v; B. u", "A"])
    p = preview(client, shop, book)
    assert p["summary"]["update"] == 1 and commit(client, shop, p).json()["updated"] == 1
    url = f"{QUESTIONS}/{q['id']}"
    q = client.get(url, headers=shop).json()
    assert q["stem"] == {"en": "Changed", "sr": "Biraj", "zh": ""}
    assert q["answer"] == "B" and q["explanation"]["zh"] == "解释" and q["options"][1]["sr"] == "Dva"
    assert q["image_url"]
    p = preview(client, shop, workbook(STANDARD, ["", "Changed", "T1", "tf"], ["", "new", "T2", "tf"]))
    assert p["rows"][0]["has_image"]
    assert client.post(url + "/approve", headers=shop, json={"version": q["version"], "langs": ["en"]}).is_success
    r = commit(client, shop, p)
    assert r.status_code == 409 and r.json()["detail"] == "exam import changed"
    assert client.get(QUESTIONS, headers=shop).json()["total"] == 1
    assert preview(client, shop, book)["summary"]["unchanged"] == 1
    p = preview(client, shop, workbook(STANDARD, ["", "Changed", "T1", "tf"]))
    assert commit(client, shop, p).json()["updated"] == 1
    updated = client.get(url, headers=shop).json()
    assert updated["image_url"] and updated["answer"] is None and updated["status"] == "draft"


def test_bad_rows_and_limits(client, shop, monkeypatch):
    book = workbook(STANDARD,
        ["EN", "Pick", "X", "multi", "A. x\nB. y", "A,B"],
        ["EN,SR", "Pick", "Y", "single", "A. x\nB. y", "B", "Избор", "A. x"],
        ["EN", "no", "Z", "tf"],
        ["", "wrong", "Z", "tf", "", "maybe"])
    add_image(book.active, "K4")
    add_image(book.active, "K4")
    add_image(book.active, "K8")
    p = preview(client, shop, book)
    assert not p["valid"] and p["summary"]["errors"] == 5
    assert p["rows"][0]["errors"] == p["rows"][1]["errors"] == ["bad_checked"]
    assert p["rows"][-1]["errors"] == ["image_anchor"]
    assert commit(client, shop, p).status_code == 400
    book = workbook(STANDARD, ["", "ok", "Z", "tf"])
    add_image(book.active, "K2")
    monkeypatch.setattr(exam_bank, "MAX_PIXELS", 100)
    assert preview(client, shop, book)["rows"][0]["errors"] == ["bad_image"]
    monkeypatch.setattr(exam_excel, "MAX_UNPACKED", 100)
    out = BytesIO()
    workbook(STANDARD).save(out)
    r = client.post(BASE + "/import/preview", headers=shop, files={"file": ("q.xlsx", out.getvalue())})
    assert r.status_code == 400 and r.json()["detail"] == "exam excel too large"


def test_expiry(client, shop):
    book = workbook(STANDARD, ["", "ok", "Z", "tf"])
    add_image(book.active, "K2")
    p = preview(client, shop, book)
    with SessionLocal() as db:
        batch = db.get(ExamImportBatch, p["token"])
        assert batch.payload["images"]
        batch.created_at = utcnow() - timedelta(days=2)
        db.commit()
    assert commit(client, shop, p).status_code == 404
    exam_excel.cleanup()
    with SessionLocal() as db:
        assert db.get(ExamImportBatch, p["token"]) is None


def test_concurrent_edits_and_filters(client, shop):
    q = create(client, shop)
    url = f"{QUESTIONS}/{q['id']}"

    def edit(note):
        return client.put(url, headers=shop, json=q | {"note": note})

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(edit, ["first", "second"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    saved = client.get(url, headers=shop).json()
    assert saved["version"] == 2 and "note" in saved["warnings"]
    extra = create(client, shop, dict(code="T2", type="blank", difficulty="easy", answer=[["x"]],
                                      stem={"en": "___ / ___"}))
    assert "blank_count" in extra["warnings"]
    create(client, shop, dict(code="T3", type="tf", stem={"en": "plain", "sr": "reč", "zh": "词"}, answer=True))
    create(client, shop, dict(code="T4", type="tf", stem={"en": "no answer"}))
    for params, expected in [({"answer": "none"}, ["T4"]), ({"warn": True}, ["T1", "T2", "T4"]),
                             ({"category": "Shapes"}, ["T1"]), ({"difficulty": "easy"}, ["T2"]),
                             ({"q": "T", "page": 2, "size": 2}, ["T3", "T4"])]:
        result = client.get(QUESTIONS, headers=shop, params=params).json()
        assert [x["code"] for x in result["items"]] == expected
        assert result["counts"]["all"] == 4 and result["counts"]["no_answer"] == 1


def test_preview_create_race_and_comparison_sheet(client, shop):
    book = workbook(STANDARD, ["", "yes?", "T1", "tf"])
    reference = book.create_sheet("Comparison")
    reference.append(ORIGINAL)
    reference.append(["Other", "Old", "True/False", "Easy", "ignore me"])
    p = preview(client, shop, book)
    assert p["total"] == 1
    create(client, shop)
    assert commit(client, shop, p).status_code == 409


def test_no_department(client, admin_h):
    from app.departments import get_dept
    from app.main import app

    app.dependency_overrides[get_dept] = lambda: None
    try:
        response = client.get(QUESTIONS, headers=admin_h)
        assert response.status_code == 400 and response.json()["detail"] == "department required"
    finally:
        del app.dependency_overrides[get_dept]


def test_checked_only_reimport(client, shop):
    """先导入草稿，核对人只填 Checked（没改内容）再导入：要变成已核对。"""
    head = ["ID", "Type", "Question EN", "Options EN", "Answer", "Checked"]
    single = ["R1", "single", "Pick", "A. One\nB. Two", "B"]
    multi = ["R2", "multi", "Pick all", "A. One\nB. Two", "A;B"]
    blank = ["R3", "blank", "Unit is ____", "", "V||volt"]
    assert commit(client, shop, preview(client, shop, workbook(head, single, multi, blank))).json()["created"] == 3
    r = preview(client, shop, workbook(head, [*single, "EN"], [*multi, "EN;ALL"], [*blank, ""]))
    assert r["summary"]["approve"] == 2 and r["summary"]["unchanged"] == 1
    assert commit(client, shop, r).json() == dict(created=0, updated=2, unchanged=1, approved=2)
    items = client.get(QUESTIONS, headers=shop).json()["items"]
    assert [i["status"] for i in items] == ["approved", "approved", "draft"]
    assert items[2]["answer"] == [["V", "volt"]]
    # 再导一次没有变化；停用的题不会因为 Checked 又启用
    assert preview(client, shop, workbook(head, [*single, "EN"]))["summary"]["unchanged"] == 1
    client.post(f"{QUESTIONS}/{items[0]['id']}/disable", headers=shop, json={"version": items[0]["version"]})
    assert preview(client, shop, workbook(head, [*single, "EN"]))["summary"]["unchanged"] == 1


def test_bulk_approve(client, shop, admin_h):
    ok = create(client, shop, CHOICE | {"code": "B1", "stem": {"en": "Pick", "sr": "Biraj"}})
    empty = create(client, shop, CHOICE | {"code": "B2", "answer": None})
    every = create(client, shop, CHOICE | {"code": "B3", "type": "multi", "answer": ["A", "B"]})
    off = create(client, shop, CHOICE | {"code": "B4"})
    off = client.post(f"{QUESTIONS}/{off['id']}/disable", headers=shop, json={"version": off["version"]}).json()
    stale = create(client, shop, CHOICE | {"code": "B5"})
    picked = [dict(id=q["id"], version=q["version"]) for q in (ok, empty, every, off)] + [dict(id=stale["id"], version=99)]

    def bulk(questions, langs=("en",), headers=shop, **kw):
        return client.post(QUESTIONS + "/approve", headers=headers, json=dict(questions=questions, langs=langs, **kw))

    def get(q):
        return client.get(f"{QUESTIONS}/{q['id']}", headers=shop).json()

    assert bulk(picked, langs=()).status_code == bulk(picked, langs=("xx",)).status_code == 400
    assert bulk(picked, headers=admin_h | {"X-Department": "1"}).status_code == 404
    assert get(ok)["status"] == "draft"
    res = bulk(picked).json()
    assert res["approved"] == 1
    assert {s["code"]: s["reason"] for s in res["skipped"]} == {
        "B2": "no_answer", "B3": "all_correct", "B4": "disabled", "B5": "changed"}
    assert get(ok)["status"] == "approved" and get(ok)["reviewed_by"] and get(every)["status"] == "draft"
    # 已核对的再核对一次：语言一样不产生新记录
    again = get(ok)
    assert bulk([dict(id=ok["id"], version=again["version"])]).json() == {"approved": 1, "skipped": []}
    assert get(ok)["version"] == again["version"] and get(ok)["approved_langs"] == again["approved_langs"]
    assert bulk([dict(id=every["id"], version=every["version"])], confirm_all_correct=True).json()["approved"] == 1
    assert get(every)["status"] == "approved"


def test_group_import(client, shop):
    q = create(client, shop, CHOICE | {"group": "G"})
    row = ["EN", "Pick", "T1", "single", "A. One\nB. Two", "B"]
    commit(client, shop, preview(client, shop, workbook(STANDARD, row)))   # 旧表没有 Group 列：不清掉
    url = f"{QUESTIONS}/{q['id']}"
    assert client.get(url, headers=shop).json()["group"] == "G"
    book = load_workbook(BytesIO(client.get(BASE + "/export", headers=shop).content))
    head = [c.value for c in book.active[1]]
    cell = book.active.cell(2, head.index("Group") + 1)
    assert cell.value == "G"
    assert preview(client, shop, book)["summary"]["unchanged"] == 1
    cell.value = "H"
    commit(client, shop, preview(client, shop, book))
    q = client.get(url, headers=shop).json()
    assert q["group"] == "H" and q["status"] == "approved"
