"""对外发送前的脱敏，和 AI 问答默认不对外。数据都是虚构的。"""
import json

import httpx
import pytest

from app import assistant, llm_config, outbound, translation_service


def _red():
    return outbound.Redactor(["王测试", "Petar Testic"], ["EMP-7788"])


def test_mask_and_restore():
    r = _red()
    text = "王测试 (Wang Ceshi) 和 Petar Testic, EMP-7788, a@b.example, 10.20.30.40, 192.168.7, AA:BB:CC:DD:EE:FF, +381 64 123 4567"
    hidden = r.mask(text)
    for secret in ("王测试", "Wang Ceshi", "Petar", "7788", "a@b", "10.20", "192.168", "AA:BB", "381"):
        assert secret not in hidden
    assert r.restore("NAME_X01 / IP_X01") == "王测试 / 10.20.30.40"
    assert json.loads(r.restore('{"zh":"NAME_X01","sr":"NAME_X01"}')) == {"zh": "王测试", "sr": "Wang Ceshi"}
    assert r.mask("球磨机 3# 轴承 75℃，功率 1.5 kW") == "球磨机 3# 轴承 75℃，功率 1.5 kW"


def test_hard_cases():
    r = outbound.Redactor(["Petar Testic", "tuser_one", "李测"], ["EMP-7788", "12"])
    hidden = r.mask("PETAR TESTIC在修, petar testic; tuser_one; 电话13812345678; MAC:AA:BB:CC:DD:EE:FF; 工号12; 工号EMP-7788。 "
                    "addr:fe80::1 2001:db8:0:0:0:0:2:1 ::ffff:10.1.2.3")
    for secret in ("PETAR", "petar", "tuser_one", "138123", "AA:BB", "工号12", "7788", "fe80", "2001:db8", "10.1.2.3"):
        assert secret not in hidden
    for text in ('employee_no: 12', '{"employee_no": "12"}', '{"employee_no": 12}', "radni broj 12"):
        assert "12" not in r.mask(text)
    assert r.mask("10:30:00 开机, 12 台泵, std::foo") == "10:30:00 开机, 12 台泵, std::foo"


def test_names_from_database_include_accounts(client, admin_h):
    names, _ = outbound._people()
    assert "t3_leader1" in names and "admin" not in names


@pytest.mark.parametrize("url,local", [
    ("https://api.deepseek.com/v1", False), ("http://192.168.1.9:11434/v1", True), ("http://localhost:8000", True),
    ("http://[::1]:8000/v1", True), ("http://llm-server/v1", False), ("http://ai.local/v1", False), ("https://8.8.8.8/v1", False),
])
def test_local_addresses(url, local):
    assert outbound.is_local(url) is local


def test_every_round_is_masked(monkeypatch):
    """第二轮带着查询结果和上一轮的调用参数，也不能有真值；回来的参数换回原文。"""
    monkeypatch.setattr(outbound, "redactor", lambda url: _red())
    sent = []

    def handler(request):
        sent.append(request.content.decode())
        call = {"id": "c1", "function": {"name": "worker_work", "arguments": '{"worker":"NAME_X01"}'}}
        return httpx.Response(200, json={"choices": [{"message": {"content": "", "tool_calls": [call]}}]})

    cfg = llm_config.env_default()
    body = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "王测试在干什么"}]}
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        reply = assistant._post(client, cfg, body)
        msg = reply["choices"][0]["message"]
        assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {"worker": "王测试"}
        body["messages"] += [{"role": "assistant", "content": "", "tool_calls": msg["tool_calls"]},
                             {"role": "tool", "tool_call_id": "c1", "content": '{"worker":"王测试","ip":"10.1.2.3"}'}]
        assistant._post(client, cfg, body)
    assert len(sent) == 2 and not any(s in one for one in sent for s in ("王测试", "10.1.2.3"))
    assert body["messages"][-1]["content"].endswith('"10.1.2.3"}')  # 原来的对话不改


def test_equipment_and_network_names():
    r = outbound.Redactor([], [], ["PU-101", "核心交换机1#"])
    hidden = r.mask("PU-101 漏油，核心交换机1#掉线；PU-1012 正常")
    assert hidden == "TAG_X01 漏油，TAG_X02掉线；PU-1012 正常"
    assert r.restore(hidden) == "PU-101 漏油，核心交换机1#掉线；PU-1012 正常"
    lower = r.mask("pu-101 又漏了")
    assert "pu-101" not in lower and r.restore(lower) == "pu-101 又漏了"


