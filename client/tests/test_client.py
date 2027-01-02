"""用假服务器测命令行和 MCP（真的起一个 stdio 进程握手）。数据都是编的。"""

import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from mica import api, cli

TOKEN = "mka_" + "x" * 43
TASK = {"id": 7, "date": "2027-01-02", "shift": "day", "team": "一班", "status": "done", "kind": "fault",
        "content": "更换轴承\x1b[31m 第二行", "workers": ["NAME_AB12"], "equipment": "P-101 渣浆泵"}
ANSWERS = {
    "me": {"tools": ["search_tasks", "on_duty"], "departments": [{"id": 1, "name": "电气"}], "department_id": 1,
           "names_hidden": True, "expires_at": "2027-06-30T00:00:00Z"},
    "tasks": {"data": {"total": 1, "items": [TASK]}},
}


@pytest.fixture
def server(tmp_path, monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            name = url.path.removeprefix("/api/ext/v1/")
            seen.append((name, parse_qs(url.query), dict(self.headers)))
            ok = self.headers["Authorization"] == f"Bearer {TOKEN}"
            status = 401 if not ok else 200 if name in ANSWERS else 403
            body = json.dumps(ANSWERS[name] if status == 200 else {"detail": "x"}).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("MICA_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("MICA_SERVER", f"http://127.0.0.1:{httpd.server_port}")
    monkeypatch.setenv("MICA_TOKEN", TOKEN)
    yield seen
    httpd.shutdown()


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["mica", *args])
    cli.main()


def test_table_and_params(server, monkeypatch, capsys):
    run(monkeypatch, "tasks", "轴承", "--equipment", "P-101", "--dept", "1", "--overdue")
    out = capsys.readouterr().out
    assert "#7" in out and "更换轴承" in out and "\x1b" not in out
    name, query, headers = server[-1]
    assert name == "tasks" and headers["X-Department"] == "1"
    assert query == {"keyword": ["轴承"], "equipment": ["P-101"], "overdue_only": ["true"], "limit": ["20"], "lang": ["zh"]}


def test_json_and_errors(server, monkeypatch, capsys):
    run(monkeypatch, "tasks", "--json")
    assert json.loads(capsys.readouterr().out)["total"] == 1
    with pytest.raises(SystemExit, match="没有权限"):
        run(monkeypatch, "spares", "轴承")
    monkeypatch.setenv("MICA_TOKEN", "mka_bad")
    with pytest.raises(SystemExit, match="密钥无效"):
        run(monkeypatch, "status")


@pytest.mark.parametrize("url", ["http://10.0.0.5", "ftp://a", "https://u:p@a", ""])
def test_bad_server(url):
    with pytest.raises(api.MicaError):
        api.check_server(url)


def test_server_kept_to_origin():
    assert api.check_server("mica.example/login?x=1") == "https://mica.example"


def test_login_saves_token_outside_config(server, monkeypatch, tmp_path, capsys):
    saved = {}
    monkeypatch.setattr(cli, "save_token", lambda s, t: saved.update({s: t}))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(TOKEN + "\n"))
    url = os.environ["MICA_SERVER"]
    run(monkeypatch, "login", "--server", url)
    assert saved == {url: TOKEN}
    assert TOKEN not in (tmp_path / "config.json").read_text("utf-8") + capsys.readouterr().out


def test_mcp_stdio(server):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        exe = os.environ.get("MICA_EXE")  # CI 里换成打包好的 exe 再跑一遍
        params = StdioServerParameters(command=exe or sys.executable, args=["mcp"] if exe else ["-m", "mica", "mcp"],
                                       env=dict(os.environ), cwd=Path(__file__).parent.parent)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
            await s.initialize()
            tools = (await s.list_tools()).tools
            good = await s.call_tool("search_tasks", {"keyword": "轴承"})
            bad = await s.call_tool("search_tasks", {"limit": 999})
            return tools, good, bad

    tools, good, bad = asyncio.run(go())
    assert [x.name for x in tools] == ["search_tasks", "on_duty"]  # 只列这把密钥开了的
    dumped = good.model_dump(mode="json")
    assert "更换轴承" in json.dumps(dumped, ensure_ascii=False)
    assert bad.model_dump().get("isError", bad.model_dump().get("is_error")) is True


def test_env_token_needs_server(server, monkeypatch):
    api.save_config({"server": "https://old.example"})
    monkeypatch.delenv("MICA_SERVER")
    with pytest.raises(SystemExit, match="MICA_SERVER"):
        run(monkeypatch, "status")


def test_other_server_drops_unit(server, monkeypatch):
    api.save_config({"server": "https://old.example", "dept": 9, "ca": "missing.pem"})
    run(monkeypatch, "status")
    assert "X-Department" not in server[-1][2]


def test_zero_is_sent(server, monkeypatch):
    run(monkeypatch, "tasks", "--limit", "0")
    assert server[-1][1]["limit"] == ["0"]


def test_show_docs_list_and_missing_page():
    from mica.cli import show_docs
    row = {"doc": "液压图", "equipment": "BM-901 虚构磨机", "filename": "a.png", "page": None, "text": "x"}
    assert "页" not in show_docs({"results": [row]}) and "第 3 页" in show_docs({"results": [row | {"page": 3}]})
    text = show_docs({"results": [row], "listing": True, "total": 2, "truncated": True})
    assert "1 / 2 份，没有列全" in text and "a.png" in text and "None" not in text
