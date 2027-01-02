"""问答语言、图纸引用和查看历史时的权限。只用虚构资料和模拟回答。"""

import json
import re

import httpx
import pytest
from sqlalchemy import event, select

from app import assistant, feishu_chat, outbound, translation_service
from app.config import get_settings
from app.db import SessionLocal
from app.models import AiQuestion, AppSetting, EquipmentDoc, EquipmentDocChunk, User
from .test_account_limits import ok
from .test_assistant import equip  # noqa: F401
from .test_company_2b import equipment
from .test_feishu_chat import ON, bound, say
from .test_plant_scope import factory  # noqa: F401


@pytest.mark.parametrize("question,ui,expected", [
    ("PLC 图纸在哪", "sr", "zh"), ("show 一下 MCC 图", "en", "zh"),
    ("QF-123 的接线图", "en", "zh"), ("Where is the 半自磨机 drawing?", "zh", "en"),
    ("Where is the 半自磨机2号 drawing?", "sr", "en"), ("MCC wiring 图纸", "en", "zh"),
    ("Show me the PLC diagram", "sr", "en"), ("Gde je crtez za 半自磨机?", "en", "sr"),
    ("Где је цртеж?", "zh", "sr"), ("Pronađi šemu", "en", "sr"),
    *[(word, "en", "sr") for word in "gde koji sta crtez kvar pokazi uputstvo".split()],
    ("motor", "sr", "sr"), ("motor", "zh", "en"), ("motor", "en", "en"),
    ("QF-123", "zh", "zh"), ("PLC", "sr", "sr"), ("PLC", "zh", "zh"), ("123", "en", "en"),
])
def test_question_lang(question, ui, expected):
    assert assistant.question_lang(question, ui) == expected


def drawing(eq, active=True):
    with SessionLocal.begin() as db:
        doc = EquipmentDoc(equipment_id=eq["id"], title="示例图", title_en="Wiring [A]", title_sr="Šema",
                           filename="demo.pdf", path="demo.pdf", content_type="application/pdf",
                           size=12, created_by=1, is_active=active)
        db.add(doc)
        db.flush()
        db.add(EquipmentDocChunk(doc_id=doc.id, seq=0, page=12, text="demoCircuit"))
        return doc.id


@pytest.fixture
def replies(monkeypatch):
    messages, prompts = [], []

    def post(client, cfg, body, **kwargs):
        prompts.append(body["messages"].copy())
        return {"choices": [{"message": messages.pop(0)}]}

    monkeypatch.setattr(get_settings(), "deepseek_api_key", "test-key")
    monkeypatch.setattr(assistant, "_post", post)
    return messages, prompts


def test_document_tools_and_answer(client, leader_h, equip, replies, monkeypatch):
    did = drawing(equip)
    url = f"#doc-{did}"
    messages, prompts = replies

    def history_with_tasks(ctx, equipment):
        # 已有 60 条任务来源时，接口仍须带上正文链接对应的资料。
        for i in range(60):
            ctx.sources[("task", i)] = dict(type="task", id=i, title="Demo")
        return assistant.tool_equipment_history(ctx, equipment)

    monkeypatch.setitem(assistant.TOOLS, "equipment_history", history_with_tasks)
    calls = [("equipment_history", {}), ("search_documents", {"query": "demoCircuit"}),
             ("search_documents", {"query": "Wiring"})]
    messages.append({"tool_calls": [
        {"id": str(i), "function": {"name": name, "arguments": json.dumps(dict(args, equipment=equip["code"]))}}
        for i, (name, args) in enumerate(calls)]})
    keep = (f"[doc {did}]({url}-12) [doc {did}](https://example.invalid/doc {did}) "
            f"`doc {did}`\n```text\ndoc {did}\n```\ndoc 999999 [#123]")
    messages.append({"content": f"(doc {did} / doc_id {did}) Document {did} {keep}"})
    got = ok(client.post("/api/assistant/ask", headers=leader_h,
                         json={"question": "Where is the 半自磨机 drawing?", "lang": "zh"}))
    prompt = prompts[0][0]["content"]
    assert "Answer in English" in prompt and "explicitly requests another language" in prompt
    assert "[Title](#doc-4-12)" in prompt and "Translate it into the answer language" in prompt
    history, text, meta = [json.loads(m["content"]) for m in prompts[1] if m["role"] == "tool"]
    assert history["equipment"][0]["documents"] == [{"title": "Wiring [A]", "link": url}]
    assert text["results"][0]["link"] == url + "-12" and text["results"][0]["doc"] == "Wiring [A]"
    assert meta["results"][0]["link"] == url
    link = rf"[Wiring \[A\]]({url}-12)"  # 只命中第 12 页，裸编号也带页码
    assert got["answer"] == f"({link} / {link}) {link} {keep}"
    assert len(got["sources"]) == 60 and got["sources"][0]["type"] == "doc"
    with SessionLocal() as db:
        assert db.get(AiQuestion, got["id"]).lang == "en"


