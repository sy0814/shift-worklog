"""飞书问答：协议、绑定、权限、回传脱敏。全部虚构数据，不连飞书。"""

import json
import time

import pytest
from sqlalchemy import select

from app import assistant, feishu_chat, feishu_ws, outbound, secretbox
from app.db import SessionLocal
from app.models import AiQuestion, AppSetting, User
from app.routers import assistant as assistant_api
from tests.conftest import login
from tests.test_assistant import equip, llm  # noqa: F401  复用模拟的 AI 接口

SRC = ("cli_demo", "tenant_demo")


def say(open_id, chat, kind, text, source=SRC):
    return feishu_chat.handle(open_id, source, chat, kind, text)


ON = dict(app_id=SRC[0], enabled=True, external=True, secret_enc=secretbox.encrypt("demo-secret"))


def bound(user, approved=True):
    return dict(user_id=user.id, at=0, app_id=SRC[0], tenant=SRC[1], rid="r1", approved_by=user.id if approved else None)

# 由官方 SDK lark-oapi 1.12.0 的 pbbp2.Frame 生成
VECTOR = bytes.fromhex(
    "080710808080808020182120012a0d0a047479706512056576656e742a150a0a6d6573736167655f696412076f6d5f64656d6f2a080a0373"
    "756d1201312a080a037365711201302a0d0a0874726163655f69641201743a046a736f6e420b7b2261223a22e4b8ad227d")


def test_frame_matches_official_sdk():
    frame = feishu_ws.decode(VECTOR)
    assert (frame["SeqID"], frame["LogID"], frame["service"], frame["method"]) == (7, 1 << 40, 33, 1)
    assert frame["headers"]["message_id"] == "om_demo" and json.loads(frame["payload"]) == {"a": "中"}
    assert feishu_ws.encode(frame) == VECTOR
    back = feishu_ws.decode(feishu_ws.ack(frame))
    assert json.loads(back["payload"]) == {"code": 200} and back["headers"]["biz_rt"] == "0"
    assert feishu_ws.decode(feishu_ws.ping(33))["headers"] == {"type": "ping"}
    with pytest.raises(ValueError):
        feishu_ws.decode(VECTOR[:-3])


def test_split_messages_are_joined():
    parts = feishu_ws.Parts()
    one = dict(headers=dict(message_id="m", sum="2", seq="1"), payload=b"world")
    two = dict(headers=dict(message_id="m", sum="2", seq="0"), payload=b"hello ")
    assert parts.add(one) is None and parts.add(two) == b"hello world"


def _event(text, message_id="om_1", chat="p2p", age=0, sender="user"):
    return json.dumps(dict(header=dict(event_type="im.message.receive_v1", app_id=SRC[0], tenant_key=SRC[1]), event=dict(
        sender=dict(sender_type=sender, sender_id=dict(open_id="ou_demo")),
        message=dict(message_id=message_id, chat_type=chat, message_type="text",
                     create_time=str(int((time.time() - age) * 1000)), content=json.dumps(dict(text=text)))))).encode()


def test_inbox_ignores_repeats_old_and_bots():
    inbox = feishu_chat.Inbox()
    assert inbox.put(_event("你好"))
    assert not inbox.put(_event("你好"))
    assert not inbox.put(_event("旧的", "om_2", age=3600))
    assert not inbox.put(_event("机器人", "om_3", sender="app"))
    assert not inbox.put(b"not json")
    assert inbox.queue.qsize() == 1


@pytest.fixture
def chat(client, rollback_case, monkeypatch):
    for x in (feishu_chat.codes, feishu_chat._tries):
        x.clear()
    asked = []

    def ask(body, db, user, dept):
        asked.append((user.username, body))
        return assistant_api.AskOut(id=len(asked), answer=reply["answer"], tools=reply["tools"])

    reply = dict(answer="设备正常", tools=["monitoring_data"])
    monkeypatch.setattr(assistant_api, "ask", ask)
    return type("Chat", (), dict(asked=asked, reply=reply, admin=login(client, "admin", "admin123")))


def test_needs_binding_and_private_chat(client, chat):
    assert "绑定" in say("ou_demo", "p2p", "text", "今天有什么故障")
    assert say("ou_demo", "group", "text", "@_user_1 今天有什么故障") is None
    assert chat.asked == []


def test_bind_ask_and_unbind(client, chat):
    assert client.post("/api/assistant/feishu/code", headers=chat.admin).status_code == 409  # 没启用
    ops_view = client.get("/api/feishu/chat", headers=chat.admin)
    assert ops_view.status_code == 200 and ops_view.json()["enabled"] is False
    r = client.put("/api/feishu/chat", json=dict(app_id="cli_demo", secret="demo-secret", enabled=True, external=True),
                   headers=chat.admin)
    assert r.status_code == 200 and "demo-secret" not in r.text
    with SessionLocal() as db:
        assert "demo-secret" not in json.dumps(db.get(AppSetting, feishu_chat.KEY).value)
        assert feishu_chat.config(db) == ("cli_demo", "demo-secret")
        db.scalar(select(User).where(User.username == "admin")).must_change_password = False
        db.commit()
    code = client.post("/api/assistant/feishu/code", headers=chat.admin).json()["code"]
    assert "过期" in say("ou_demo", "p2p", "text", "绑定 ZZZZZZZZ")
    assert "批准" in say("ou_demo", "p2p", "text", f"绑定 {code.lower()}")
    assert "过期" in say("ou_other", "p2p", "text", f"绑定 {code}")  # 只能用一次
    assert client.get("/api/assistant/feishu", headers=chat.admin).json() == dict(enabled=True, bound=True, approved=False)
    assert "批准" in say("ou_demo", "p2p", "text", "球磨机怎么样") and chat.asked == []
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.username == "admin"))
    url = f"/api/feishu/chat/binds/{uid}/approve"
    assert client.post(url, json={"rid": "old"}, headers=chat.admin).status_code == 409  # 页面上看到的不是这次申请
    rid = client.get("/api/feishu/chat", headers=chat.admin).json()["binds"][0]["rid"]
    assert client.post(url, json={"rid": rid}, headers=chat.admin).status_code == 200
    # 别的应用或租户发来的不认
    assert "绑定" in say("ou_demo", "p2p", "text", "球磨机怎么样", source=("cli_demo", "other")) and chat.asked == []
    assert say("ou_demo", "p2p", "text", "球磨机怎么样") == "设备正常"
    say("ou_demo", "p2p", "text", "那半自磨呢")
    assert chat.asked[-1][0] == "admin" and chat.asked[-1][1].history == []  # 不带上文
    assert "解绑" in say("ou_demo", "p2p", "text", "解绑")
    assert "绑定" in say("ou_demo", "p2p", "text", "球磨机怎么样") and len(chat.asked) == 2


