"""实时运行状态和群里 @ 机器人。虚构的四台放矿机：1、2 号运行，3 号停机，4 号通讯中断。"""

import json

import pytest
from sqlalchemy import delete, select

from app import feishu_chat, feishu_status, outbound
from app.db import SessionLocal
from app.models import (AppSetting, Equipment, EquipmentPoint, HealthCase, HealthSetup, Plant, User, WinccPoint,
                        WinccSource)
from app.wincc import live_status, store
from app.wincc.receiver import millis, source_version
from tests.conftest import login
from tests.test_assistant import equip, llm  # noqa: F401
from tests.test_feishu_chat import ON, SRC, _event, bound, chat, say  # noqa: F401

CASE = dict(rule="bearing_temp", grp="", level=1, score=1.2, start=1, end=2, last_seen=3, evidence={}, rule_version=1)


@pytest.fixture
def feeders(client, rollback_case, monkeypatch):
    for x in (feishu_chat._group_asks,):
        x.clear()
    now = millis()
    live = {}
    with SessionLocal() as db:
        plant = db.scalar(select(Plant.id).where(Plant.code == "concentrator"))
        ids = []
        for code in ("Q", "R"):
            source = db.get(WinccSource, code) or WinccSource(code=code, name=f"演示{code}", plant_id=plant)
            source.enabled, source.key_enc, source.plant_id, source.allowed_ip = True, "demo", plant, ""
            db.add(source)
            db.flush()
            live[code] = dict(version=source_version(source), opc="ok", values={}, last_at=now, beat_at=now,
                              sample_at=now, period_ms=1000)
        for n, (source, value) in enumerate((("Q", 1), ("Q", 1), ("Q", 0), ("R", 1)), 1):
            device = Equipment(code=f"DEMO-F{n}", name_zh=f"{n}号放矿机", plant_id=plant, source_lang="zh", created_by=1, updated_by=1)
            point = WinccPoint(source=source, item_id=f"demo/feeder{n}", name_zh="运行", kind="bool")
            db.add_all([device, point])
            db.flush()
            db.add(EquipmentPoint(equipment_id=device.id, point_id=point.id, role="run"))
            live[source]["values"][str(point.id)] = [value, 192, now]
            ids.append(device.id)
        db.commit()
    live["R"]["last_at"] = now - 3_600_000  # 4 号的采集断了
    monkeypatch.setattr(store, "history", lambda: type("H", (), dict(live=lambda self: live))())
    return type("F", (), dict(plant=plant, ids=ids, live=live, now=now, admin=login(client, "admin", "admin123")))


def states(f):
    with SessionLocal() as db:
        got = live_status.status(db, f.plant, f.ids, f.now)
    return [(got[i]["state"], got[i]["reason"]) for i in f.ids]


def test_four_feeders_and_no_guessing(feeders):
    assert states(feeders) == [("running", None), ("running", None), ("stopped", None), ("unknown", "comm")]
    values = feeders.live["Q"]["values"]
    first = next(iter(values))
    values[first] = [1, 0, feeders.now]  # 质量坏：不当运行
    assert states(feeders)[0] == ("unknown", "bad")
    values[first] = [1, 192, feeders.now - 60_000]  # 来源在线、这个点不更新了
    assert states(feeders)[0] == ("unknown", "stale")
    feeders.live["Q"]["sample_at"] = feeders.now - 60_000  # 采集端在线、没有新采样：不是通讯中断
    assert states(feeders)[2] == ("unknown", "stale")


def test_point_type_must_fit_the_link(feeders):
    with SessionLocal() as db:
        point = db.scalar(select(WinccPoint).where(WinccPoint.item_id == "demo/feeder1"))
        link = db.scalar(select(EquipmentPoint).where(EquipmentPoint.point_id == point.id))
        link.role, link.run_bit = "other", 3  # 原来是状态字，现在点表里是开关量
        db.commit()
        assert states(feeders)[0] == ("unknown", "bad")
        point.kind = "int"
        db.commit()
        feeders.live["Q"]["values"][str(point.id)] = [8, 192, feeders.now]
        assert states(feeders)[0] == ("running", None)
        link.role, link.run_bit = "run", None
        db.commit()
        assert states(feeders)[0] == ("unknown", "bad")


