"""在线更新（系统设置 → 系统更新）：检查新版本、要重新输入密码、只装 master 最新版、
在 Windows 上写请求并启动计划任务 WorkRecordUpdate；update.ps1 写的结果补进操作记录（只补一次）。"""

import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app import restore_service, storage_service
from app import update_service as us

ROOT = Path(__file__).resolve().parents[2]
OLD, NEW = "a" * 40, "b" * 40
FILES = (us.REQUEST, us.STATUS, restore_service.REQUEST, restore_service.STATUS)


def commit(title, sha="c" * 40, parents=1):
    return {"sha": sha, "parents": [{}] * parents,
            "commit": {"message": f"{title}\n\nbody", "committer": {"date": "2026-12-24T08:00:00Z"}}}


@pytest.fixture
def github(monkeypatch, tmp_path):
    """假的 GitHub：master 最新 = NEW，现在装的 = OLD。"""
    gh = {"commits/master": (200, commit("x", NEW)),
          f"compare/{OLD}...{NEW}": (200, {"status": "ahead", "commits": [commit("先做的"), commit("后做的"), commit("Merge", parents=2)]})}

    def get(url, **kw):
        code, body = gh[url.removeprefix(us.REPO_API + "/")]
        return httpx.Response(code, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(us.httpx, "get", get)
    ver = tmp_path / "version.txt"
    ver.write_text(f"{OLD} 2026-12-20T10:00:00+01:00\n")
    monkeypatch.setattr(us, "VERSION_FILE", ver)
    clean = lambda: [(storage_service.data_dir() / n).unlink(missing_ok=True) for n in FILES]  # noqa: E731
    clean()
    yield gh
    clean()


@pytest.fixture
def windows(monkeypatch):
    calls = []
    monkeypatch.setattr(us, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(us.subprocess, "run", lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    return calls


def test_admin_only(client, leader_h, github):
    assert client.get("/api/system-update", headers=leader_h).status_code == 403
    assert client.post("/api/system-update/check", headers=leader_h).status_code == 403
    assert client.post("/api/system-update", headers=leader_h, json={"sha": NEW, "password": "x"}).status_code == 403


def test_check(client, admin_h, github, monkeypatch):
    st = client.get("/api/system-update", headers=admin_h).json()
    assert st["current"]["sha"] == OLD and st["status"] is None and st["pending"] is st["stuck"] is st["windows"] is False
    r = client.post("/api/system-update/check", headers=admin_h).json()
    assert r["newer"] is True and r["latest"]["sha"] == NEW
    assert [c["title"] for c in r["commits"]] == ["后做的", "先做的"]  # 新的在前，不列合并提交
    # GitHub 上没有现在这个版本、或不知道现在是哪个版本：照样能更新，只是列不出内容
    github[f"compare/{OLD}...{NEW}"] = (404, {})
    assert client.post("/api/system-update/check", headers=admin_h).json() == {"latest": r["latest"], "newer": True, "commits": []}
    us.VERSION_FILE.write_text("$Format:%H %cI$\n")
    assert client.get("/api/system-update", headers=admin_h).json()["current"] is None
    assert client.post("/api/system-update/check", headers=admin_h).json()["newer"] is True
    us.VERSION_FILE.write_text(f"{NEW} 2026-12-24T08:00:00Z\n")
    assert client.post("/api/system-update/check", headers=admin_h).json()["newer"] is False
    # 服务器上不了网
    monkeypatch.setattr(us.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("no route")))
    r = client.post("/api/system-update/check", headers=admin_h)
    assert r.status_code == 502 and r.json()["detail"] == "update: cannot reach GitHub: no route"


def test_checks_before_starting(client, admin_h, github, monkeypatch):
    def post(**kw):
        return client.post("/api/system-update", headers=admin_h, json={"sha": NEW, "password": "admin123"} | kw)

    assert post(password="wrong").json()["detail"] == "wrong password"
    assert post(sha="../evil").status_code == 422
    assert "only on the Windows server" in post().json()["detail"]
    monkeypatch.setattr(us, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(us.subprocess, "run", lambda *a, **k: pytest.fail("不该启动"))
    r = post(sha="d" * 40)  # 不是 master 最新的（别人 fork 的提交，或者刚好又有了新版本）
    assert r.status_code == 409 and "check again" in r.json()["detail"]
    (storage_service.data_dir() / restore_service.REQUEST).write_text("{}")
    assert "already running" in post().json()["detail"]
    assert not us.pending()


def test_request_on_windows(client, admin_h, github, windows, monkeypatch):
    body = {"sha": NEW, "password": "admin123"}
    r = client.post("/api/system-update", headers=admin_h, json=body)
    assert r.status_code == 202, r.text
    assert windows == [["schtasks", "/Run", "/TN", "WorkRecordUpdate"]]
    f = storage_service.data_dir() / us.REQUEST
    req = json.loads(f.read_text(encoding="utf-8"))
    assert req["sha"] == NEW and req["id"] == r.json()["id"] and req["by_id"]
    st = client.get("/api/system-update", headers=admin_h).json()
    assert st["pending"] is True and st["stuck"] is False
    assert "already running" in client.post("/api/system-update", headers=admin_h, json=body).json()["detail"]
    # 更新时也不能开始恢复
    r = client.post("/api/storage/restore", headers=admin_h, json={"file": "x", "password": "admin123"})
    assert r.status_code == 409 and "already running" in r.json()["detail"]
    # 计划任务一直没启动：页面能看出来，也可以重新提交
    old = time.time() - 90
    os.utime(f, (old, old))
    assert client.get("/api/system-update", headers=admin_h).json()["stuck"] is True
    assert client.post("/api/system-update", headers=admin_h, json=body).status_code == 202
    # 计划任务还没装
    f.unlink()
    monkeypatch.setattr(us.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1))
    r = client.post("/api/system-update", headers=admin_h, json=body)
    assert r.status_code == 409 and "update task not found" in r.json()["detail"] and not f.exists()


def test_finished_update_is_audited_once(client, admin_h, github):
    me = client.get("/api/auth/me", headers=admin_h).json()
    f = storage_service.data_dir() / us.STATUS
    st = {"id": "abc", "state": "running", "step": "prepare", "started": "2026-12-24 20:00:00", "at": "2026-12-24 20:01:00",
          "sha": NEW, "by": "Admin", "by_id": me["id"], "message": ""}

    def rows():
        client.get("/api/system-update", headers=admin_h)
        hist = client.get("/api/audit", headers=admin_h, params={"entity": "setting"}).json()
        return [x for x in (hist["items"] if isinstance(hist, dict) else hist) if x.get("action") == "system_update"]

    f.write_text(json.dumps(st), encoding="utf-8")
    assert rows() == [] and us.busy()
    f.write_text(json.dumps(st | {"state": "done"}), encoding="utf-8-sig")  # PowerShell 写的可能带 BOM
    assert len(rows()) == 1 and len(rows()) == 1 and not us.busy()
    # 更新到一半停电：状态一直是 running，过了最长时间就算失败，不会永远不能再更新
    f.write_text(json.dumps(st), encoding="utf-8")
    old = time.time() - us.STALE_SECONDS - 60
    os.utime(f, (old, old))
    assert not us.busy() and us.status()["state"] == "failed"
    assert len(rows()) == 2


def test_scripts_match_backend():
    """任务名、仓库、文件名、步骤名在 PowerShell、后端、网页三处要一致。"""
    common = (ROOT / "deploy/windows/common.ps1").read_text(encoding="utf-8-sig")
    update = (ROOT / "deploy/windows/update.ps1").read_text(encoding="utf-8-sig")
    assert f"$TaskUpdate = '{us.TASK}'" in common
    assert f"$UpdateRepoUrl = '{us.REPO_API.replace('api.github.com/repos', 'github.com')}'" in common
    assert us.REQUEST in update and us.STATUS in common
    steps = set(re.findall(r"Set-UpdateStep '(\w+)'", update))
    i18n = (ROOT / "frontend/src/i18n.js").read_text(encoding="utf-8")
    blocks = re.findall(r"updSteps: \{(.*?)\}", i18n)
    assert steps and len(blocks) == 3
    for b in blocks:
        assert steps <= set(re.findall(r"(\w+):", b))
    # 版本号靠 GitHub 打 ZIP 时填
    assert (ROOT / "backend/app/version.txt").read_text().strip() == "$Format:%H %cI$"
    assert "backend/app/version.txt export-subst" in (ROOT / ".gitattributes").read_text(encoding="utf-8")