def test_followup_and_history_check_current_visibility(client, admin_h, factory, replies):
    a, _, c, viewer, _ = factory
    local, foreign = equipment(client, a), equipment(client, c, company_shared=True)
    did, shared, deleted = drawing(local), drawing(foreign), drawing(local, active=False)
    messages, _ = replies
    links = f"[A](#doc-{did}-12) [B](#doc-{shared}) [A](#doc-{did})"
    messages.append({"content": links})
    first = ok(client.post("/api/assistant/ask", headers=viewer.h, json={"question": "Show drawings"}))
    assert first["answer"] == links and {s["id"] for s in first["sources"]} == {did, shared}
    ok(client.patch(f"/api/equipment/{foreign['id']}", headers=c.h, json={"company_shared": False}))
    messages.append({"content": links + f" [C](#doc-{deleted}) [D](#doc-999999) doc {shared}"})
    second = ok(client.post("/api/assistant/ask", headers=viewer.h, json={
        "question": "Gde je crtez?", "history": [dict(id=first["id"], role="assistant", content=links)]}))
    assert second["answer"] == f"[A](#doc-{did}-12) B [A](#doc-{did}) C D doc {shared}"
    source = dict(type="doc", id=did, title="Šema", filename="demo.pdf", equipment=local["code"], page=None)
    assert second["sources"] == [dict(source, page=12)]

    def history(headers):
        rows = ok(client.get("/api/assistant/history?all_users=true", headers=headers))
        return {row["id"]: row["docs"] for row in rows}

    queries = []

    def count(conn, cursor, statement, *args):
        if "FROM equipment_docs" in statement:
            queries.append(statement)

    bind = SessionLocal.kw["bind"]
    event.listen(bind, "before_cursor_execute", count)
    try:
        docs = history(viewer.h)
    finally:
        event.remove(bind, "before_cursor_execute", count)
    assert len(queries) == 1
    assert docs[first["id"]] == [dict(source, title="Wiring [A]")]
    assert docs[second["id"]] == [source]
    assert [d["id"] for d in history(admin_h)[first["id"]]] == [did, shared]
    with SessionLocal.begin() as db:
        db.get(EquipmentDoc, did).is_active = False
    assert history(viewer.h)[first["id"]] == []


def test_feishu_plain_titles_and_question_lang(client, rollback_case, equip, replies):
    did = drawing(equip)
    with SessionLocal.begin() as db:
        user = db.scalar(select(User).where(User.username == "t1_leader1"))
        user.must_change_password = False
        user.lang = "zh"
        db.merge(AppSetting(key=feishu_chat.BINDS, value={"ou_demo": bound(user)}))
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON))
    messages, _ = replies
    text = rf"[Wiring \[A\]](#doc-{did}-12) [Manual](#doc-{did})"
    for question, lang in [("Where is the 半自磨机 drawing?", "en"), ("QF-123", "zh")]:
        messages.append({"content": text})
        assert say("ou_demo", "p2p", "text", question) == "Wiring [A] Manual"
        with SessionLocal() as db:
            row = db.scalars(select(AiQuestion).order_by(AiQuestion.id.desc())).first()
            assert row.lang == lang and row.answer == text


@pytest.mark.parametrize("question, ui, lang", [
    ("What did Petrović do this month?", "zh", "en"),  # 人名里的音标不算塞语
    ("Petrović 本月的工作", "zh", "zh"),
    ("Šta je radio Petrović ovog meseca?", "zh", "sr"),
    ("What is the OD of the shaft?", "sr", "en"),
    ("PowerFlex 755", "zh", "zh"),
    ("Čišćenje filtera", "zh", "sr"),
    ("WHERE IS THE DRAWING", "zh", "en"),
    ("Did Petrović finish his tasks?", "en", "en"),
    ("Svi otvoreni zadaci", "zh", "sr"),
    ("Kvarovi mlina ove nedelje", "zh", "sr"),
])
def test_question_lang_names_and_models(question, ui, lang):
    assert assistant.question_lang(question, ui) == lang


