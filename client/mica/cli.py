"""mica 命令行。默认输出表格，--json 输出原始数据。"""

import argparse
import getpass
import json
import sys
import unicodedata
from pathlib import Path

from . import __version__
from .api import LANGS, Api, MicaError, check_server, delete_token, load_config, save_config, save_token

STATUS = {"not_started": "未开始", "in_progress": "进行中", "done": "已完成", "handed_over": "已移交", "discarded": "已废弃",
          "paused": "已暂停", "busy": "忙碌", "assigned": "已安排", "idle": "空闲"}
SHIFT = {"day": "白班", "middle": "中班", "night": "夜班"}


# ---------------- 输出 ----------------
def _clean(v) -> str:
    """一格里不换行，去掉控制字符（正文里可能有会改动终端的字符）。"""
    text = "-" if v in (None, "") else str(v)
    return "".join(c if unicodedata.category(c)[0] != "C" else " " for c in text)


def _width(s: str) -> int:
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _cut(s: str, n: int) -> str:
    if _width(s) <= n:
        return s
    out = ""
    for c in s:
        if _width(out + c) > n - 1:
            break
        out += c
    return out + "…"


def table(heads: list[str], rows: list[list], limits: dict[int, int] | None = None) -> str:
    cells = [[_cut(_clean(v), (limits or {}).get(i, 40)) for i, v in enumerate(r)] for r in [heads, *rows]]
    widths = [max(_width(r[i]) for r in cells) for i in range(len(heads))]
    lines = ["  ".join(v + " " * (w - _width(v)) for v, w in zip(r, widths)).rstrip() for r in cells]
    return "\n".join([lines[0], "  ".join("-" * w for w in widths), *lines[1:]])


def _task_table(items: list[dict]) -> str:
    return table(["编号", "日期", "班次", "状态", "设备", "内容"],
                 [[f"#{x['id']}", x["date"], SHIFT.get(x["shift"], x["shift"]), STATUS.get(x["status"], x["status"]),
                   x.get("equipment"), x["content"]] for x in items], {4: 30, 5: 60})


def show_tasks(d: dict) -> str:
    return f"共 {d['total']} 条，显示 {len(d['items'])} 条\n" + (_task_table(d["items"]) if d["items"] else d.get("note", ""))


def show_history(d: dict) -> str:
    out = []
    for e in d.get("equipment", []):
        parts = "，".join(f"{_clean(k)} {v} 次" for k, v in e["faults_by_part"].items())
        out.append(f"{_clean(e['code'])} {_clean(e['name'])}（{e['since']} 起）\n"
                   f"任务 {e['tasks_total']} 条，未完成 {e['open']}；故障 {e['faults']} 次，最近 30 天 {e['faults_last_30_days']} 次"
                   + (f"\n故障部件：{parts}" if parts else "") + ("\n" + _task_table(e["recent"]) if e["recent"] else ""))
    return "\n\n".join(out) or d.get("note", "没有找到")


def show_duty(d: dict) -> str:
    head = f"{d['shift_date']} {SHIFT.get(d['shift'], d['shift'])}：在岗 {d['on_duty']} 人，忙碌 {d['busy']} 人"
    return head + ("\n" + table(["人员", "班组", "状态"], [[p["name"], p["team"], STATUS.get(p["status"], p["status"])]
                                                    for p in d["people"]]) if d["people"] else "")


def show_docs(d: dict) -> str:
    rows = d.get("results", [])
    if not rows:
        return "没有找到"
    if d.get("listing"):  # 没有关键词命中时，服务器列出这台设备的资料
        return f"没有关键词命中，列出这台设备的资料（{len(rows)} / {d.get('total')} 份{'，没有列全' if d.get('truncated') else ''}）：\n" + "\n".join(
            f"{_clean(h.get('doc'))} · {_clean(h.get('equipment'))} · {_clean(h.get('filename'))}" for h in rows)
    return "\n\n".join(f"{_clean(h.get('doc'))} · {_clean(h.get('equipment'))}{f' · 第 {page} 页' if (page := h.get('page')) else ''}"
                       f"\n  {_cut(_clean(h.get('text')), 300)}" for h in rows)


def show_spares(d: dict) -> str:
    if not d.get("items"):
        return d.get("note", "没有找到")
    return table(["编码", "名称", "型号", "厂家", "库存", "单位", "最低"],
                 [[x["code"], x["name"], x["model"], x["manufacturer"], f"{x['total']:g}", x["unit"], f"{x['minimum']:g}"]
                  for x in d["items"]])


