"""意见反馈：提交（带截图、去重）、自己看、管理员处理和回复、翻译、权限。"""

import io
import uuid
from pathlib import Path

import pytest
from PIL import Image

from app import translation_service
from app.config import get_settings

from .test_translation import fake  # noqa: F401  假 DeepSeek


def png():
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), "red").save(buf, "PNG")
    return buf.getvalue()


def send(client, h, photos=(), **kw):
    data = {"client_id": str(uuid.uuid4()), "kind": "problem", "content": "保存按钮点了没反应", "lang": "zh",
            "page": "/tasks?status=done", "device": "phone"} | kw
    return client.post("/api/feedback", headers=h, data=data, files=[("files", (f"{i}.png", p, "image/png")) for i, p in enumerate(photos)])


def stored():
    d = Path(get_settings().upload_dir) / "feedback"
    return len(list(d.iterdir())) if d.exists() else 0


def test_submit_and_mine(client, leader_h, admin_h):
    r = send(client, leader_h, [png(), png()])
    assert r.status_code == 201, r.text
    x = r.json()
    assert x["status"] == "new" and x["page"] == "/tasks?status=done" and x["author"] and x["department_id"]
    assert len(x["photos"]) == 2 and "user_agent" not in x
    assert client.get(x["photos"][0]).headers["content-type"] == "image/jpeg"
    # 签名只对这一张有效
    other = x["photos"][1].split("?")[0] + "?" + x["photos"][0].split("?")[1]
    assert client.get(other).status_code == 404
    assert x["id"] in [i["id"] for i in client.get("/api/feedback/mine", headers=leader_h).json()]
    assert x["id"] not in [i["id"] for i in client.get("/api/feedback/mine", headers=admin_h).json()]


def test_resubmit_is_same_item(client, leader_h, admin_h):
    cid = str(uuid.uuid4())
    a = send(client, leader_h, [png()], client_id=cid)
    n = stored()
    b = send(client, leader_h, [png()], client_id=cid)
    assert a.json()["id"] == b.json()["id"] and stored() == n
    assert send(client, admin_h, client_id=cid).status_code == 409  # 别人的编号不能拿来看内容


@pytest.mark.parametrize("kw,photos,code", [
    ({"content": "   "}, [], 422), ({"kind": "x"}, [], 422), ({"page": "https://evil"}, [], 422),
    ({}, [b"not an image"], 400), ({}, [png()] * 6, 422),
])
def test_rejected(client, leader_h, kw, photos, code):
    assert send(client, leader_h, photos, **kw).status_code == code


def test_failed_submit_leaves_no_files(client, leader_h):
    n = stored()
    assert send(client, leader_h, [png(), b"broken"]).status_code == 400
    assert stored() == n


def test_only_admin_handles(client, leader_h, admin_h):
    fid = send(client, leader_h).json()["id"]
    assert client.get("/api/feedback", headers=leader_h).status_code == 403
    assert client.patch(f"/api/feedback/{fid}", headers=leader_h, json={"status": "done"}).status_code == 403
    assert client.get("/api/feedback/mine").status_code == 401
    assert client.patch("/api/feedback/999999", headers=admin_h, json={"status": "done"}).status_code == 404

    before = client.get("/api/feedback", headers=admin_h).json()
    r = client.patch(f"/api/feedback/{fid}", headers=admin_h, json={"status": "done", "reply": "已修好", "lang": "zh"})
    assert r.status_code == 200 and r.json()["handled_by"]
    after = client.get("/api/feedback?status=done", headers=admin_h).json()
    assert after["counts"]["done"] == before["counts"]["done"] + 1 == after["total"]
    assert {i["status"] for i in after["items"]} == {"done"}
    mine = next(i for i in client.get("/api/feedback/mine", headers=leader_h).json() if i["id"] == fid)
    assert mine["status"] == "done" and mine["reply"]["zh"] == "已修好"
    log = client.get(f"/api/audit?entity=feedback&entity_id={fid}", headers=admin_h).json()["items"]
    assert {i["field"] for i in log} == {None, "status", "reply"} and log[0]["label"] == "保存按钮点了没反应"


def test_translation_of_content_and_reply(client, leader_h, admin_h, fake):  # noqa: F811
    # 中文界面里写了塞语：按模型判断的语言放
    x = send(client, leader_h, content="Dugme pumpe ne radi", lang="zh").json()
    assert x["content_lang"] == "sr" and x["content"]["sr"] == "Dugme pumpe ne radi" and x["content"]["zh"].startswith("[zh]")
    url = f"/api/feedback/{x['id']}"
    r = client.patch(url, headers=admin_h, json={"reply": "下周改好"}).json()["reply"]
    assert r["zh"] == "下周改好" and r["sr"].startswith("[sr]")
    # 只改状态、回复没动（哪怕看到的是译文）：不重新翻译
    n = len(fake.calls)
    same = client.patch(url, headers=admin_h, json={"status": "doing", "reply": r["sr"], "lang": "sr"}).json()
    assert same["reply"] == r and same["status"] == "doing" and len(fake.calls) == n
    # 改了回复：旧译文不留
    assert client.patch(url, headers=admin_h, json={"reply": "已经改好"}).json()["reply"]["en"] == "[en]已经改好"
    gone = client.patch(url, headers=admin_h, json={"reply": ""}).json()
    assert gone["reply"] == {"zh": None, "sr": None, "en": None} and gone["reply_lang"] is None


def test_failed_translation_is_retried(client, leader_h, fake):  # noqa: F811
    fake.mode = "400"
    x = send(client, leader_h, content="列表太慢").json()
    assert x["content"] == {"zh": "列表太慢", "sr": None, "en": None}
    fake.mode = "ok"
    translation_service.retry_pending()
    mine = next(i for i in client.get("/api/feedback/mine", headers=leader_h).json() if i["id"] == x["id"])
    assert mine["content"]["en"] == "[en]列表太慢"


def test_cyrillic_to_latin(client, leader_h):
    assert send(client, leader_h, content="Дугме не ради", lang="sr").json()["content"]["sr"] == "Dugme ne radi"
