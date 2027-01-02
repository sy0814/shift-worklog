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
    assert not any(r["确认"] for r in rows.values())  # 一律要人确认
    assert not any(r["判断"] == "可信" for r in rows.values())  # 没用模型就不算可信
    assert rows["SP-2"]["新编码"] == "000050"
    assert rows["SP-1"]["新编码"] == "000045" and "重复" in rows["SP-1"]["依据"]
    assert not rows["SP-4"]["新编码"] and "申请部门不同" in rows["SP-5"]["依据"]
    assert rows["00123"]["判断"] == "已经是公司代码"
    assert "2 个公司代码" in rows["SP-6"]["依据"]
    assert wb["可能重复的备件"].max_row == 3
    assert [s.value for s in wb["其他候选"]["E"]].count("000045") == 2  # 两行库存合并成一种
    for ws in wb.worksheets[1:]:  # 换了工作表顺序，系统也不能把别的表当成对照表
        assert not {"旧编码", "新编码", "公司物料代码", "物料代码"} & {c.value for c in ws[1]}


LOCAL = {"name": "qwen3:8b", "size": 5_200_000_000, "details": {"format": "gguf"}}


@pytest.fixture
def ollama(monkeypatch):
    state = {"reply": lambda q: {"choice": 0, "sure": True, "reason": ""}, "seen": [], "models": [LOCAL | {"name": "gpt-oss:120b-cloud"}, LOCAL]}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def send(self, body):
            data = json.dumps(body).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(data)

        def do_GET(self): self.send({"models": state["models"]})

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
    return lambda q: {"choice": next((o["编号"] for o in q["公司物料"] if word in o["名称"]), 0), "sure": True, "reason": "一样"}


def test_model_agrees(tmp_path, ollama):
    ollama["reply"] = pick("LC1")
    rows, _ = run(tmp_path, A, B, "--dept", "选矿")
    assert rows["SP-2"]["判断"] == "可信" and not rows["SP-2"]["确认"] and ollama["seen"][0]["model"] == "qwen3:8b"
    assert "张三虚构" not in json.dumps(ollama["seen"], ensure_ascii=False)


@pytest.mark.parametrize("a,b", [
    (ours("X", "轴承", "6308"), [stock("1", "轴承 6308 2RS")]),
    (ours("X", "电机", "380V"), [stock("1", "电加热器 380V")]),
    (ours("X", "接触器", "LC1D09M7"), [stock("1", "用于 LC1D09M7 的触点")]),
    (ours("X", "开关", "KT-5200"), [stock("1", "开关 KT-5200_B")]),
    (ours("X", "泵", "RM-4112"), [stock("1", "泵 RM-4112", "别的"), stock("1", "套圈")]),
    (ours("X", "泵", "RM-4112"), [stock(123, "泵 RM-4112")]),
    (ours("X", "泵", "RM-4112"), [stock("1", "泵 RM-4112"), stock("2", "泵 RM-4112")] + [stock(f"9{i}", "泵 RM-4112 泵", "别的") for i in range(9)]),
    (ours("1", "泵", "RM-4112"), [stock("1", "螺栓 QQ-1234")]),
])
def test_doubtful_never_trusted(tmp_path, ollama, a, b):
    ollama["reply"] = lambda q: {"choice": 1, "sure": True, "reason": "一样"}
    rows, _ = run(tmp_path, [a], b, "--dept", "选矿")
    (row,) = rows.values()
    assert row["判断"] == "需核对" and not row["确认"]


@pytest.mark.parametrize("bad", [{"choice": 0, "sure": True, "reason": "不是"}, {"choice": 99, "sure": True, "reason": ""}, "不是 JSON",
                                 {"choice": True, "sure": True, "reason": ""}, {"choice": 1, "sure": False, "reason": "x"}])
def test_model_cannot_confirm_or_invent(tmp_path, ollama, bad):
    ollama["reply"] = lambda q: bad
    rows, _ = run(tmp_path, A, B, "--dept", "选矿")
    assert not any(r["确认"] or r["判断"] == "可信" for r in rows.values())
    assert {r["新编码"] for r in rows.values()} <= {None, *(b["物料代码"] for b in B)}
    if bad == "不是 JSON":
        assert len(ollama["seen"]) == 6  # 连着 3 条（各 2 次）没回答就不再等


