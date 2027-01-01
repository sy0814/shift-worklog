"""python -m pytest test_match.py （数据全部虚构）"""
import json
import random
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell

import match

OURS = ["备件编码", "名称 zh", "名称 sr", "名称 en", "规格型号", "主要技术参数", "生产厂家", "厂家订货号", "单位", "最低库存"]
COMPANY = ("库存ID 公司 库区代码 库区名称 库区等级 库区类型 ERP逻辑仓代码 ERP逻辑仓 批次号 库位代码 库位名称 物料代码 物料名称 物料俄文名称 单位名称 包装单位 "
           "记账单位数量 件装量 库存状态 作业状态 锁定状态 账务类型 不含税成本单价 含税单价 是否共享 是否闲置 供应商 申请部门 申请人").split()


@pytest.mark.parametrize("model,name,want", [
    ("6308-2RS", "深沟球轴承 6308-2RS", "exact"), ("6308-2RS", "深沟球轴承6308 2rs 内径40", "exact"),
    ("6308-2RS", "深沟球轴承 6308-2Z", ""), ("6308", "轴承 6308-2RS", "close"), ("6308", "轴承 16308", ""), ("6308", "轴承 63081", ""),
    ("LC1D09M7", "接触器 LC1-D09M7", "exact"), ("LC1D09", "接触器 LC1D09M7", "close"),
    ("YE3-132S-4 7.5kW", "电机 YE3-132S-4 75kW", ""), ("7.5kW-4P", "电机 75kW-4P", ""),
    ("M20×1.5", "接头 M20*1.5", "exact"), ("125-250", "泵 125 250", "exact"), ("125-250", "泵 125250", ""),
    ("СКF6308", "轴承 CKF6308", "exact"), ("DN50 PN16", "球阀 PN16 / DN50", "parts"), ("", "任意", ""), ("-", "任意-", ""),
])
def test_compare(model, name, want):
    assert match.compare(model, name) == want


def book(path, heads, rows, before=0):
    wb = Workbook()
    for _ in range(before):
        wb.active.append(["标题"])
    wb.active.append(heads)
    for r in rows:
        line = []
        for h in heads:
            cell = WriteOnlyCell(wb.active, r.get(h))
            if cell.data_type == "f":
                cell.data_type = "s"  # 原表里以 = 开头的文字
            line.append(cell)
        wb.active.append(line)
    wb.save(path)
    return str(path)


def ours(code, zh, model, **kw):
    return {"备件编码": code, "名称 zh": zh, "规格型号": model, **kw}


def stock(code, name, dept="选矿车间", **kw):
    return {"物料代码": code, "物料名称": name, "申请部门": dept, "单位名称": "个", "申请人": "张三虚构", "含税单价": 987654, **kw}


def run(tmp_path, a, b, *args):
    out = tmp_path / "out.xlsx"
    match.main([book(tmp_path / "a.xlsx", OURS, a), book(tmp_path / "b.xlsx", COMPANY, b, 2), "--out", str(out), *args])
    wb = load_workbook(out)
    dump = json.dumps([[c for c in r] for ws in wb for r in ws.iter_rows(values_only=True)], ensure_ascii=False)
    assert "张三虚构" not in dump and "987654" not in dump
    return {r[0]: dict(zip([c.value for c in wb["对照表"][1]], r)) for r in wb["对照表"].iter_rows(min_row=2, values_only=True)}, wb


A = [ours("SP-1", "轴承", "6308-2RS"), ours("SP-2", "接触器", "LC1D09M7"), ours("SP-3", "轴承", "6308-2RS"), ours("SP-4", "奇怪的东西", "ZZ-998877"),
     ours("SP-5", "传感器", "E2E-X5"), ours("00123", "已经对的", "ABC-123"), ours("SP-6", "减速机", "R77-DRE90")]
B = [stock("000045", "深沟球轴承 6308-2RS"), stock("000045", "深沟球轴承 6308-2RS"), stock("000046", "深沟球轴承 6308-2Z"),
     stock("000050", "接触器 LC1-D09M7 220V"), stock("000060", "接近开关 E2E-X5", "动力车间"), stock("00123", "已经对的 ABC-123"),
     stock("000071", "减速机 R77-DRE90 左"), stock("000072", "减速机 R77-DRE90 右")]