def test_group_counts_leave_out_generic_templates(feeders):
    with SessionLocal() as db:
        for eid, template in ((feeders.ids[0], ""), (feeders.ids[1], "builtin:pump")):
            config = {"template": {"ref": template, "data": {}}} if template else {}
            db.add(HealthSetup(equipment_id=eid, plant_id=feeders.plant, enabled=True, paused=False, config=config, rev=1))
            db.flush()
            # 两天前的没复核也要算
            db.add(HealthCase(**CASE, equipment_id=eid, plant_id=feeders.plant, template=template))
        db.commit()
        assert feishu_status.plant_counts(db, feeders.plant, "zh")[0] == "待复核的设备健康异常卡：1"


def test_external_keeps_what_was_saved(client, rollback_case):
    with SessionLocal() as db:
        assert feishu_chat.settings(db)["external"] is True  # 全新配置
        db.merge(AppSetting(key=feishu_chat.KEY, value=dict(app_id="cli_demo")))  # 以前存的，没有这一项
        db.commit()
        assert feishu_chat.settings(db)["external"] is False
        feishu_chat.save(db, app_id="cli_demo", secret=None, enabled=False, user_id=1)
        db.commit()
        assert feishu_chat.settings(db)["external"] is False


def test_dotted_mac_is_masked():
    text, changed = outbound.scrub("交换机 0011.22aa.4455 离线，流量 1234.5678")
    assert changed and "0011" not in text and "1234.5678" in text
    for mac in ("AA:BB:CC:DD:EE:FF", "aa-bb-cc-dd-ee-ff", "aabb.ccdd.eeff"):
        for form in ("1.{}", "MAC {}.", "在{}上"):
            assert mac not in outbound.scrub(form.format(mac))[0]


def test_code_must_match_whole():
    items = [Equipment(code="P-1", name_zh="一号泵"), Equipment(code="P-2", name_zh="二号泵")]
    found = lambda text: [e.code for e in feishu_status.match(items, text) or []]
    assert found("P-1 运行吗") == found("现在P-1运行吗？") == ["P-1"]
    assert found("P-1-1 运行吗") == found("X-P-1 运行吗") == found("P-11 运行吗") == []


def test_which_are_running_lists_them(feeders, monkeypatch):
    with SessionLocal() as db:
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON))
        db.merge(AppSetting(key=feishu_chat.GROUPS, value={"oc_demo": dict(
            app_id=SRC[0], tenant=SRC[1], at=1, rid="r", approved_by=1, plant_id=feeders.plant)}))
        db.commit()
    seen = []
    monkeypatch.setattr(feishu_status, "report", lambda *a, brief=False: seen.append(brief) or ["x"])
    for text in ("现在有哪些设备在运行", "哪些设备停了吗", "概况"):
        feishu_chat.handle_group("oc_demo", SRC, "text", text)
    assert seen == [False, True, True]


def test_private_status_checks_the_plant_like_ask(client, chat, feeders, monkeypatch):  # noqa: F811
    from app import departments

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        ask = "四台放矿机现在运行吗"
        assert feishu_chat._live(db, user, None, ask, "zh")
        other = Plant(code="demo_b", name_zh="示范乙厂", name_sr="B", name_en="B", enabled=True)
        db.add(other)
        db.flush()
        monkeypatch.setattr(departments, "page_plant", lambda *a, **k: other.id)
        assert feishu_chat._live(db, user, None, ask, "zh") is None  # 乙厂的人看不到甲厂的状态
        other.enabled = False
        db.flush()
        assert feishu_chat._live(db, user, None, ask, "zh") is None