@pytest.mark.parametrize("models", [[LOCAL | {"remote_host": "https://x"}], [LOCAL | {"name": "qwen3:8b-cloud"}], [LOCAL | {"name": "mystery:1b"}], [LOCAL | {"name": "qwen3:custom"}],
                                    [LOCAL | {"size": 384}], [{"name": "qwen3:8b"}]])
def test_only_known_local_models(ollama, models):
    ollama["models"] = models
    assert match.find_model(None)[0] is None
    assert match.find_model("qwen3:8b")[0] is None


def test_codes_kept_as_is(tmp_path):
    rows, _ = run(tmp_path, [ours("K  2", "泵", "RM-4112"), ours("K 2", "气缸", "ZX-5511")], [stock("A  1", "泵 RM-4112")], "--no-ai", "--dept", "")
    assert rows["K  2"]["新编码"] == "A  1" and not rows["K 2"]["新编码"]
    wb = Workbook()
    wb.active.append(["物料代码", "物料名称"])
    wb.active.append([123, "泵"])
    wb.active["A2"].number_format = "000000"
    wb.save(tmp_path / "n.xlsx")
    assert match.table(tmp_path / "n.xlsx", match.COMPANY, {"code", "name"})[1][0]["code"] == "000123"


def test_refuses(tmp_path):
    a, b = book(tmp_path / "1.xlsx", OURS, A), book(tmp_path / "2.xlsx", COMPANY, B)
    nodept = book(tmp_path / "3.xlsx", COMPANY, [stock("1", "泵", "")])
    for args in ([a, b, "--out", b], [a, nodept, "--dept", "选矿"], [a, b, "--dept", "没有这个"]):
        with pytest.raises(SystemExit):
            match.main([*args, "--no-ai"])
    assert load_workbook(b).sheetnames == ["Sheet"]


@pytest.mark.parametrize("heads", [["Šifra rezervnog dela", "Naziv zh", "Naziv sr", "Naziv en", "Model / tip", "Glavni tehnički parametri", "Proizvođač",
                                    "Kataloški broj proizvođača", "Jedinica"],
                                   ["Spare code", "Name zh", "Name sr", "Name en", "Model", "Main technical parameters", "Manufacturer",
                                    "Manufacturer part number", "Unit"]])
def test_exports_in_other_languages(tmp_path, heads):
    path = book(tmp_path / "x.xlsx", heads, [dict(zip(heads, "abcdefghi"))])
    assert match.table(path, match.OURS, {"code", "model"})[2] == set(match.OURS)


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


@pytest.mark.parametrize("n", [1, 2])
def test_own_department_never_cut_off(tmp_path, n):
    b = [stock(f"9{i}", "泵 RM-4112 虚构厂", "别的") for i in range(12)] + [stock(f"1{i}", "RM-4112 " + "很长的说明" * 30) for i in range(n)]
    rows, _ = run(tmp_path, [ours("X", "泵", "RM-4112", 生产厂家="虚构厂")], b, "--no-ai", "--dept", "选矿")
    assert rows["X"]["新编码"] == "10" and ("2 个公司代码" in rows["X"]["依据"]) == (n == 2)


def test_same_code_different_rows_shown(tmp_path, ollama):
    ollama["reply"] = lambda q: {"choice": 1, "sure": True, "reason": ""}
    rows, wb = run(tmp_path, [ours("X", "泵", "RM-4112")], [stock("111", "泵 RM-4112", "别的", 物料俄文名称="Насос", 单位名称="台"),
                                                                   stock("111", "套圈", 物料俄文名称="Кольцо")], "--dept", "选矿")
    assert rows["X"]["公司物料名称"] == "套圈（别的部门写的是：泵 RM-4112）" == wb["其他候选"]["F2"].value
    assert (rows["X"]["公司俄文名称"], rows["X"]["公司单位"]) == ("Кольцо", "个") and "Насос" not in str(ollama["seen"])
    assert "套圈" in ollama["seen"][0]["messages"][1]["content"] and "不同的名称" in rows["X"]["依据"]