def test_rules(tmp_path):
    rows, wb = run(tmp_path, A, B, "--no-ai", "--dept", "选矿")
    assert (rows["SP-2"]["新编码"], rows["SP-2"]["确认"]) == ("000050", "是")
    assert rows["SP-1"]["新编码"] == "000045" and not rows["SP-1"]["确认"] and "重复" in rows["SP-1"]["依据"]
    assert not rows["SP-4"]["新编码"]
    assert not rows["SP-5"]["确认"] and "申请部门不同" in rows["SP-5"]["依据"]
    assert rows["00123"]["判断"] == "已经是公司代码"
    assert not rows["SP-6"]["确认"] and "2 个公司代码" in rows["SP-6"]["依据"]
    assert wb["可能重复的备件"].max_row == 3
    assert [s.value for s in wb["其他候选"]["E"]].count("000045") == 2  # 两行库存合并成一种


@pytest.fixture
def ollama(monkeypatch):
    state = {"reply": lambda q: {"choice": 0, "sure": True, "reason": ""}, "seen": []}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def send(self, body):
            data = json.dumps(body).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(data)

        def do_GET(self): self.send({"models": [{"name": "gpt-oss:120b-cloud"}, {"name": "qwen3:8b"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["seen"].append(body)
            r = state["reply"](json.loads(body["messages"][1]["content"]))
            self.send({"message": {"content": r if isinstance(r, str) else json.dumps(r)}})
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(match, "OLLAMA", f"http://127.0.0.1:{srv.server_port}")
    yield state
    srv.shutdown()


def pick(word):
    return lambda q: {"choice": next((o["编号"] for o in q["公司物料"] if word in o["名称"][0]), 0), "sure": True, "reason": "一样"}


def test_model_agrees(tmp_path, ollama):
    ollama["reply"] = pick("LC1")
    rows, _ = run(tmp_path, A, B, "--dept", "选矿")
    assert rows["SP-2"]["确认"] == "是" and ollama["seen"][0]["model"] == "qwen3:8b"
    assert "张三虚构" not in json.dumps(ollama["seen"], ensure_ascii=False)


@pytest.mark.parametrize("bad", [{"choice": 0, "sure": True, "reason": "不是"}, {"choice": 99, "sure": True, "reason": ""}, "不是 JSON",
                                 {"choice": True, "sure": True, "reason": ""}, {"choice": 1, "sure": False, "reason": "x"}])
def test_model_cannot_confirm_or_invent(tmp_path, ollama, bad):
    ollama["reply"] = lambda q: bad
    rows, _ = run(tmp_path, A, B, "--dept", "选矿")
    assert not any(r["确认"] for r in rows.values())
    assert {r["新编码"] for r in rows.values()} <= {None, *(b["物料代码"] for b in B)}


def test_model_only_match_needs_review(tmp_path, ollama):
    ollama["reply"] = pick("法兰")
    rows, _ = run(tmp_path, [ours("X", "法兰垫片", "")], [stock("7", "法兰垫片 石墨"), stock("8", "螺栓")], "--dept", "")
    assert rows["X"]["新编码"] == "7" and not rows["X"]["确认"]


def test_formula_text_and_big_table(tmp_path):
    rnd = random.Random(1)
    b = [stock(f"{i % 9000:06}", f"物料{rnd.choice(['轴承', '电机', '阀门'])} T{i % 9000}-{rnd.randint(1, 9)}K") for i in range(13500)]
    b += [stock("=1+1", "=HYPERLINK(\"x\") QQ-5511")]
    rows, wb = run(tmp_path, [ours(f"S{i}", "电机", f"T{i * 7}-5K") for i in range(155)] + [ours("F", "坏", "QQ-5511")], b, "--no-ai", "--dept", "选矿")
    assert len(rows) == 156 and rows["F"]["新编码"] == "=1+1"
    assert all(c.data_type != "f" for ws in wb for r in ws.iter_rows() for c in r)
