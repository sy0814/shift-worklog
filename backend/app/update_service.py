"""在线更新（网页「系统设置 → 系统更新」，仅系统管理员），不用到服务器上操作。

和「从备份恢复」一样，真正更新的是 deploy/windows/update.ps1：程序不能一边运行一边替换自己，所以网页把要装的版本写进
data\\update-request.json，再启动计划任务 WorkRecordUpdate（以 SYSTEM 运行 update.ps1 -FromFile）。
脚本下载、准备好以后才停服务，失败会自动退回原来的版本；进度和结果写进 data\\update-status.json。

每装一个新版本在 system_updates 记一行（更新记录，永久保留），网页更新和在服务器上运行脚本都算。

访问 GitHub 只有三种时候，没有定时检查：点「检查更新」、点「开始更新」、更新完后台取一次这次改了什么
（没取到时管理员可以在更新记录里点「重新获取」）。
"""

import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .db import SessionLocal
from .models import AuditLog, SystemUpdate, User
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
log = logging.getLogger(__name__)
_history_lock = threading.Lock()  # 几个管理员同时打开页面时不重复记


def _version(f: Path) -> dict | None:
    try:
        m = re.match(r"^([0-9a-f]{40}) (\S+)", f.read_text(encoding="utf-8"))
    except OSError:
        return None
    return {"sha": m[1], "date": m[2]} if m else None


def current() -> dict | None:
    """现在装的版本 {sha, date}；不是从 GitHub 的 ZIP 装的（例如 git clone）就不知道，返回 None。"""
    return _version(VERSION_FILE)


def _previous_sha() -> str | None:
    """update.ps1 留着的上一个版本（C:\\WorkRecord\\app-previous）。只给第一条更新记录用，以后看上一条记录。"""
    v = _version(VERSION_FILE.parents[2].with_name("app-previous") / "backend" / "app" / "version.txt")
    return v["sha"] if v else None


def _get(path: str) -> httpx.Response:
    return httpx.get(f"{REPO_API}/{path}", timeout=15, follow_redirects=True,
                     headers={"Accept": "application/vnd.github+json", "User-Agent": "workrecord-updater"})


def _latest() -> dict:
    r = _get(f"commits/{BRANCH}")
    r.raise_for_status()
    c = r.json()
    return {"sha": c["sha"], "date": c["commit"]["committer"]["date"]}


def _compare(old: str, new: str) -> tuple[str, list[dict]] | None:
    """两个版本之间改了什么：(状态, 提交列表，新的在前)。GitHub 上没有其中一个版本返回 None。"""
    r = _get(f"compare/{old}...{new}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    cmp = r.json()
    return cmp["status"], [
        {"title": c["commit"]["message"].split("\n")[0], "date": c["commit"]["committer"]["date"]}
        for c in reversed(cmp["commits"]) if len(c["parents"]) < 2]  # 合并提交没有内容，不列


def check() -> dict:
    """问 GitHub 最新版本：{latest, newer, commits（这次会更新的内容，新的在前）}。连不上抛 RuntimeError。"""
    try:
        latest = _latest()
        cur = current()
        if cur and cur["sha"] == latest["sha"]:
            return {"latest": latest, "newer": False, "commits": []}
        if not cur:
            return {"latest": latest, "newer": True, "commits": []}
        cmp = _compare(cur["sha"], latest["sha"])
        if cmp is None:  # GitHub 上没有现在这个版本：列不出改了什么，照样可以更新
            return {"latest": latest, "newer": True, "commits": []}
        return {"latest": latest, "newer": cmp[0] in ("ahead", "diverged"), "commits": cmp[1][:MAX_COMMITS]}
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


# ---------------- 更新记录 ----------------
def _last(db: Session) -> SystemUpdate | None:
    return db.scalar(select(SystemUpdate).order_by(SystemUpdate.id.desc()).limit(1))


def _add(db: Session, sha: str, *, at: str | None = None, by: str | None = None) -> None:
    """记一个装好的版本；和上一条是同一个版本就不记。at 是 update.ps1 写的服务器本地时间。"""
    last = _last(db)
    if last and last.sha == sha:
        return
    row = SystemUpdate(sha=sha, from_sha=last.sha if last else None, by_name=(by or "")[:100] or None)
    cur = current()
    if cur and cur["sha"] == sha:
        row.version_date = cur["date"]
        if last is None and (prev := _previous_sha()) != sha:
            row.from_sha = prev
    if at:
        try:
            row.installed_at = datetime.strptime(at, "%Y-%m-%d %H:%M:%S").astimezone(timezone.utc)
        except ValueError:
            pass  # 认不出就用现在的时间
    db.add(row)
    db.flush()


def _backfill(db: Session) -> None:
    """有这张表以前在网页上做过的更新，从操作记录补进来。"""
    for v in db.scalars(select(AuditLog.new_value).where(AuditLog.action == "system_update").order_by(AuditLog.id)):
        try:
            d = json.loads(v or "")
        except ValueError:
            continue
        if d.get("ok") and d.get("sha"):
            _add(db, d["sha"], at=d.get("finished"), by=d.get("by"))


def sync_history(db: Session) -> None:
    """把更新结果补进操作记录，新装的版本记进更新记录，再到后台取更新内容。启动时和管理员打开页面时调用。自己 commit。"""
    with _history_lock:
        before = _last(db)
        if before is None:
            _backfill(db)
        st = status()
        done = bool(st and st.get("state") == "done" and st.get("sha"))
        if done and not st.get("audited"):
            _add(db, st["sha"], at=st.get("at"), by=st.get("by"))
        audit_finished(db)
        cur = current()
        # 正在更新时先不记：新版本可能起不来、自动退回
        if cur and not (st and st.get("state") == "running"):
            _add(db, cur["sha"])
        last = _last(db)
        added = last is not None and (before is None or last.id != before.id)
        db.commit()
    if added:
        threading.Thread(target=_fetch_missing, name="update-notes", daemon=True).start()


def fetch_commits(db: Session, row: SystemUpdate) -> None:
    """从 GitHub 取这次更新改了什么，存库。连不上抛 RuntimeError。"""
    if row.from_sha is None:
        return
    try:
        cmp = _compare(row.from_sha, row.sha)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"cannot reach GitHub: {e}") from e
    row.commits = cmp[1] if cmp else []
    db.commit()


def _fetch_missing() -> None:
    try:
        with SessionLocal() as db:
            for row in db.scalars(select(SystemUpdate).where(
                    SystemUpdate.commits.is_(None), SystemUpdate.from_sha.is_not(None)).order_by(SystemUpdate.id.desc())).all():
                fetch_commits(db, row)
    except Exception as e:  # noqa: BLE001  取不到不影响使用，页面上可以重新获取
        log.warning("没有取到更新内容：%s", e)