def test_long_number_code_stops(tmp_path):
    for fmt in ("General", "0" * 18):
        wb = Workbook()
        wb.active.append(["物料代码", "物料名称"])
        wb.active.append([12345678901234567, "泵"])
        wb.active["A2"].number_format = fmt
        wb.save(tmp_path / "n.xlsx")
        with pytest.raises(SystemExit, match="15 位"):
            match.materials(match.table(tmp_path / "n.xlsx", match.COMPANY, {"code", "name"})[1])


def test_csv_keeps_line_breaks(tmp_path):
    (tmp_path / "c.csv").write_bytes('物料代码,物料名称\r\n"K\n2",泵\r\nK2,气缸\r\n'.encode("gb18030"))
    assert {m["code"] for m in match.materials(match.table(tmp_path / "c.csv", match.COMPANY, {"code", "name"})[1])[0]} == {"K\n2", "K2"}


def test_never_overwrites_at_save(tmp_path):
    path = tmp_path / "late.xlsx"
    path.write_text("别人的")
    with pytest.raises(SystemExit):
        match.write(path, [], set())
    assert path.read_text() == "别人的"


def sheet(path, rows, title="Sheet"):
    wb = Workbook()
    wb.active.title = title
    for r in rows:
        wb.active.append(r)
    wb.save(path)
    return str(path)


NEED = {"code", "name"}


@pytest.mark.parametrize("rows", [
    [["库存", "* 物料代码", "物料\n名称（中文）", "申请部门："], ["1", "0045", "轴承", "选矿"]],
    [["导出时间"], ["库存", "物料信息", None, "申请部门"], [None, "物料代码", "物料名称", None], ["1", "0045", "轴承", "选矿"]],
    [["库存", None, "物料名称", "申请部门"], [None, "物料代码", None, None], ["1", "0045", "轴承", "选矿"]],
])
def test_untidy_headers(tmp_path, rows):
    _, out, _ = match.table(sheet(tmp_path / "a.xlsx", rows), match.COMPANY, NEED)
    assert [(r["code"], r["name"], r["dept"]) for r in out] == [("0045", "轴承", "选矿")]


def answers(monkeypatch, *given):
    left = list(given)
    monkeypatch.setattr("builtins.input", lambda *_: left.pop(0))
    return left


def test_pick_columns_by_hand(tmp_path, monkeypatch):
    path = sheet(tmp_path / "a.xlsx", [["甲", "乙", "丙", "丁"], ["轴承", "x", "0045", "选矿"]])
    # 数据行、代码（先输错一次）、名称、俄文、单位、部门、供应商、库区、型号、确认
    left = answers(monkeypatch, "2", "", "ZZ", "C", "a", "", "", "D", "", "", "", "")
    _, out, columns = match.table(path, match.COMPANY, NEED, True)
    assert not left and columns == {"code", "name", "dept"}
    assert (out[0]["code"], out[0]["name"], out[0]["dept"]) == ("0045", "轴承", "选矿")


def test_correct_wrong_guess(tmp_path, monkeypatch):
    path = sheet(tmp_path / "a.xlsx", [["物料代码", "物料名称", "新物料代码", "申请部门"], ["OLD", "轴承", "0045", "选矿"]])
    left = answers(monkeypatch, "n", "", "C", "", "", "", "-", "", "", "", "")
    _, out, columns = match.table(path, match.COMPANY, NEED, True)
    assert not left and columns == {"code", "name"} and out[0]["code"] == "0045"


def test_double_click_flow(tmp_path, monkeypatch):
    files = [book(tmp_path / "a.xlsx", OURS, A), book(tmp_path / "b.xlsx", COMPANY, B)]
    monkeypatch.setattr(match, "choose_file", lambda _: files.pop(0))
    left = answers(monkeypatch, "", "", "1")
    out = tmp_path / "out.xlsx"
    match.main(["--no-ai", "--out", str(out)])
    assert not left and load_workbook(out)["对照表"].max_row == len(A) + 1


@pytest.mark.parametrize("name,want", [
    ("等离子切割系统 / 海宝 Powermax105 SYNC", "Powermax105 SYNC"), ("轴承 / SKF 6308-2RS", "6308-2RS"),
    ("切割机 / Powermax 105 SYNC", "Powermax 105 SYNC"), ("电机 YE3-132S-4 7.5kW", "YE3-132S-4 7.5kW"),
    ("Kontaktor Schneider LC1D09M7 za motor", "LC1D09M7"), ("电磁阀 24V", ""), ("球阀 DN50 PN16", ""), ("螺栓 M8", ""), ("扳手", ""),
])
def test_model_in_name(name, want):
    assert match.model_in(name) == want