def test_bare_reference_keeps_single_page():
    from types import SimpleNamespace

    def ctx(*pages):
        return SimpleNamespace(db=None, sources={("doc", 4, p): {"type": "doc", "id": 4, "title": "Demo", "page": p} for p in pages})

    assert assistant._document_links(ctx(None, 12), "See doc 4, page 12.") == "See [Demo](#doc-4-12), page 12."
    assert assistant._document_links(ctx(3, 12), "See doc 4.") == "See [Demo](#doc-4)."


def test_titles_with_names_are_masked_every_round(client, leader_h, equip, monkeypatch):
    """下划线连着的姓名（虚构）：设备历史、追问带上的历史回答、翻译标题，发出去的都不能有真名。"""
    title, sent = "manual_Demo_Probni.pdf", []
    monkeypatch.setattr(outbound, "_people", lambda: (["Demo Probni"], []))
    monkeypatch.setattr(get_settings(), "deepseek_api_key", "test-key")
    did = drawing(equip)
    with SessionLocal.begin() as db:
        doc = db.get(EquipmentDoc, did)
        doc.title = doc.title_en = doc.filename = title
        doc.title_zh = doc.title_sr = None
    replies = [{"tool_calls": [{"id": "1", "type": "function", "function": {
        "name": "equipment_history", "arguments": json.dumps({"equipment": equip["code"]})}}]},
        {"content": f"See doc {did}"}, {"content": "ok"}]

    def answer(request):
        sent.append(request.content.decode())
        return httpx.Response(200, json={"choices": [{"message": replies.pop(0)}]})

    monkeypatch.setattr(translation_service, "client_factory", lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    url = "/api/assistant/ask"
    got = ok(client.post(url, headers=leader_h, json={"question": "Which manuals?", "lang": "en"}))
    assert got["answer"] == f"See [{title}](#doc-{did})"  # 用户看到的仍是原标题
    long = "x" * 1993 + " Demo Probni " + got["answer"]  # 截断处正好落在姓名里
    for text in (got["answer"], long):
        replies[:] = [{"content": "ok"}]
        ok(client.post(url, headers=leader_h, json={"question": f"And {title}?", "lang": "en", "history": [
            {"role": "user", "content": "Which manuals?"}, {"role": "assistant", "content": text}]}))
    assert len(sent) == 4 and f"#doc-{did}" in sent[1] and f"#doc-{did}" in sent[2]
    assert not [s for s in sent if "demo p" in s.lower() or "probni" in s.lower()]

    # 模型照抄带代号的完整链接时，用户看到的也是原标题
    def copy(request):
        body = request.content.decode()
        sent.append(body)
        code = re.search(r"manual_NAME_X\d+\.pdf", body)
        return httpx.Response(200, json={"choices": [{"message": {"content": f"[{code[0]}](#doc-{did})"}}]})

    monkeypatch.setattr(translation_service, "client_factory", lambda: httpx.Client(transport=httpx.MockTransport(copy)))
    assert ok(client.post(url, headers=leader_h, json={"question": title, "lang": "en"}))["answer"] == f"[{title}](#doc-{did})"

    # 翻译：发出去的没有真名，入库的译文换回原样
    def translate(request):
        body = json.loads(request.content)["messages"][-1]["content"]
        sent.append(body)
        code = re.search(r"NAME_X\d+", body)[0]
        out = {"source_lang": "en", "zh": f"手册_{code}", "sr": f"Uputstvo_{code}", "en": title}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(out)}}]})

    monkeypatch.setattr(translation_service, "client_factory", lambda: httpx.Client(transport=httpx.MockTransport(translate)))
    translation_service.translate_doc(did)
    with SessionLocal() as db:
        doc = db.get(EquipmentDoc, did)
        assert (doc.title_zh, doc.title_sr) == ("手册_Demo_Probni", "Uputstvo_Demo_Probni")
    assert not [s for s in sent if "probni" in s.lower()]