# ---------------- 登录 ----------------
def _about(me: dict) -> str:
    depts = "\n".join(f"  {d['id']}  {_clean(d['name'])}{'（当前）' if d['id'] == me['department_id'] else ''}" for d in me["departments"])
    return f"可用的查询：{', '.join(me['tools'])}\n密钥到期：{me['expires_at'][:10]}\n单位（用 --dept 编号 切换）：\n{depts}"


def login(a) -> None:
    server = check_server(a.server or input("服务器地址："))
    # 密钥不从命令行参数收：会留在命令历史里
    token = (getpass.getpass("密钥（输入时不显示）：") if sys.stdin.isatty() else sys.stdin.readline()).strip()
    ca = str(Path(a.ca).resolve()) if a.ca else None  # AI 工具启动时的工作目录不一样，要存完整路径
    cfg = {"server": server, "lang": a.lang or "zh"} | ({"dept": a.dept} if a.dept else {}) | ({"ca": ca} if ca else {})
    me = Api(server, token, lang=cfg["lang"], dept=a.dept, ca=ca).me()
    save_token(server, token)
    save_config(cfg)
    print("登录成功。\n" + _about(me))


def logout(_) -> None:
    cfg = load_config()
    if cfg.get("server"):
        delete_token(cfg["server"])
    save_config({k: v for k, v in cfg.items() if k != "server"})
    print("已退出，这台电脑上保存的密钥已删除。密钥本身还有效，不再用时请到网页上撤销。")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mica", description="MICA 工作记录系统：只读查询（人名用代号代替）")
    p.add_argument("--version", action="version", version=__version__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--lang", choices=LANGS, help="内容的语言")
    common.add_argument("--dept", type=int, metavar="编号", help="查哪个单位（编号见 mica status）")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="命令")

    s = sub.add_parser("login", parents=[common], help="保存服务器地址和密钥")
    s.add_argument("--server", help="https://服务器地址")
    s.add_argument("--ca", help="服务器根证书文件（系统里装过就不用）")
    sub.add_parser("logout", help="删除这台电脑上保存的密钥")
    sub.add_parser("mcp", parents=[common], help="作为 MCP 服务运行，由 AI 工具启动")

    def query(name, tool, show, text):
        q = sub.add_parser(name, parents=[common], help=text)
        q.add_argument("--json", action="store_true", help="输出原始数据")
        q.set_defaults(tool=tool, show=show)
        return q

    query("status", None, _about, "查看密钥能查什么、有哪些单位")
    s = query("tasks", "search_tasks", show_tasks, "查任务")
    s.add_argument("keyword", nargs="?", help="内容里的词")
    s.add_argument("--equipment", help="设备编号或名称")
    s.add_argument("--team", help="班组")
    s.add_argument("--status", choices=["any", "open", "done", "not_started", "in_progress", "handed_over", "discarded"])
    s.add_argument("--kind", choices=["fault", "maintenance", "inspection", "other"])
    s.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD")
    s.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD")
    s.add_argument("--overdue", dest="overdue_only", action="store_true", help="只看超时未闭环的")
    s.add_argument("--limit", type=int, default=20, help="最多几条（1-40）")
    s = query("equipment", "equipment_history", show_history, "查设备的故障和检修历史")
    s.add_argument("equipment", help="设备编号或名称")
    s.add_argument("--days", type=int, default=180)
    s = query("on-duty", "on_duty", show_duty, "现在谁在岗")
    s.add_argument("--next", dest="which", action="store_const", const="next", help="下一个班")
    s = query("docs", "search_documents", show_docs, "在设备资料里搜索")
    s.add_argument("query")
    s.add_argument("--equipment", help="设备编号或名称")
    s = query("spares", "search_spares", show_spares, "查备件库存")
    s.add_argument("keyword")
    return p


def run(a) -> None:
    if a.cmd in ("login", "logout"):
        return (login if a.cmd == "login" else logout)(a)
    api = Api.from_config(lang=a.lang, dept=a.dept)
    if a.cmd == "mcp":
        from . import mcp_server

        return mcp_server.run(api)
    skip = ("cmd", "tool", "show", "json", "lang", "dept")
    data = api.query(a.tool, **{k: v for k, v in vars(a).items() if k not in skip}) if a.tool else api.me()
    print(json.dumps(data, ensure_ascii=False, indent=2) if a.json else a.show(data))


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # Windows 上重定向到文件默认不是 UTF-8
    try:
        run(parser().parse_args())
    except MicaError as e:
        sys.exit(f"错误：{e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)


if __name__ == "__main__":
    main()