def test_name_maker_model_in_one_column(tmp_path, ollama):
    name = "等离子切割系统 / 海宝 Powermax105 SYNC"
    ollama["reply"] = lambda _: {"choice": 1, "sure": True, "reason": "相同"}
    a = [ours("SP-1", name, ""), ours("SP-2", "轴承 / SKF 6308-2RS", "-")]
    b = [stock("001", name), stock("002", "等离子切割系统 / 海宝 Powermax85 SYNC"), stock("004", "深沟球轴承 6308-2RS"), stock("005", "深沟球轴承 6308-2Z")]
    got, _ = run(tmp_path, a, b, "--dept", "选矿")
    assert (got["SP-1"]["新编码"], got["SP-1"]["判断"]) == ("001", match.SURE)
    assert (got["SP-2"]["新编码"], got["SP-2"]["判断"]) == ("004", match.CHECK)
    assert "从名称里取的是「6308-2RS」" in got["SP-2"]["依据"]


def test_repeated_codes_are_merged(tmp_path, ollama):
    ollama["reply"] = lambda _: {"choice": 1, "sure": True, "reason": "相同"}
    name = "等离子切割系统 / 虚构牌 PMX-1055 SYNC / 等离子切割"
    a = [ours("SP-1", name, ""), ours("SP-1", name, "", 单位="台"), ours("SP-2", "泵", "RM-4112"), ours("SP-2", "风机", "RM-4112")]
    b = [stock(9000000001, name)] * 3 + [stock(9000000002, "泵 RM-4112")]
    got, _ = run(tmp_path, a, b, "--dept", "选矿")
    assert len(got) == 2
    assert (got["SP-1"]["新编码"], got["SP-1"]["判断"], got["SP-1"]["系统单位"]) == ("9000000001", match.SURE, "台")
    assert got["SP-2"]["判断"] == match.CHECK and "名称或型号不一样" in got["SP-2"]["依据"]


def test_swapped_or_same_files(tmp_path, monkeypatch):
    a, b = book(tmp_path / "a.xlsx", OURS, A), book(tmp_path / "b.xlsx", COMPANY, B)
    files = [b, b, b, a]  # 先两次都选公司表，重选时又选反
    monkeypatch.setattr(match, "choose_file", lambda _: files.pop(0))
    left = answers(monkeypatch, "")
    assert match.choose_files() == (a, b) and not files and not left


@pytest.mark.parametrize("zh,model,name,same", [
    ("等离子切割系统 / 虚构牌 PMX-1055 SYNC", "", "切割机（PMX1055 sync）/ 等离子", True),
    ("轴承 / SKF 6308-2RS", "", "6308-2RS 深沟球轴承 SKF", True), ("轴承", "6308-2RS", "深沟球轴承 6308 2RS", True),
    ("轴承 6308-2RS", "6308-2RS", "深沟球轴承 6308-2RS", True), ("轴承", "6308-2RS", "轴承 6308-2Z", False),
    ("电机 YE3-132 1.5kW", "", "电机 YE3-132 15kW", False), ("泵 125-250", "", "泵 125250", False),
    ("电磁阀 24V", "", "继电器 24V", False), ("扳手", "", "扳手", False), ("轴承 6308", "", "轴承 6308 2RS", False),
])
def test_letters_and_digits(zh, model, name, same):
    assert (match.relation({"zh": zh, "model": model}, name) == "same") is same


def test_same_letters_beat_partial(tmp_path):
    a = [ours("SP-1", "切割机 / 甲牌 PMX-1055 SYNC", "")]
    b = [stock("001", "切割系统 / 乙写法 PMX1055 SYNC"), stock("002", "切割系统 PMX-1055 SYNC PRO"), stock("003", "切割系统 PMX-85 SYNC")]
    got, _ = run(tmp_path, a, b, "--no-ai", "--dept", "")
    assert got["SP-1"]["新编码"] == "001" and "英文和数字完全一致" in got["SP-1"]["依据"]
    assert got["SP-1"]["系统里的英文数字"] == "PMX-1055 SYNC" and got["SP-1"]["公司的英文数字"] == "PMX1055 SYNC"