def test_wrong_codes_are_limited(client, chat):
    for _ in range(5):
        say("ou_demo", "p2p", "text", "绑定 ZZZZZZZZ")
    code = feishu_chat.new_code(1)
    assert "频繁" in say("ou_demo", "p2p", "text", f"绑定 {code}")


def test_reply_is_desensitized(client, chat):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        user.must_change_password = False
        db.merge(AppSetting(key=feishu_chat.BINDS, value={"ou_demo": bound(user)}))
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON))
        db.add(User(username="demo_zhang", full_name="张虚构", password_hash="x", role=user.role))
        db.commit()
    chat.reply["answer"] = "张虚构 在处理 DEMO-PUMP，电话 13800138000，地址 192.168.9.9"
    got = say("ou_demo", "p2p", "text", "谁在处理")
    assert "张虚构" not in got and "138001" not in got and "192.168" not in got
    assert "DEMO-PUMP" in got and "MICA" in got


def test_only_read_tools_are_offered_and_executed():
    token = assistant.ALLOWED_TOOLS.set(feishu_chat.READ_TOOLS)
    try:
        ctx = type("Ctx", (), dict(company=True, used=[]))()
        names = {x["function"]["name"] for x in assistant._specs(ctx)}
        assert names <= feishu_chat.READ_TOOLS and "search_tasks" in names
        for name in ("propose_network_changes", "search_network", "company_overview"):
            assert "not available" in assistant.run_tool(ctx, name, "{}")
        assert ctx.used == []
    finally:
        assistant.ALLOWED_TOOLS.reset(token)


def test_full_queue_is_not_acked_and_revoked_binding_gets_nothing(client, chat, monkeypatch):
    import queue
    inbox = feishu_chat.Inbox()
    for i in range(inbox.queue.maxsize):
        assert inbox.put(_event("问", f"om_{i}"))
    with pytest.raises(queue.Full):
        inbox.put(_event("问", "om_x"))
    inbox.queue.get()
    assert inbox.put(_event("问", "om_x"))  # 飞书重发时还能收
    sent = []
    monkeypatch.setattr(feishu_chat, "reply", lambda *a: sent.append(a))
    monkeypatch.setattr(feishu_chat, "handle", lambda *a: feishu_chat.Data("一段数据"))
    inbox.work(("cli_demo", "s"))
    assert sent == []  # 没绑定（或回答期间解绑了）


def test_real_ask_path_uses_the_bound_users_permissions(client, leader_h, equip, llm):  # noqa: F811
    with SessionLocal() as db:
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON))
        db.commit()
    with SessionLocal() as db:
        leader = db.scalar(select(User).where(User.username == "t1_leader1"))
        leader.must_change_password = False
        db.merge(AppSetting(key=feishu_chat.BINDS, value={"ou_lead": bound(leader)}))
        db.commit()
        uid = leader.id
    got = say("ou_lead", "p2p", "text", f"{equip['code']} 最近的故障？")
    assert got.startswith("Faults:"), got
    with SessionLocal() as db:
        row = db.scalars(select(AiQuestion).order_by(AiQuestion.id.desc())).first()
        assert row.user_id == uid and row.status == "ok"
        db.get(AppSetting, feishu_chat.BINDS).value = {}
        db.commit()


def test_external_model_needs_the_switch_and_disabled_account_gets_nothing(client, chat, monkeypatch):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        user.must_change_password = False
        db.merge(AppSetting(key=feishu_chat.BINDS, value={"ou_demo": bound(user)}))
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON | dict(external=False)))
        db.commit()
    monkeypatch.setattr(outbound, "is_local", lambda url: False)
    assert "本地模型" in say("ou_demo", "p2p", "text", "球磨机怎么样") and chat.asked == []
    with SessionLocal() as db:
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON))
        db.commit()
    answer = say("ou_demo", "p2p", "text", "球磨机怎么样")
    assert answer == "设备正常"
    with SessionLocal() as db:
        db.scalar(select(User).where(User.username == "admin")).is_active = False
        db.commit()
    assert not feishu_chat.still_allowed("ou_demo", SRC, answer)


def test_permission_is_rechecked_after_the_token(monkeypatch):
    posts = []

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kw):
            posts.append(url)
            return type("R", (), dict(status_code=200, json=lambda s: {"code": 0, "tenant_access_token": "x"}))()

    monkeypatch.setattr(feishu_chat.translation_service, "client_factory", Client)
    feishu_chat.reply(("cli_demo", "s"), "om_1", "数据", lambda: False)
    assert len(posts) == 1  # 只换了 token，正文没发
    feishu_chat.reply(("cli_demo", "s"), "om_1", "数据", lambda: True)
    assert len(posts) == 3