def test_one_letter_and_two_digit_tags():
    r = outbound.Redactor([], [], ["12", "A"])
    text = '{"equipment": "12 球磨机", "device": "A"} 位号12，设备名：A'
    hidden = r.mask(text)
    assert "12" not in hidden and '"A"' not in hidden and "：A" not in hidden
    assert r.restore(hidden.split("} ")[1]) == "位号12，设备名：A"
    assert r.mask("12 台泵，A 班") == "12 台泵，A 班"


def test_several_devices_in_one_line():
    r = outbound.Redactor([], [], ["12", "A"])
    joined = json.dumps({"equipment": "; ".join(f"{outbound.tag(c)} 泵" for c in ("12", "A", "PU-101"))}, ensure_ascii=False)
    hidden = r.mask(joined)
    assert "12" not in hidden and "A 泵" not in hidden and r.restore(hidden) == joined
    assert outbound.tag("PU-101") == "PU-101"


def test_short_tags_and_plain_device_names(client):
    from app.db import SessionLocal
    from app.models import TopologyLedger

    with SessionLocal() as db:
        assert db.get(TopologyLedger, 1) is None
        db.add(TopologyLedger(id=1, version=1, data={"devices": [{"设备名": "测试核心交换机"}, {"设备名": "Q7"}, {"设备名": "12"}]}))
        db.commit()
    try:
        asking, translating = outbound._things(False), outbound._things(True)
        assert {"测试核心交换机", "Q7", "12"} <= set(asking)
        assert "Q7" in translating and "测试核心交换机" not in translating
    finally:
        with SessionLocal() as db:
            db.delete(db.get(TopologyLedger, 1))
            db.commit()


def test_external_qa_is_open_by_default_and_can_be_closed(client, admin_h, monkeypatch):
    calls = []
    monkeypatch.setattr(translation_service, "client_factory",
                        lambda: httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(500))))
    url = "/api/settings/llm/external-qa"
    assert client.get("/api/settings/llm", headers=admin_h).json()["external_qa"] is True
    out = client.put(url, headers=admin_h, json={"allowed": False}).json()
    assert out["external_qa"] is False and out["local"] is False
    r = client.post("/api/assistant/ask", headers=admin_h, json={"question": "x", "company": True})
    assert r.status_code == 403 and not calls
    client.put(url, headers=admin_h, json={"allowed": True})


def test_multimodal_text_is_masked_without_touching_images():
    image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,EMP-7788"}}
    body = {"messages": [
        {"role": "system", "content": [{"type": "text", "text": "Petar Testic"}]},
        {"role": "user", "content": [image, {"type": "text", "text": "王测试 / 10.20.30.40"}]},
    ]}
    masked = _red().body(body)["messages"]
    assert "NAME_X" in masked[0]["content"][0]["text"]
    assert "IP_X" in masked[1]["content"][1]["text"]
    assert "王测试" not in str(masked) and masked[1]["content"][0] == image
    assert len(body["messages"][0]["content"]) == 1
    assert body["messages"][1]["content"][1]["text"].startswith("王测试")


def test_joined_names():
    """文件名里用下划线连着的姓名、工号、编号也要脱敏，换回来一字不差（虚构数据）。"""
    people = ["Demo Probni", "Dupli  Razmak", "pump", "王测试", "tuser_one"], ["1234", "A321", "A_321"]
    things = ["BM-901", "PUMP_01", "BM 77", "BM__902"]
    for name, hidden in {"manual_Demo Probni.pdf": "probni", "manual_demo_probni_v2.pdf": "probni", "Wang_Ceshi_1.pdf": "ceshi",
                         "x_Dupli_Razmak_y.pdf": "razmak", "cert_1234.pdf": "1234", "tuser_one.pdf": "tuser", "x_TUSER_one_y.pdf": "tuser", "no_A_321_b.pdf": "321",
                         "Demo__Probni.pdf": "probni", "BM__902___Demo__Probni.pdf": "probni", "x_BM__902.pdf": "902", "cert_A321_b.pdf": "a321",
                         "BM-901_wiring.dwg": "bm-901", "plan_PUMP_01_a.pdf": "pump", "plan_BM_77.pdf": "77", "图_王测试_1.pdf": "王测试",
                         "tel_13800000000.txt": "1380", "sw_aabb.ccdd.eeff.pdf": "aabb", "log_fe80::1.txt": "fe80"}.items():
        r = outbound.Redactor(*people, things)
        masked = r.mask(f"看 {name}，谢谢")
        assert hidden not in masked.lower(), (name, masked)
        assert r.restore(masked).casefold() == f"看 {name}，谢谢".casefold()
        assert outbound.Redactor(*people, things).mask(masked) == masked  # 代号本身不会再被拆
    r = outbound.Redactor(*people, things)
    for same in ("hydraulic_plan_v2.pdf", "BM-9010_a.pdf", "plain.pdf", '{"pump_id": 3, "shift_date": "2027-01-02"}', "NAME_X01 PERSON_01"):
        assert r.mask(same) == same
    body = r.body({"messages": [{"role": "system", "content": "call pump_status"}, {"role": "user", "content": "pump_a.pdf"}]})
    assert body["messages"][0]["content"].startswith("call pump_status") and "pump" not in body["messages"][1]["content"]


