"""图纸翻译：查重（中英分开的图纸不重复翻译）、核对编号、PDF 原位换字、CAD 文字接口。"""
import json
import re
import uuid

import httpx
import pymupdf
import pytest

from app import drawing_pdf, drawing_translate as dt, knowledge, translation_service, translator
from app.db import SessionLocal
from app.models import DrawingText, DrawingTranslation, EquipmentDoc, utcnow

TAGS = ["QF1", "KM1", "FR1", "M1", "X1:3", "KVV-2", "101", "103", "DQ-03"]
ZH = ["主断路器", "主接触器", "热继电器", "主电机 200kW"]
EN = ["Main breaker", "Main contactor", "Thermal relay", "Main motor 200kW", "Terminal wiring table"]


def make_pdf(*pages, rotate=0):
    doc = pymupdf.open()
    for texts in pages:
        page = doc.new_page(width=600, height=400)
        for n, text in enumerate(texts):
            page.insert_text((40 + n % 3 * 180, 40 + n // 3 * 50), text, fontname="china-s", fontsize=11)
        page.draw_line((20, 390), (580, 390))
        page.set_rotation(rotate)
    doc.set_metadata({"title": uuid.uuid4().hex})
    return doc.tobytes()


@pytest.fixture
def equip(client, admin_h):
    return client.post("/api/equipment", headers=admin_h, json={
        "code": "DT-" + uuid.uuid4().hex[:8], "name": {"en": "Mill"}, "lang": "en"}).json()


@pytest.fixture
def model(monkeypatch):
    """假的 DeepSeek：译文 = 固定前缀 + 原文里的编号。"""
    calls = []
    state = {"mode": "ok"}

    def answer(request):
        body = json.loads(request.content)
        items = json.loads(body["messages"][-1]["content"]).get("items")
        calls.append(items)
        if state["mode"] == "down":
            return httpx.Response(402, text="no credit")
        rows = []
        for it in items:
            tags = " ".join(re.findall(r"[A-Za-z0-9.:-]*\d[\w.:-]*", it["text"]))
            text = f"Word{uuid.uuid4().hex[:4].translate(str.maketrans('0123456789', 'ghijklmnop'))} {tags}".strip()
            if state["mode"] == "wrong":
                text += " 999"
            rows.append({"id": it["id"], "skip": bool(it.get("near")), "full": text, "short": text})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"items": rows})}}]})

    monkeypatch.setattr(translator, "is_configured", lambda: True)
    monkeypatch.setattr(translator.llm_config, "current", lambda: translator.llm_config.LLMConfig(
        provider="deepseek", base_url="https://api.deepseek.com", api_key="t", translate_model="m", analysis_model="m"))
    monkeypatch.setattr(translation_service, "client_factory", lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(translation_service, "enqueue_doc", lambda *_: None)
    with SessionLocal() as db:
        db.query(DrawingText).delete()
        db.commit()
    state["calls"] = calls
    return state


def upload(client, h, equip, name, content, kind="manual"):
    r = client.post(f"/api/equipment/{equip['id']}/docs", headers=h, files={"file": (name, content)}, data={"kind": kind})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def ask(client, h, doc, lang="en", **more):
    path = f"/api/equipment/docs/{doc}/translation"
    assert client.post(path, headers=h, json={"lang": lang, **more}).status_code == 200
    return client.get(path, headers=h, params={"lang": lang}).json()


def text_of(content):
    with pymupdf.open(stream=content) as doc:
        return "\n".join(p.get_text() for p in doc)


@pytest.mark.parametrize("rotate", [0, 90])
def test_pdf_replaced_in_place(client, admin_h, equip, model, rotate):
    content = make_pdf(ZH + TAGS, rotate=rotate)
    doc = upload(client, admin_h, equip, "a.pdf", content)
    state = ask(client, admin_h, doc)
    assert (state["status"], state["info"]["replaced"], state["info"]["kept"]) == ("done", 4, 0)
    path = f"/api/equipment/docs/{doc}"
    new = text_of(client.get(path + "/file?lang=en", headers=admin_h).content).replace("\xa0", " ")
    assert not drawing_pdf.CJK.search(new) and "Machine translation" in new and "200kW" in new
    assert all(t in new for t in TAGS)
    assert client.get(path + "/file", headers=admin_h).content == content  # 原文件不动
    assert client.post(path + "/preview?lang=sr", headers=admin_h).status_code == 404  # 塞语还没做
    url = client.post(path + "/preview?lang=en", headers=admin_h).json()["url"]
    assert text_of(client.get(url).content).replace("\xa0", " ") == new
    asked = len(model["calls"])  # 另一份图上同样的字不再问模型
    other = upload(client, admin_h, equip, "b.pdf", make_pdf(ZH))
    assert ask(client, admin_h, other)["status"] == "done" and len(model["calls"]) == asked


def test_twins_are_not_translated_again(client, admin_h, equip, model):
    # 一个 PDF 里一页中文、一页英文
    doc = upload(client, admin_h, equip, "both.pdf", make_pdf(ZH + TAGS, EN + TAGS))
    state = ask(client, admin_h, doc)
    assert state["status"] == "skipped" and (state["twin"]["id"], state["twin"]["page"]) == (doc, 2)
    assert not model["calls"]
    assert ask(client, admin_h, doc, lang="sr")["status"] == "done"  # 英文版不算塞语版
    assert ask(client, admin_h, doc, anyway=True)["status"] == "done"


def test_twin_in_another_file(client, admin_h, equip, model):
    zh = upload(client, admin_h, equip, "主回路.pdf", make_pdf(ZH + TAGS))
    en = upload(client, admin_h, equip, "circuit.pdf", make_pdf(["Notes page"], EN + TAGS))
    state = ask(client, admin_h, zh)
    assert (state["status"], state["twin"]["id"], state["twin"]["page"]) == ("skipped", en, 2)
    assert client.delete(f"/api/equipment/docs/{en}", headers=admin_h).status_code == 204
    assert ask(client, admin_h, zh)["status"] == "done"  # 外文版删了：重新翻译


def test_text_with_translation_beside(client, admin_h, equip, model):
    doc = pymupdf.open()
    page = doc.new_page()
    for y, t in ((50, "启动按钮"), (64, "Start button"), (200, "停止按钮")):
        page.insert_text((50, y), t, fontname="china-s", fontsize=11)
    state = ask(client, admin_h, upload(client, admin_h, equip, "c.pdf", doc.tobytes()))
    assert (state["info"]["already"], state["info"]["replaced"]) == (1, 1)
    assert [i.get("near") for i in model["calls"][0]] == ["Start button", None]


def test_wrong_numbers_kept_and_ai_down(client, admin_h, equip, model):
    model["mode"] = "wrong"
    doc = upload(client, admin_h, equip, "d.pdf", make_pdf(ZH))
    assert ask(client, admin_h, doc)["status"] == "failed"  # 每条的编号都对不上：一条都不用
    model["mode"] = "down"
    state = ask(client, admin_h, doc)
    assert (state["status"], state["reason"]) == ("failed", "ai")
    model["mode"] = "ok"
    assert ask(client, admin_h, doc)["status"] == "done"


def test_not_translatable(client, admin_h, equip, model):
    assert ask(client, admin_h, upload(client, admin_h, equip, "e.pdf", make_pdf(EN)))["status"] == "none"
    many = upload(client, admin_h, equip, "f.pdf", make_pdf(*[ZH] * (dt.MAX_PAGES + 1)))
    assert ask(client, admin_h, many)["reason"] == "tooManyPages"
    word = upload(client, admin_h, equip, "g.txt", b"abc")
    assert client.post(f"/api/equipment/docs/{word}/translation", headers=admin_h, json={"lang": "en"}).status_code == 404


def test_drawings_translated_after_upload(client, admin_h, leader_h, equip, model):
    doc = upload(client, admin_h, equip, "h.pdf", make_pdf(ZH), kind="drawing")
    path = f"/api/equipment/docs/{doc}/translation"
    dt.kick()
    assert client.get(path, headers=admin_h, params={"lang": "en"}).json()["status"] == "pending"  # 先等同一批的外文版
    with SessionLocal() as db:
        db.query(DrawingTranslation).filter_by(doc_id=doc).update({"not_before": utcnow()})
        db.commit()
    dt.kick()
    assert client.get(path, headers=admin_h, params={"lang": "en"}).json()["status"] == "done"
    with SessionLocal() as db:
        folder = knowledge.file_path(db.get(EquipmentDoc, doc)).parent
    ask(client, admin_h, doc, redo=True)
    assert len(list(folder.glob("tr-*.pdf"))) == 1  # 重新翻译后旧的译文文件删掉
    manual = upload(client, admin_h, equip, "i.pdf", make_pdf(ZH))
    assert client.get(path.replace(str(doc), str(manual)), headers=admin_h, params={"lang": "en"}).json()["status"] == "new"


def test_redo_needs_upload_permission(client, admin_h, leader_h, equip, model):
    from .test_assistant import _set_perm

    doc = upload(client, admin_h, equip, "j.pdf", make_pdf(ZH))
    _set_perm(client, admin_h, "leader", "equipment.docs_upload", "none")
    try:
        assert ask(client, leader_h, doc)["status"] == "done"  # 能看的人都能要译文
        path = f"/api/equipment/docs/{doc}/translation"
        assert client.post(path, headers=leader_h, json={"lang": "en", "redo": True}).status_code == 403
    finally:
        _set_perm(client, admin_h, "leader", "equipment.docs_upload", "dept")


def test_cad_texts(client, admin_h, equip, model):
    doc = upload(client, admin_h, equip, "泵房配电 CN.dwg", uuid.uuid4().hex.encode())
    path = f"/api/equipment/docs/{doc}/texts"
    items = [["急停按钮 SB0", ""], ["启动", "Start"]]
    first = client.post(path, headers=admin_h, json={"lang": "en", "first": True, "items": items}).json()
    assert first["error"] is None and first["twin"] is None
    got = client.post(path, headers=admin_h, json={"lang": "en", "items": items}).json()["results"]
    assert got[0][0] == "ok" and "SB0" in got[0][1] and got[1][0] == "skip"
    twin = upload(client, admin_h, equip, "泵房配电_EN.dwg", uuid.uuid4().hex.encode())
    again = client.post(path, headers=admin_h, json={"lang": "en", "first": True, "items": items}).json()
    assert again["twin"]["id"] == twin
    model["mode"] = "down"
    down = [["新的文字", ""]]
    client.post(path, headers=admin_h, json={"lang": "sr", "first": True, "items": down})
    assert client.post(path, headers=admin_h, json={"lang": "sr", "items": down}).json()["error"] == "ai"
    big = [["字", ""]] * (dt.MAX_CAD_TEXTS + 1)
    assert client.post(path, headers=admin_h, json={"lang": "en", "items": big}).status_code == 400


def test_small_rules():
    assert dt._name("泵房配电图-中文版.dwg") == dt._name("泵房配电图 zh.dwg") == ("泵房配电图", "zh")
    assert dt._name("Screen 12.dwg") == ("screen12", None)
    assert dt.same_codes("断开 QF1，8s", "Open QF1, 8s") and not dt.same_codes("断开 QF1", "Open QF2")
    assert dt._points("不低于 0.15MPa", "ne ispod 0,15MPa") == "ne ispod 0.15MPa"
    assert dt.language(["Glavni prekidač", "Termički relej", "Nulti provodnik"]) == "sr"
    assert dt.language(EN) == "en" and dt.language(TAGS) is None and dt.language(ZH + EN) is None
    assert drawing_pdf.has_words("Start") and not drawing_pdf.has_words("QF1 KVV-2 ABB")


def test_failed_redo_keeps_old_translation(client, admin_h, equip, model):
    doc = upload(client, admin_h, equip, "k.pdf", make_pdf(ZH))
    path = f"/api/equipment/docs/{doc}/file?lang=en"
    assert ask(client, admin_h, doc)["status"] == "done"
    old = client.get(path, headers=admin_h).content
    model["mode"] = "down"  # AI 接口不通
    state = ask(client, admin_h, doc, redo=True)
    assert (state["status"], state["info"]["redo_failed"], state["info"]["replaced"]) == ("done", "ai", 4)
    assert client.get(path, headers=admin_h).content == old
    model["mode"] = "wrong"  # 新译文编号不对：用以前的
    state = ask(client, admin_h, doc, redo=True)
    assert (state["status"], state["info"]["replaced"], state["info"]["kept"]) == ("done", 4, 0)
    model["mode"] = "ok"
    state = ask(client, admin_h, doc, redo=True)
    assert state["status"] == "done" and "redo_failed" not in state["info"]


def test_damaged_pdf(tmp_path):
    """MuPDF 修复损坏的 PDF 时会输出提示，不能混进子进程的结果。"""
    f = tmp_path / "damaged.pdf"
    f.write_bytes(make_pdf(ZH)[:-400] + b"garbage")
    assert "主断路器" in [t for t, _ in dt._pdf(do="extract", path=str(f), max_pages=60)["pages"][0]]


def test_subprocess_gets_search_path(monkeypatch):
    """Windows 服务用基础 Python 启动，.venv 是 run_server.py 加进 sys.path 的：子进程也要拿到。"""
    monkeypatch.setattr(dt.sys, "path", [*dt.sys.path, "only-in-this-process"])
    seen = {}
    real = dt.subprocess.run
    monkeypatch.setattr(dt.subprocess, "run", lambda *a, **k: seen.update(k["env"]) or real([dt.sys.executable, "-c", "print('{}')"], capture_output=True))
    dt._pdf(do="extract")
    assert "only-in-this-process" in seen["PYTHONPATH"].split(dt.os.pathsep)
