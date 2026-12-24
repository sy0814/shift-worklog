"""在线更新（网页「系统设置 → 系统更新」，仅系统管理员），不用到服务器上操作。

和「从备份恢复」一样，真正更新的是 deploy/windows/update.ps1：程序不能一边运行一边替换自己，所以网页把要装的版本写进
data\\update-request.json，再启动计划任务 WorkRecordUpdate（以 SYSTEM 运行 update.ps1 -FromFile）。
脚本下载、准备好以后才停服务，失败会自动退回原来的版本；进度和结果写进 data\\update-status.json。

只在管理员点「检查更新」和「开始更新」时才访问 GitHub，没有定时检查。
"""

import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from . import audit
from .models import User
from .storage_service import data_dir

TASK = "WorkRecordUpdate"  # deploy/windows/common.ps1 的 $TaskUpdate
REPO_API = "https://api.github.com/repos/sy0814/shift-worklog"  # 和 common.ps1 的 $UpdateRepoUrl 是同一个仓库
BRANCH = "master"
REQUEST = "update-request.json"
STATUS = "update-status.json"
VERSION_FILE = Path(__file__).with_name("version.txt")  # GitHub 打 ZIP 时填上提交号（.gitattributes 的 export-subst）
STUCK_SECONDS = 60  # 提交这么久请求文件还在 = 计划任务没启动
STALE_SECONDS = 2 * 3600 + 600  # 计划任务最长跑 2 小时，状态文件更久没动 = 中途断了（例如停电）
MAX_COMMITS = 100


def current() -> dict | None:
    """现在装的版本 {sha, date}；不是从 GitHub 的 ZIP 装的（例如 git clone）就不知道，返回 None。"""
    try:
        m = re.match(r"^([0-9a-f]{40}) (\S+)", VERSION_FILE.read_text(encoding="utf-8"))
    except OSError:
        return None
    return {"sha": m[1], "date": m[2]} if m else None


def _get(path: str) -> httpx.Response:
    return httpx.get(f"{REPO_API}/{path}", timeout=15, follow_redirects=True,
                     headers={"Accept": "application/vnd.github+json", "User-Agent": "workrecord-updater"})


def _latest() -> dict:
    r = _get(f"commits/{BRANCH}")
    r.raise_for_status()
    c = r.json()
    return {"sha": c["sha"], "date": c["commit"]["committer"]["date"]}


def check() -> dict:
    """问 GitHub 最新版本：{latest, newer, commits（这次会更新的内容，新的在前）}。连不上抛 RuntimeError。"""
    try:
        latest = _latest()
        cur = current()
        if cur and cur["sha"] == latest["sha"]:
            return {"latest": latest, "newer": False, "commits": []}
        if not cur:
            return {"latest": latest, "newer": True, "commits": []}
        r = _get(f"compare/{cur['sha']}...{latest['sha']}")
        if r.status_code == 404:  # GitHub 上没有现在这个版本：列不出改了什么，照样可以更新
            return {"latest": latest, "newer": True, "commits": []}
        r.raise_for_status()
        cmp = r.json()
        commits = [{"title": c["commit"]["message"].split("\n")[0], "date": c["commit"]["committer"]["date"]}
                   for c in reversed(cmp["commits"]) if len(c["parents"]) < 2]  # 合并提交没有内容，不列
        return {"latest": latest, "newer": cmp["status"] in ("ahead", "diverged"), "commits": commits[:MAX_COMMITS]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"cannot reach GitHub: {e}") from e


def _read_json(name: str) -> dict | None:
    try:
        return json.loads((data_dir() / name).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _age(name: str) -> float:
    try:
        return time.time() - (data_dir() / name).stat().st_mtime
    except OSError:
        return 0


def status() -> dict | None:
    """最近一次更新：{id, state: running/done/failed, step, started, at, sha, by, by_id, message}。"""
    st = _read_json(STATUS)
    if st and st.get("state") == "running" and _age(STATUS) > STALE_SECONDS:
        st |= {"state": "failed", "message": "interrupted"}
    return st


def pending() -> bool:
    """已经提交、计划任务还没开始处理。"""
    return (data_dir() / REQUEST).exists()


def stuck() -> bool:
    return pending() and _age(REQUEST) > STUCK_SECONDS


def busy() -> bool:
    st = status()
    return (pending() and not stuck()) or bool(st and st.get("state") == "running")


def request(sha: str, user: User, by_name: str) -> str:
    """提交更新请求并启动计划任务（只在 Windows 服务器上能用）。返回请求编号，页面用它对上结果。"""
    from . import restore_service

    if os.name != "nt":
        raise RuntimeError("only on the Windows server")
    if busy() or restore_service.busy():
        raise RuntimeError("update or restore already running")
    # 只装 master 上最新的、也就是管理员刚才在页面上看到的那个版本。
    # 不能页面给什么提交号就装什么：别人 fork 里的提交也能从本仓库的地址下载到
    try:
        latest = _latest()["sha"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"cannot reach GitHub: {e}") from e
    if sha != latest:
        raise RuntimeError("newer version available; check again")
    rid = uuid.uuid4().hex
    f = data_dir() / REQUEST
    f.write_text(json.dumps({"id": rid, "sha": sha, "by": by_name, "by_id": user.id,
                             "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True, timeout=30)  # noqa: S603,S607
    if r.returncode != 0:
        f.unlink(missing_ok=True)
        raise RuntimeError("update task not found; run update.ps1 again")
    return rid


def audit_finished(db: Session) -> None:
    """更新做完以后把结果补写进操作记录（只写一次，写完在 update-status.json 里标 audited）。调用方 commit。"""
    st = status()
    if not st or st.get("state") not in ("done", "failed") or st.get("audited"):
        return
    by_id = st.get("by_id")
    if by_id is not None and db.get(User, by_id) is None:
        by_id = None
    audit.log(db, user_id=by_id, action="system_update", entity="setting", entity_id="update", new={
        "sha": st.get("sha"), "ok": st.get("state") == "done", "by": st.get("by"),
        "started": st.get("started"), "finished": st.get("at"), "message": st.get("message")})
    st["audited"] = True
    (data_dir() / STATUS).write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