def test_window_keeps_names_whole():
    r = outbound.Redactor(["Demo Probni"], [], ["BM-901"])
    for text in ("aaa Demo Probni bbb", "aaa_Demo_Probni_bbb"):
        for end in range(5, 15):
            assert "D" not in r.window(text, 0, end), (text, end)
        assert r.window(text, 0, 15) == text[:15] and r.window(text, 8, 19) == text[15:]
        assert r.window(text, 6, 9) == "" and r.window(text, 0, 99) == text


def test_longest_name_wins_and_json_line_breaks():
    r = outbound.Redactor(["Demo Probni", "demo", "pump"], [], ["PUMP_01"])
    for text in ("Demo Probni_v2.pdf", "a_Demo_Probni", "PUMP_01 / pump_a", "Demo Probni"):
        masked = r.mask(text)
        assert "robni" not in masked and "ump" not in masked.lower(), masked
        assert r.restore(masked) == text
    assert "TAG_X" in r.mask("PUMP_01")
    # 工具结果是 JSON，任务内容里的换行写成 \\n，行首的姓名也要认出来
    content = {"content": "first\nDemo Probni fixed\n\tDemo_Probni.pdf\u0001Demo Probni"}
    text = json.dumps(content, ensure_ascii=False)
    masked = r.mask(text)
    assert "robni" not in masked and json.loads(r.restore(masked)) == content


def test_overlaps_escapes_and_keys():
    r = outbound.Redactor(["Test User", "pump"], [], ["VALVE_TEST"])
    for text in (r"C:\test_user.pdf", "VALVE_TEST_User.pdf", "VALVE_TEST User", "PUMP_a.pdf"):
        masked = r.mask(text)
        assert "user" not in masked.lower() and "pump" not in masked.lower(), masked
        assert r.restore(masked) == text
    mail = json.dumps({"content": "first\nprobni@example.test"})
    assert "probni" not in r.mask(mail) and json.loads(r.mask(mail)) and r.restore(r.mask(mail)) == mail
    path = r"C:\Users\u1234@example.test"
    assert "u1234" not in r.mask(path) and r.restore(r.mask(path)) == path
    args = '{"PUMP_ID": "Test User"}'
    assert json.loads(r.restore(r.mask(args))) == json.loads(args)


def test_feishu_keeps_tags_but_not_names(monkeypatch):
    monkeypatch.setattr(outbound, "_people", lambda: (["Demo Probni", "pump", "demo1"], []))
    monkeypatch.setattr(outbound, "_codes", lambda: ["PUMP_01", "sw_Demo Probni", "VALVE_DEMO"])
    assert outbound.scrub("PC_01 (demo1)") == ("PC_01 (［人名］)", True)  # 网络设备名不豁免
    assert outbound.scrub("PUMP_01 running") == ("PUMP_01 running", False)
    for text in ("manual_Demo_Probni.pdf", "sw_Demo Probni", "VALVE_DEMO_Probni"):
        clean, changed = outbound.scrub(text)
        assert changed and "robni" not in clean, clean


def test_cutter_reads_people_only_when_needed(monkeypatch):
    calls = []
    monkeypatch.setattr(outbound, "_people", lambda: calls.append(1) or (["Demo Probni"], []))
    cut = outbound.cutter()
    assert cut("Demo", 0, 9) == "Demo" and not calls
    assert cut("aa Demo Probni", 0, 7) == cut("aa Demo Probni", 0, 9) == "aa " and len(calls) == 1