def test_question_wording():
    assert len(feishu_status.match([Equipment(code="DEMO-F1", name_zh="1号放矿机")], "现在有哪些设备在运行")) == 1  # 没点名 = 全部
    assert feishu_status.asks("四台放矿机现在运行吗") and feishu_status.asks("DEMO-F1 停机了吗")
    assert feishu_status.asks("Da li dodavač radi?") and feishu_status.asks("Is DEMO-F1 running?")
    assert not feishu_status.asks("放矿机最近的故障状态") and not feishu_status.asks("球磨机怎么修")


def test_private_status_is_answered_without_ai(client, chat, feeders):  # noqa: F811
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        user.must_change_password = False
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON | dict(external=False)))
        db.merge(AppSetting(key=feishu_chat.BINDS, value={"ou_demo": bound(user)}))
        db.commit()
    got = say("ou_demo", "p2p", "text", "四台放矿机现在运行吗")
    assert chat.asked == []
    assert "DEMO-F3 3号放矿机：停机" in got and "通讯中断" in got and "运行 2，停机 1，未知 1" in got
    one = say("ou_demo", "p2p", "text", "DEMO-F3 停机了吗")
    assert "DEMO-F3" in one and "DEMO-F1" not in one


def test_group_needs_approval_and_only_sends_program_text(client, chat, feeders):  # noqa: F811
    with SessionLocal() as db:
        db.merge(AppSetting(key=feishu_chat.KEY, value=ON))
        db.commit()
    ask = lambda text, source=SRC: feishu_chat.handle_group("oc_demo", source, "text", text)
    assert "批准" in ask("@_user_1 现在哪些设备停了")
    view = client.get("/api/feishu/chat", headers=feeders.admin).json()
    rid = view["groups"][0]["rid"]
    assert view["groups"][0]["approved"] is False
    url = f"/api/feishu/chat/groups/{rid}/approve"
    assert client.post(url, json={"plant_id": 99999}, headers=feeders.admin).status_code == 404
    assert client.post(url, json={"plant_id": feeders.plant}, headers=feeders.admin).status_code == 200
    assert client.post(url, json={"plant_id": feeders.plant}, headers=feeders.admin).status_code == 409  # 不能重复批准
    got = ask("@_user_1 现在哪些设备停了")
    assert "DEMO-F3" in got and "待复核" in got and chat.asked == [] and got.fresh()
    assert "批准" in ask("现在运行吗", source=(SRC[0], "other"))  # 别的租户不认
    assert "私聊" in ask("@_user_1 帮我写个检修方案") and chat.asked == []
    assert client.delete(f"/api/feishu/chat/groups/{rid}", headers=feeders.admin).status_code == 200
    assert not got.fresh()


def test_group_message_must_mention_this_bot(client, chat, feeders, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(feishu_chat, "reply", lambda *a: sent.append(a))
    monkeypatch.setattr(feishu_chat, "bot_open_id", lambda creds: "ou_bot")
    inbox = feishu_chat.Inbox()
    assert not inbox.put(_event("随便聊", "om_a", chat="group"))
    assert inbox.put(_event("@_user_1 在吗", "om_b", chat="group", mentions=["ou_someone"]))
    assert inbox.put(_event("@_user_1 现在运行吗", "om_c", chat="group", mentions=["ou_bot"]))
    inbox.work(("cli_demo", "s"))
    assert sent == []  # @ 的是别人
    inbox.work(("cli_demo", "s"))
    assert len(sent) == 1


def test_official_sdk_delivers_events_to_the_inbox():
    inbox = feishu_chat.Inbox()
    feishu_chat.handler(inbox)._do_without_validation(_event("@_user_1 你好", "om_sdk", chat="group",
                                                             mentions=["ou_bot"]))
    item = inbox.queue.get_nowait()
    assert item[:2] == ("ou_demo", "group") and item[4] == "om_sdk" and item[5] == SRC
    assert item[6:] == ("oc_demo", ("ou_bot",))
