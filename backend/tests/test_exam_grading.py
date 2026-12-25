"""判分、盲改、考后可见性和评语任务。"""
import json
from datetime import timedelta
from io import BytesIO
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic import command
from openpyxl import load_workbook

from app import exam_comments as comments, exam_grading as grading, migrate
from app.config import get_settings
from app.db import SessionLocal
from app.exam_grading import norm, score
from app.models import AuditLog, Exam, ExamAssignment, ExamComment, ExamRuling, Role, Worker
from .test_analysis import llm
from .test_exam_bank import BASE, CHOICE, shop
from .test_exam_papers import MINE, PAPERS, approved, assignment, draft, error, ok, publish, room
from .test_migrations import engine

FILL = dict(code="fill", type="blank", stem={"en": "Power ___"}, answer=[["mW", "milliwatt"]])
SETTINGS = BASE + "/settings"


def test_migration(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0059")
        roles = sa.Table("roles", sa.MetaData(), autoload_with=db)
        for code in ("dept_admin", "other"):
            if not db.scalar(sa.select(roles.c.id).where(roles.c.code == code)):
                db.execute(roles.insert().values(code=code, name_zh="x", name_sr="x", name_en="x",
                    login_mode="pin", show_on_top=False, sort_order=9, is_builtin=False, permissions={"x": "team"}))
        stmt = sa.select(roles.c.code, roles.c.permissions)
        before = dict(db.execute(stmt).all())
        command.upgrade(cfg, "0060")
        assert dict(db.execute(stmt).all()) == {
            k: v | {"exam.grade": "dept" if k == "dept_admin" else "none"} for k, v in before.items()}
        command.downgrade(cfg, "0059")
        assert "exam_comments" not in sa.inspect(db).get_table_names()
        assert "override" not in {c["name"] for c in sa.inspect(db).get_columns("exam_items")}
        assert before == dict(db.execute(stmt).all())


def test_grade():
    assert norm(" 10,2\n µF .") == norm("10.2μF")
    assert norm("10²") != norm("102")
    assert norm("mW") != norm("MW") and norm("kWh") != norm("KWH")
    assert norm("РЕЛЕЈ") == norm("relej")
    assert norm("čekić") == norm("C\u030CEKIC\u0301")

    def state(kind, answer, override=None):
        item = SimpleNamespace(id=1, position=1, override=override)
        return grading.Question(item, SimpleNamespace(content=dict(type=kind, answer=answer))).state

    assert state("single", "B")("B") == state("tf", False)(False) == "correct"
    assert state("single", "B")("A") == state("tf", False)(True) == "wrong"
    assert state("tf", False)(None) == "blank"
    assert state("multi", ["B", "A"])(["A", "B"]) == "correct"
    assert state("multi", ["A", "B"])(["B"]) == state("multi", ["A"])(["A", "B"]) == "wrong"
    assert state("tf", False, {"answer": True})(True) == "correct"
    assert state("multi", ["A"], {"void": True})(None) == "void"
    mark = state("blank", [["mW"], ["a", "10,5"]])
    assert mark(["mW", "10.5"]) == "correct" and mark(["MW", "a"]) == "pending"
    assert mark(["", "a"]) == "wrong" and mark([" ", ""]) == "blank"
    states = ["correct", "correct", "pending", "void"]
    assert score(states, 66) == dict(correct=2, total=3, percent=66, pending=1, passed=True)
    assert score(states, 67)["passed"] is None and score(states, 100)["passed"] is None
    assert score(states + ["blank"], 76)["passed"] is False
    assert score(["blank"], 0)["passed"] is True


def get(client, url, user):
    res = client.get(url, headers=user)
    assert res.status_code == 200, res.text
    return res.json()


def take(client, user, *values, submit=True):
    mine = assignment(client, user)
    data = ok(client.post(mine + "/start", headers=user))
    session = dict(session=data["session"])
    for item, value in zip(data["items"], values):
        ok(client.put(f"{mine}/answers/{item['id']}", headers=user, json=dict(session, seq=1, value=value)))
    if submit:
        ok(client.post(mine + "/submit", headers=user, json=session))
    return mine + "/result"


def test_resume_without_question_order(client, room, shop, monkeypatch):
    ids = [approved(client, shop, CHOICE | dict(code=code))["id"] for code in ("S1", "S2")]
    _, d = publish(client, room, *ids)
    paper = [i["id"] for i in d["items"]]
    mine = assignment(client, room.one)
    with SessionLocal() as db:
        a = db.get(ExamAssignment, int(mine.split("/")[-1]))
        a.status, a.started_at, a.deadline_at = "in_progress", room.now, room.now + timedelta(minutes=10)
        a.option_order = {str(i): ["B", "A"] for i in paper}
        db.commit()
        assert db.scalar(sa.select(ExamAssignment.question_order.is_(None)).where(ExamAssignment.id == a.id))
    monkeypatch.setattr("app.routers.exam_mine.SystemRandom.shuffle", lambda self, keys: pytest.fail("reshuffled"))
    resumed = ok(client.post(mine + "/start", headers=room.one))
    assert [i["id"] for i in resumed["items"]] == paper
    room.now += timedelta(hours=1)
    items = get(client, mine + "/result", room.one)["items"]
    assert [(i["id"], i["no"], i["answer"]) for i in items] == [(paper[0], 1, "A"), (paper[1], 2, "A")]


def test_shuffled_result_and_basis(client, room, shop, monkeypatch, ai):
    r = room
    first = CHOICE | dict(options=[dict(o, key=k) for o, k in zip(CHOICE["options"], "XZ")], answer="Z")
    questions = [first, CHOICE | dict(code="S2", category={"en": "Other"}), FILL, FILL | dict(code="F2")]
    url, d = publish(client, r, *(approved(client, shop, q)["id"] for q in questions), shuffle_questions=True)
    s1, s2, f1, f2 = [i["id"] for i in d["items"]]
    monkeypatch.setattr("app.routers.exam_mine.SystemRandom.shuffle", lambda self, keys: keys.reverse())
    mine = take(client, r.one, "B", "A", ["other"], ["mW"])
    group, = get(client, url + "/review", r.manager)["items"]
    assert (group["item_id"], group["no"]) == (f2, 4)
    rule = dict(item_id=f2, value=["other"], correct=False)
    assert client.post(url + "/review", headers=r.manager, json=rule).status_code == 200
    r.now += timedelta(hours=1)
    assert comments.run_due() == 1
    result = get(client, mine, r.one)
    person = get(client, f"{url}/results/{r.one_id}", r.manager)
    assert result["score"] == person["score"] and result["score"]["correct"] == 2
    assert result["by_category"] == person["by_category"]
    assert [g["category"]["en"] for g in result["by_category"]] == ["Shapes", "Other", ""]
    assert result["comment"]["source"] == "ai" and person["comment_status"] == "done"
    assert "question_order" not in str((result, person))
    assert [(i["id"], i["no"], i["value"], i["state"]) for i in result["items"]] == [
        (s2, 1, "B", "wrong"), (s1, 2, "A", "correct"), (f2, 3, ["other"], "wrong"), (f1, 4, ["mW"], "correct")]
    assert [(i["id"], i["no"], i["value"]) for i in person["items"]] == [
        (s1, 1, "Z"), (s2, 2, "A"), (f1, 3, ["mW"]), (f2, 4, ["other"])]
    assert result["items"][1]["answer"] == "A" and person["items"][0]["answer"] == "Z"
    stats = get(client, url + "/results", r.manager)["items"]
    assert [(i["id"], i["correct"]) for i in stats] == [(s1, 1), (s2, 0), (f1, 1), (f2, 0)]
    book = load_workbook(BytesIO(client.get(url + "/results.xlsx?lang=en", headers=r.manager).content))
    assert [cell.value for cell in book.worksheets[2]["A"][1:]] == [q["code"] for q in questions]
    with SessionLocal() as db:
        ident = result["id"]
        sheet = grading.Batch(db, [d["id"]], [ident]).sheet(db.get(Exam, d["id"]), ident)
        expected = grading.digest([(s1, "correct", "Z"), (s2, "wrong", "B"),
                                   (f1, "correct", FILL["answer"]), (f2, "wrong", FILL["answer"])])
        assert sheet.basis == db.get(ExamComment, ident).basis == expected


def test_review_key_and_late_submit(client, room, shop):
    r = room
    url, d = publish(client, r, approved(client, shop, FILL)["id"], approved(client, shop, FILL | dict(code="fill2"))["id"])
    item = d["items"][0]["id"]
    key, review = f"{url}/items/{item}/key", url + "/review"
    one = take(client, r.one, ["VOLT"])
    two = take(client, r.two, [" v olt."], submit=False)
    assert get(client, one, r.one)["score"]["pending"] == 1
    error(client.get(two, headers=r.two), "exam not finished")
    assert get(client, PAPERS, r.issuer)[0]["pending"] == get(client, url, r.manager)["pending"] == 1
    assert client.get(review, headers=r.issuer).status_code == 404
    group, = get(client, review, r.manager)["items"]
    assert group["answers"] == [dict(value=["VOLT"], state="pending", count=1, ruled_by=None, ruled_at=None, suggestion=None)]
    body = dict(item_id=item, value=["VOLT"], correct=True)
    for bad in ([" v olt."], ["unknown"], []):
        error(client.post(review, headers=shop, json=dict(body, value=bad)), "exam value invalid", 400)
    result = client.post(review, headers=r.manager, json=body).json()
    assert result["items"][0]["answers"][0]["ruled_by"] == "manager"
    assert get(client, one, r.one)["score"]["correct"] == 1
    r.now += timedelta(minutes=10)
    assert get(client, two, r.two)["score"]["correct"] == 1
    assert get(client, review, r.manager)["items"][0]["answers"][0]["count"] == 2
    assert client.post(review, headers=shop, json=dict(body, correct=False)).status_code == 200
    assert get(client, MINE, r.one)[0]["score"]["correct"] == get(client, two, r.two)["score"]["correct"] == 0
    with SessionLocal() as db:
        assert db.scalars(sa.select(ExamRuling).where(ExamRuling.item_id == item)).one().correct is False
    change = dict(revision=d["revision"], reason="unit")
    error(client.put(key, headers=shop, json=dict(change, reason=" ")), "exam reason required", 400)
    for bad in ("V", [[""]], [[2]], [["a"], ["b"]]):
        error(client.put(key, headers=shop, json=dict(change, answer=bad)), "exam answer required", 400)
    assert client.put(key, headers=r.issuer, json=change).status_code == 404
    updated = client.put(key, headers=shop, json=dict(change, answer=[["volt"]])).json()
    assert updated["revision"] == d["revision"] + 1 and updated["items"][0]["original_answer"] == FILL["answer"]
    assert not get(client, review, shop)["items"]
    assert get(client, two, r.two)["score"]["correct"] == 1
    error(client.put(key, headers=shop, json=change), "exam paper changed")
    void = client.put(key, headers=shop, json=dict(change, void=True, revision=updated["revision"])).json()
    assert void["items"][0]["override"] == "void"
    assert get(client, one, r.one)["score"]["total"] == 1
    change["revision"] = void["revision"]
    error(client.put(f"{url}/items/{d['items'][1]['id']}/key", headers=shop, json=dict(change, void=True)),
          "exam needs questions", 400)
    assert client.put(key, headers=shop, json=change).json()["items"][0]["override"] is None
    assert get(client, review, shop)["items"][0]["answers"][0]["state"] == "wrong"
    with SessionLocal() as db:
        logs = db.scalars(sa.select(AuditLog).where(AuditLog.entity == "exam_paper",
                          AuditLog.entity_id == str(d["id"]), AuditLog.action.in_(["rule", "key"]))).all()
        assert len(logs) == 5 and all(set(row.extra) <= {"item_id", "reason"} for row in logs)


def test_visibility_export_and_scope(client, room, shop, admin_h, monkeypatch):
    r = room
    q = approved(client, shop, CHOICE | dict(options=[dict(o, key=k) for o, k in zip(CHOICE["options"], "XZ")],
                                             answer="X"), picture=True)
    multi = approved(client, shop, CHOICE | dict(code="M", type="multi", answer=["A"]))
    url, d = publish(client, r, q["id"], multi["id"])
    monkeypatch.setattr("app.routers.exam_mine.SystemRandom.shuffle", lambda self, keys: keys.reverse())
    mine = take(client, r.one, "B", ["A"])
    error(client.get(mine, headers=r.two), "exam not finished")
    person = f"{url}/results/{r.one_id}"
    assert client.get(person, headers=admin_h).status_code == 404
    assert client.get(url + "/results.xlsx", headers=admin_h).status_code == 404
    assert client.get(url + "/review", headers=admin_h).status_code == 404
    assert not get(client, url, r.issuer)["can"]["answers"]
    for path in (url, url + "/results", person):
        limited = ok(client.get(path, headers=r.issuer))
        assert "original_answer" not in str(limited) and "secret" not in str(limited)
    assert not limited["answers_visible"]
    assert limited["items"][0]["value"] == "X" and limited["items"][1]["value"] == ["B"]
    assert get(client, person, r.manager)["items"][0]["answer"] == "X"
    error(client.put(f"{url}/results/{r.two_id}/comment", headers=shop, json={"text": {}}), "exam not finished")
    text = dict(sr="Добро", en="=1+1")
    edited = client.put(person + "/comment", headers=r.manager, json=dict(text=text)).json()
    assert edited["comment"]["manual"]["sr"] == "Dobro" and edited["comment_status"] == "edited"
    before = ok(client.get(mine, headers=r.one))
    assert before["score"]["percent"] == 50 and not before["comment"]["text"] and before["items"] is None
    r.now += timedelta(hours=1)
    after = get(client, mine, r.one)
    assert after["comment"]["source"] == "manual" and after["comment"]["text"]["sr"] == "Dobro"
    first, second = after["items"]
    assert first["value"] == first["answer"] == "B" and first["options"][1] == {"key": "B", "en": "One"}
    assert second["answer"] == ["B"] and second["value"] == ["A"]
    assert first["explanation"] == {"en": "secret"} and "note" not in first
    assert client.get(first["image_url"]).status_code == 200
    assert client.get(first["image_url"], headers=r.two).status_code == 404
    res = get(client, url + "/results", r.issuer)
    assert res["summary"] == dict(submitted=1, absent=1, passed=0, failed=1, undecided=0, average=50.0)
    assert res["people"][1]["score"] is None and res["items"][0]["correct"] == 1
    xlsx = client.get(url + "/results.xlsx?lang=en", headers=r.issuer)
    book = load_workbook(BytesIO(xlsx.content))
    assert book.sheetnames == ["Results", "By category", "Question accuracy"]
    assert book.active["K2"].data_type == "s" and book.active["K2"].value == "=1+1"
    assert book.active["D2"].value == r.now.astimezone(get_settings().tz).replace(tzinfo=None) - timedelta(hours=1)
    assert book.active["C3"].value == "Absent" and "secret" not in str(list(book.worksheets[2].values))
    for lang, name in (("zh", "成绩"), ("sr", "Rezultati")):
        response = client.get(url + "/results.xlsx?lang=" + lang, headers=r.issuer)
        assert load_workbook(BytesIO(response.content)).active.title == name
    with SessionLocal() as db:
        assert db.scalar(sa.select(AuditLog.id).where(AuditLog.entity == "exam_paper",
                         AuditLog.entity_id == str(d["id"]), AuditLog.action == "export"))
        db.get(Role, r.role).permissions = {"exam.grade": "dept"}
        db.commit()
    detail = get(client, url, r.issuer)
    assert detail["can"] == dict(assign=False, grade=True, answers=True)
    assert client.get(detail["items"][0]["image_url"]).status_code == 200
    assert client.post(PAPERS, headers=r.issuer, json=r.body).status_code == 404
    teams = get(client, PAPERS + "/people", r.manager)["teams"]
    assert next(w for t in teams for w in t["workers"] if w["id"] == r.issuer_id)["blocked"] == "answers"


def test_draft_and_cutoff(client, room, shop):
    r = room
    q = approved(client, shop, FILL)
    url, _ = draft(client, r, q["id"])
    for path in ("/results", "/review", "/results.xlsx", f"/results/{r.one_id}"):
        error(client.get(url + path, headers=shop), "exam not open")
    url, _ = publish(client, r, q["id"])
    take(client, r.one, ["different"])
    r.now += timedelta(days=1)
    assert get(client, PAPERS, shop)[0]["pending"] == 1
    # 隐藏后列表不再提醒待复核，打开仍然看得到
    d = get(client, url, shop)
    assert client.put(url + "/hidden", headers=shop, json=dict(hidden=True, revision=d["revision"])).status_code == 200
    assert get(client, PAPERS, shop)[0]["pending"] == 0 and get(client, url, shop)["pending"] == 1
    d = get(client, url, shop)
    assert client.put(url + "/hidden", headers=shop, json=dict(hidden=False, revision=d["revision"])).status_code == 200
    assert get(client, PAPERS, shop)[0]["pending"] == 1
    r.now += timedelta(days=60)
    assert get(client, PAPERS, shop)[0]["pending"] == 0
    assert get(client, url, shop)["pending"] == 1
    error(client.post(url + "/comments/retry", headers=shop, json={}), "exam comments off")


def feedback(_):
    return json.dumps({l: dict(strengths="Добро", weaknesses="Focus", advice="Study") for l in ("zh", "sr", "en")})


@pytest.fixture
def ai(room, llm, monkeypatch):
    # 测试共用库，定时任务只处理本用例的试卷。
    due = comments._due
    monkeypatch.setattr(comments, "_due", lambda now: due(now).where(Exam.department_id == room.dept))
    llm.reply = feedback
    return llm


def test_ai_review_privacy_outdated(client, room, shop, admin_h, ai, monkeypatch):
    r = room
    assert get(client, SETTINGS, admin_h) == dict(ai_comments=True, configured=True)
    assert client.get(SETTINGS, headers=r.manager).status_code == 403
    assert client.put(SETTINGS, headers=r.manager, json=dict(ai_comments=False)).status_code == 403
    q, fill = approved(client, shop), approved(client, shop, FILL)
    url, d = publish(client, r, q["id"], fill["id"])
    retry = url + "/comments/retry"
    monkeypatch.setattr("app.routers.exam_mine.SystemRandom.shuffle", lambda self, keys: None)
    with SessionLocal() as db:
        db.get(Worker, r.one_id).name = "StudentName"
        db.commit()
    mine = take(client, r.one, "A", ["personal-input"])
    error(client.post(retry, headers=shop, json={}), "exam not closed")
    assert comments.run_due() == 0
    r.now += timedelta(hours=1)
    assert comments.run_due() == 0
    body = dict(item_id=d["items"][1]["id"], value=["personal-input"], correct=False)
    assert client.post(url + "/review", headers=shop, json=body).status_code == 200
    assert client.post(retry, headers=shop, json={}).json() == {"queued": 1}
    person = f"{url}/results/{r.one_id}"
    assert get(client, person, shop)["comment"]["status"] == "queued"
    assert client.put(SETTINGS, headers=admin_h, json=dict(ai_comments=False)).status_code == 200
    try:
        assert comments.run_due() == 0 and not ai.bodies
        error(client.post(retry, headers=shop, json={}), "exam comments off")
    finally:
        client.put(SETTINGS, headers=admin_h, json=dict(ai_comments=True))
    assert comments.run_due() == 1
    assert comments.run_due() == 0
    sent, = ai.bodies
    assert all(token not in str(sent) for token in ("StudentName", "personal-input", "Day", "Quiz", "private"))
    wrong = json.loads(sent["messages"][1]["content"])["mistakes"]
    assert wrong[0]["chosen"] == ["One"] and wrong[0]["correct"] == ["Two"] and wrong[1]["chosen"] == "wrong"
    comment = get(client, mine, r.one)["comment"]
    assert comment["source"] == "ai" and comment["text"]["sr"] == "Dobro\n\nFocus\n\nStudy"
    key = f"{url}/items/{d['items'][0]['id']}/key"
    assert client.put(key, headers=shop, json=dict(answer="A", revision=d["revision"], reason="fix")).status_code == 200
    assert get(client, person, shop)["comment_status"] == "outdated"
    assert get(client, mine, r.one)["comment"]["text"] is None and comments.run_due() == 0
    assert client.post(retry, headers=shop, json=dict(worker_ids=[r.two_id])).json() == {"queued": 0}
    assert client.post(retry, headers=shop, json={}).json() == {"queued": 1}
    assert comments.run_due() == 1
    manual = person + "/comment"
    assert client.put(manual, headers=shop, json=dict(text={"sr": "Вежбај"})).status_code == 200
    assert get(client, mine, r.one)["comment"]["text"]["sr"] == "Vežbaj"
    assert client.post(retry, headers=shop, json={}).json() == {"queued": 0}
    assert client.put(manual, headers=shop, json=dict(text={})).json()["comment"]["status"] == "done"
    assert get(client, mine, r.one)["comment"]["source"] == "ai"
    assert client.put(manual, headers=shop, json=dict(text={"en": "x" * 4001})).status_code == 422


def test_ai_retries_and_manual_race(client, room, shop, ai):
    r = room
    url, d = publish(client, r, approved(client, shop)["id"])
    mine = take(client, r.one)
    person = f"{url}/results/{r.one_id}"
    r.now += timedelta(hours=1)
    ai.status = 500
    for _ in range(3):
        assert comments.run_due() == 1
        r.now += timedelta(minutes=4)
        assert comments.run_due() == 0
        r.now += timedelta(minutes=1)
    assert len(ai.bodies) == 3 and comments.run_due() == 0
    assert get(client, person, shop)["comment_status"] == "failed"
    assert client.post(url + "/comments/retry", headers=shop, json={}).json()["queued"] == 1
    ai.status = 200
    edits = []

    def during_call(body):
        edits.append(client.put(person + "/comment", headers=shop, json=dict(text=dict(en="Read this"))))
        return feedback(body)

    ai.reply = during_call
    assert comments.run_due() == 1 and edits[0].status_code == 200
    info = get(client, person, shop)["comment"]
    assert info["status"] == "edited" and info["ai"] is None
    assert get(client, mine, r.one)["comment"]["text"]["en"] == "Read this"
    assert comments.run_due() == 0


def test_ai_batch_limit_stale_and_basis(client, room, shop, ai):
    r = room
    url, d = publish(client, r, approved(client, shop)["id"])
    mine = take(client, r.one)
    r.now += timedelta(hours=1)
    def query_count():
        queries = []
        engine = SessionLocal.kw["bind"]

        def record(conn, cursor, sql, *args):
            if sql.startswith("SELECT"):
                queries.append(sql)

        sa.event.listen(engine, "before_cursor_execute", record)
        try:
            get(client, url + "/results", shop)
        finally:
            sa.event.remove(engine, "before_cursor_execute", record)
        return len(queries)

    before = query_count()
    with SessionLocal() as db:
        ident = int(mine.split("/")[-2])
        db.add(ExamComment(assignment_id=ident, status="running", updated_at=r.now - timedelta(minutes=16)))
        for n in range(20):
            w = Worker(name=f"test {n}", department_id=r.dept)
            db.add(w)
            db.flush()
            db.add(ExamAssignment(worker_id=w.id, exam_id=d["id"], status="submitted", submitted_at=r.now))
        db.commit()
    assert query_count() <= before  # 增加 20 个考生不应多查 SQL
    barrier, lock = Barrier(3, timeout=5), Lock()
    active = peak = calls = 0
    changes = []

    def reply(body):
        nonlocal active, peak, calls
        with lock:
            calls += 1
            index = calls
            active += 1
            peak = max(peak, active)
        if index <= 3:
            barrier.wait()
        if index == 1:
            changes.append(client.put(f"{url}/items/{d['items'][0]['id']}/key", headers=shop,
                                      json=dict(answer="A", reason="correct", revision=d["revision"])))
        with lock:
            active -= 1
        return feedback(body)

    ai.reply = reply
    assert comments.run_due() == 20 and calls == 20 and peak == 3
    assert changes[0].status_code == 200
    assert get(client, mine, r.one)["comment"]["text"] is None
    assert comments.run_due() == 4 and comments.run_due() == 0
    assert get(client, mine, r.one)["comment"]["source"] == "ai"


def test_comment_validation_and_sampling():
    for bad in ("{}", "[]", feedback(None).replace("Study", ""), feedback(None).replace("Study", "x" * 4001)):
        with pytest.raises(ValueError):
            comments.parse_comment(bad)
    questions = []
    for i in range(45):
        cat = dict(en="large" if i < 40 else "small", sr="", zh="")
        data = FILL | dict(category=cat, explanation=dict(en="", sr="Tekst", zh="解析"))
        questions.append(grading.Question(SimpleNamespace(id=i, position=i, override=None), SimpleNamespace(content=data)))
    sheet = grading.Sheet(questions, {}, 50)
    mistakes = json.loads(comments.messages(sheet)[1]["content"])["mistakes"]
    assert len(mistakes) == 25 and sum(m["category"] == "small" for m in mistakes) == 5
    assert all(m["chosen"] == "no answer" and m["explanation"] == "Tekst" for m in mistakes)


def test_show_answers(client, room, shop):
    r = room
    url, d = draft(client, r, approved(client, shop)["id"], approved(client, shop, FILL)["id"], show_answers=False)
    switch = url + "/show-answers"
    error(client.put(switch, headers=r.issuer, json=dict(show=True, revision=d["revision"])), "exam not open")
    d = ok(client.post(url + "/publish", headers=r.issuer, json=dict(revision=d["revision"])))
    assert d["show_answers"] is False
    mine = take(client, r.one, "A", ["mW"])
    open_ = get(client, mine, r.one)
    assert open_["items"] is None and open_["show_answers"] is False
    r.now += timedelta(hours=2)
    hidden = get(client, mine, r.one)["items"]
    assert [i["no"] for i in hidden] == [1, 2] and hidden[1]["state"] == "correct"
    assert all(i["answer"] is None and i["explanation"] is None and i["stem"] and i["value"] for i in hidden)
    assert get(client, f"{url}/results/{r.one_id}", r.manager)["items"][0]["answer"]
    with SessionLocal() as db:
        ident = int(mine.split("/")[-2])
        sheet = grading.Batch(db, [d["id"]], [ident]).sheet(db.get(Exam, d["id"]), ident)
    sheet.states = dict.fromkeys(sheet.states, "wrong")
    for show in (True, False):
        prompt, data = (m["content"] for m in comments.messages(sheet, show))
        assert (comments.HIDDEN in prompt) is not show
        assert all(("correct" in m) is ("explanation" in m) is show for m in json.loads(data)["mistakes"])
    revision = get(client, url, r.issuer)["revision"]
    error(client.put(switch, headers=r.issuer, json=dict(show=True, revision=revision - 1)), "exam paper changed")
    assert client.put(switch, headers=r.one, json=dict(show=True, revision=revision)).status_code == 404
    for _ in range(2):   # 第二次没有变化，不再留痕
        d = ok(client.put(switch, headers=r.issuer, json=dict(show=True, revision=revision)))
        revision = d["revision"]
    assert all(i["answer"] is not None and i["explanation"] for i in get(client, mine, r.one)["items"])
    with SessionLocal() as db:
        logs = db.scalars(sa.select(AuditLog).where(AuditLog.entity == "exam_paper", AuditLog.entity_id == str(d["id"]),
                                                    AuditLog.action == "answers")).all()
        assert len(logs) == 1


def test_scores_permission_migration(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0068")
        roles = sa.Table("roles", sa.MetaData(), autoload_with=db)
        want = {"s_none": ({}, "none"), "s_assign": ({"exam.assign": "dept"}, "dept"),
                "s_grade": ({"exam.grade": "all"}, "dept"), "s_bank": ({"exam.manage": "dept"}, "none")}
        for code, (perms, _) in want.items():
            db.execute(roles.insert().values(code=code, name_zh="x", name_sr="x", name_en="x", login_mode="pin",
                       show_on_top=False, sort_order=9, is_builtin=False, permissions=perms))
        stmt = sa.select(roles.c.code, roles.c.permissions).where(roles.c.code.in_(want))
        command.upgrade(cfg, "0069")
        assert {k: p["exam.scores"] for k, p in db.execute(stmt)} == {k: v for k, (_, v) in want.items()}
        command.downgrade(cfg, "0068")
        assert dict(db.execute(stmt).all()) == {k: p for k, (p, _) in want.items()}


def test_roster_scores(client, room, shop, admin_h):
    r, scores = room, BASE + "/scores"

    def role(value, **extra):
        with SessionLocal() as db:
            db.get(Role, r.role).permissions = {"exam.scores": value, **extra}
            db.commit()

    role("none", **{"exam.assign": "dept"})
    q = approved(client, shop, FILL)
    first, a = publish(client, r, q["id"], worker_ids=[r.one_id, r.other_id])
    take(client, r.one, ["mW"])
    take(client, r.other, ["different"])  # 不在这个班组
    error(client.get(scores, headers=r.issuer), "exam not found", 404)  # 能出卷但设了「不能」
    assert get(client, scores, shop) == dict(options=[], exam=None, scores=[], can=dict(open=True, grade=True))  # 没结束的不列
    r.now += timedelta(hours=2)
    _, b = publish(client, r, q["id"], team_ids=[], worker_ids=[r.two_id], closes_at=(r.now + timedelta(hours=1)).isoformat())
    r.now += timedelta(hours=2)
    data = get(client, scores, shop)  # 默认最近结束的一场
    assert [o["id"] for o in data["options"]] == [b["id"], a["id"]] and data["exam"] == b["id"]
    assert data["scores"] == [dict(worker_id=r.two_id, status="absent", score=None)]
    data = get(client, scores + f"?exam={a['id']}", shop)
    by = {s["worker_id"]: s for s in data["scores"]}
    assert by[r.one_id]["score"]["passed"] is True and by[r.other_id]["score"]["passed"] is None
    assert get(client, scores + "?exam=0", shop)["scores"] == []
    # 本车间：看全部，点不开答题情况；本班组：只有本班组的人
    role("dept")
    data = get(client, scores + f"?exam={a['id']}", r.issuer)
    assert {s["worker_id"] for s in data["scores"]} == set(by) and data["can"] == dict(open=False, grade=False)
    assert client.get(first + "/results", headers=r.issuer).status_code == 404
    role("team")
    ids = {s["worker_id"] for s in get(client, scores + f"?exam={a['id']}", r.issuer)["scores"]}
    assert r.one_id in ids and r.other_id not in ids
    assert client.get(scores, headers=r.issuer | {"X-Department": "1"}).status_code == 404  # 别的车间
    assert client.get(scores, headers=r.one).status_code == 404  # 普通成员
    # 只能看分数的人照样可以被安排考试
    teams = get(client, PAPERS + "/people", shop)["teams"]
    assert next(w for t in teams for w in t["workers"] if w["id"] == r.issuer_id)["blocked"] is None
    # 选着的那场被隐藏：换成最近的一场；员工调走后不再出现
    d = get(client, first, shop)
    assert client.put(first + "/hidden", headers=shop, json=dict(hidden=True, revision=d["revision"])).status_code == 200
    data = get(client, scores + f"?exam={a['id']}", shop)
    assert data["exam"] == b["id"] and len(data["options"]) == 1
    with SessionLocal() as db:
        w = db.get(Worker, r.two_id)
        w.department_id, w.team_id = 1, None
        db.commit()
    assert get(client, scores, shop)["scores"] == []
