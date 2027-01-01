"""飞书里向 MICA 提问（用户 2027-01-01）。默认关。

- 自建应用 + 长连接：服务器主动连飞书，不开任何入站端口。
- 只回私聊。每个飞书账号要先用 MICA 里生成的一次性绑定码绑到自己的账号，之后按这个账号的权限回答。
- 走和网页「AI 问答」同一个接口（权限、限次、发给外部 AI 前的脱敏都一样），记录在问答历史里。
- 发回飞书的回答再脱敏：人名、账号、工号、电话、邮箱、证件号、IP、MAC 换掉；
  用到网络台账或公司级汇总的回答不发到飞书。只查不改：网络改动只能在网页上确认。
"""

import json
import logging
import queue
import re
import secrets
import threading
import time
from collections import deque
from types import SimpleNamespace

import httpx
from fastapi import HTTPException

from . import audit, outbound, secretbox, translation_service
from .db import SessionLocal, begin_sqlite_write
from .models import AppSetting, User
from . import feishu_ws

log = logging.getLogger("feishu.chat")
KEY, BINDS = "feishu_chat", "feishu_chat_binds"
BASE = "https://open.feishu.cn"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_SECONDS = 600
HISTORY_SECONDS = 1800
MAX_TEXT = 1000
MAX_REPLY = 4000
WITHHELD = ("search_network", "network_device", "network_overview", "propose_network_changes", "company_overview")

codes: dict[str, tuple[int, float]] = {}  # 绑定码只在内存里，重启就作废
_tries: dict[str, deque] = {}
_history: dict[str, tuple[float, list]] = {}
status = {"connected": False, "error": None, "last_message": None}

T = {
    "help": ("请先在 MICA「AI 问答」页面点「绑定飞书」，把生成的绑定码发给我，例如：绑定 ABCD2345",
             "U MICA, na strani „AI pitanja”, kliknite „Poveži Feishu” i pošaljite mi kod, npr.: poveži ABCD2345",
             "In MICA open “AI assistant”, click “Link Feishu” and send me the code, e.g.: bind ABCD2345"),
    "bound": ("绑定成功。直接发问题即可；发「解绑」取消绑定。", "Povezano. Pošaljite pitanje; „odveži” prekida vezu.",
              "Linked. Just send your question; “unbind” removes the link."),
    "bad_code": ("绑定码不对或已过期", "Kod nije ispravan ili je istekao", "Wrong or expired code"),
    "unbound": ("已解绑", "Veza je prekinuta", "Unlinked"),
    "private": ("为保护数据，请私聊我提问", "Radi zaštite podataka pišite mi privatno", "To protect data, please message me privately"),
    "text_only": ("现在只能处理文字问题", "Za sada samo tekstualna pitanja", "Text questions only for now"),
    "denied": ("你的账号现在不能用 AI 问答（权限、账号状态或设置），请到 MICA 查看",
               "Vaš nalog trenutno ne može da koristi AI pitanja; proverite u MICA", "Your account can't use the AI assistant now; check in MICA"),
    "busy": ("提问太频繁，请稍后再试", "Previše pitanja, pokušajte kasnije", "Too many questions, try later"),
    "failed": ("这次没能回答，请到 MICA「AI 问答」再试", "Nisam uspeo da odgovorim; probajte u MICA", "Could not answer; try in MICA"),
    "withheld": ("这个问题的回答包含网络台账或公司级汇总，不发到飞书。请到 MICA「AI 问答」的历史记录查看。",
                 "Odgovor sadrži mrežni registar ili zbirne podatke preduzeća i ne šalje se u Feishu. Pogledajte istoriju u MICA.",
                 "This answer contains the network register or company totals and is not sent to Feishu. See the history in MICA."),
    "hidden": ("（完整内容见 MICA「AI 问答」历史记录）", "(ceo odgovor je u istoriji u MICA)", "(full answer is in the MICA history)"),
}
PLACEHOLDER = {"NAME": "［人名］", "NO": "［工号］", "MAIL": "［邮箱］", "TEL": "［电话］", "ID": "［证件号］", "IP": "［IP］",
               "MAC": "［MAC］"}


def t(key: str, lang: str) -> str:
    return T[key][("zh", "sr", "en").index(lang if lang in ("zh", "sr", "en") else "zh")]


def language(text: str, default: str = "zh") -> str:
    if re.search("[\u4e00-\u9fff]", text):
        return "zh"
    if re.search("[čćžšđ]|\\b(poveži|povezi|odveži|odvezi|šta|sta|koliko|danas|kvar)\\b", text, re.I):
        return "sr"
    return default if default in ("sr", "en") else "en"


# ---------------- 设置和绑定 ----------------
def _value(db, key) -> dict:
    row = db.get(AppSetting, key)
    return dict(row.value) if row and isinstance(row.value, dict) else {}


def config(db) -> tuple[str, str] | None:
    """启用且填全了才返回 (app_id, app_secret)。"""
    v = _value(db, KEY)
    secret = secretbox.decrypt(v["secret_enc"]) if v.get("secret_enc") else None
    return (v["app_id"], secret) if v.get("enabled") and v.get("app_id") and secret else None


def settings(db) -> dict:
    v = _value(db, KEY)
    return dict(app_id=v.get("app_id", ""), has_secret=bool(v.get("secret_enc")), enabled=bool(v.get("enabled")))


def save(db, *, app_id: str, secret: str | None, enabled: bool, user_id: int) -> None:
    old = settings(db)
    v = _value(db, KEY) | dict(app_id=app_id, enabled=enabled)
    if secret:
        v["secret_enc"] = secretbox.encrypt(secret)
    if old["app_id"] and old["app_id"] != app_id:
        # 换了应用，飞书账号标识全变了，旧绑定作废
        db.merge(AppSetting(key=BINDS, value={}))
        if not secret:
            v.pop("secret_enc", None)
    db.merge(AppSetting(key=KEY, value=v))
    audit.log(db, user_id=user_id, action="update", entity="setting", entity_id=KEY, old=old,
              new=dict(app_id=app_id, enabled=enabled, secret="changed" if secret else "unchanged"))


def binds(db) -> dict:
    return _value(db, BINDS)


def new_code(user_id: int) -> str:
    now = time.time()
    for code, (uid, until) in list(codes.items()):
        if uid == user_id or until < now:
            del codes[code]
    code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    codes[code] = (user_id, now + CODE_SECONDS)
    return code


def unbind(db, user_id: int, by: int) -> bool:
    old = binds(db)
    new = {k: v for k, v in old.items() if v["user_id"] != user_id}
    if len(new) == len(old):
        return False
    db.merge(AppSetting(key=BINDS, value=new))
    audit.log(db, user_id=by, action="update", entity="user", entity_id=user_id, field="feishu_bind",
              old=True, new=False)
    return True


def _bind(open_id: str, code: str, lang: str) -> str:
    now = time.time()
    tries = _tries.setdefault(open_id, deque(maxlen=5))
    if len(tries) == 5 and now - tries[0] < 600:
        return t("busy", lang)
    got = codes.get(code.upper())
    if not got or got[1] < now:
        tries.append(now)
        return t("bad_code", lang)
    del codes[code.upper()]
    with SessionLocal() as db:
        begin_sqlite_write(db)
        user = db.get(User, got[0])
        if user is None or not user.is_active:
            return t("denied", lang)
        # 一个账号只绑一个飞书账号，一个飞书账号只绑一个账号
        new = {k: v for k, v in binds(db).items() if v["user_id"] != user.id}
        new[open_id] = dict(user_id=user.id, at=int(now))
        db.merge(AppSetting(key=BINDS, value=new))
        audit.log(db, user_id=user.id, action="update", entity="user", entity_id=user.id, field="feishu_bind",
                  old=False, new=True)
        db.commit()
    _history.pop(open_id, None)
    return t("bound", lang)


# ---------------- 回答 ----------------
def scrub(text: str) -> tuple[str, bool]:
    """发回飞书前去掉个人信息和地址。返回 (文字, 是否换过)。设备位号照常保留（和报表推送一样）。"""
    r = outbound.Redactor(*outbound._people(), [])
    masked = r.mask(text)
    return re.sub(r"(NAME|NO|MAIL|TEL|ID|IP|MAC)_X\d{2,}", lambda m: PLACEHOLDER[m[1]], masked), bool(r.real)


def _ask(open_id: str, question: str, lang: str) -> str:
    from . import departments
    from .routers import assistant as api

    with SessionLocal() as db:
        bound = binds(db).get(open_id)
        user = db.get(User, bound["user_id"]) if bound else None
        if user is None:
            return t("help", lang)
        # 和网页登录同样的限制
        if not user.is_active or user.must_change_password or (user.role == "admin" and not user.is_company_admin):
            return t("denied", lang)
        at, turns = _history.get(open_id, (0, []))
        turns = turns if time.time() - at < HISTORY_SECONDS else []
        user.acting_header = None
        try:
            dept = departments.get_dept(SimpleNamespace(headers={}), db, user)
            got = api.ask(api.AskIn(question=question[:MAX_TEXT], lang=lang, history=turns), db=db, user=user,
                          dept=dept)
        except HTTPException as e:
            db.rollback()
            if e.status_code == 409 and turns:  # 权限或单位变了：丢掉上文
                _history.pop(open_id, None)
            return t("busy" if e.status_code == 429 else "denied" if e.status_code in (403, 404, 409) else "failed", lang)
    turns = (turns + [api.Turn(role="user", content=question[:MAX_TEXT]),
                      api.Turn(role="assistant", content=got.answer[:4000], id=got.id)])[-6:]
    _history[open_id] = (time.time(), turns)
    if any(x in WITHHELD for x in got.tools):
        return t("withheld", lang)
    answer, changed = scrub(got.answer)
    if len(answer) > MAX_REPLY:
        answer, changed = answer[:MAX_REPLY] + "…", True
    return answer + ("\n" + t("hidden", lang) if changed else "")


def handle(open_id: str, chat_type: str, kind: str, text: str) -> str:
    """一条消息 → 回复文字。"""
    with SessionLocal() as db:
        bound = binds(db).get(open_id)
        user = db.get(User, bound["user_id"]) if bound else None
        default = user.lang if user else "zh"
    text = re.sub(r"@_user_\d+", "", text).strip()
    lang = language(text, default)
    if chat_type != "p2p":
        return t("private", lang)
    if kind != "text" or not text:
        return t("text_only", lang)
    m = re.fullmatch(r"(?:绑定|bind|poveži|povezi)\s*[:：]?\s*([A-Za-z0-9]{8})", text, re.I)
    if m:
        return _bind(open_id, m[1], lang)
    if text.lower() in ("解绑", "unbind", "odveži", "odvezi"):
        with SessionLocal() as db:
            begin_sqlite_write(db)
            bound = binds(db).get(open_id)
            if bound:
                unbind(db, bound["user_id"], bound["user_id"])
                db.commit()
        _history.pop(open_id, None)
        return t("unbound", lang)
    return _ask(open_id, text, lang)


# ---------------- 和飞书通信 ----------------
def _json(response) -> dict:
    try:
        j = response.json()
    except ValueError:
        j = {}
    if not isinstance(j, dict) or j.get("code") != 0:
        # 上游原文可能带密钥相关内容，只记数字代码
        raise RuntimeError(f"feishu {response.status_code} code={j.get('code') if isinstance(j, dict) else None}")
    return j


def reply(creds: tuple[str, str], message_id: str, text: str) -> None:
    with translation_service.client_factory() as client:
        token = _json(client.post(f"{BASE}/open-apis/auth/v3/tenant_access_token/internal",
                                  json={"app_id": creds[0], "app_secret": creds[1]}, timeout=20))["tenant_access_token"]
        _json(client.post(f"{BASE}/open-apis/im/v1/messages/{message_id}/reply", timeout=20,
                          headers={"Authorization": f"Bearer {token}"},
                          json={"msg_type": "text", "content": json.dumps({"text": text}, ensure_ascii=False)}))


class Inbox:
    """收到的事件：去重、丢掉太旧的重发，排队给一个线程回答。"""

    def __init__(self):
        self.seen = deque(maxlen=500)
        self.queue: queue.Queue = queue.Queue(maxsize=20)

    def put(self, payload: bytes, now: float | None = None) -> bool:
        try:
            body = json.loads(payload)
            if body["header"]["event_type"] != "im.message.receive_v1":
                return False
            event = body["event"]
            message = event["message"]
            if event["sender"].get("sender_type") != "user":
                return False
            item = (event["sender"]["sender_id"]["open_id"], message["chat_type"], message["message_type"],
                    json.loads(message["content"]).get("text", "") if message["message_type"] == "text" else "",
                    message["message_id"])
            old = (now or time.time()) - int(message["create_time"]) / 1000 > 300
        except (KeyError, TypeError, ValueError, AttributeError):
            return False
        if old or item[4] in self.seen or not all(isinstance(x, str) for x in item):
            return False
        self.seen.append(item[4])
        try:
            self.queue.put_nowait(item)
        except queue.Full:
            return False
        status["last_message"] = int(time.time())
        return True

    def work(self, creds: tuple[str, str]) -> None:
        open_id, chat_type, kind, text, message_id = self.queue.get()
        try:
            reply(creds, message_id, handle(open_id, chat_type, kind, text))
        except Exception as e:  # 问题和回答不进日志
            log.warning("飞书问答处理失败：%s", type(e).__name__)


def _endpoint(creds: tuple[str, str]) -> tuple[str, int]:
    with translation_service.client_factory() as client:
        data = _json(client.post(f"{BASE}/callback/ws/endpoint", headers={"locale": "zh"}, timeout=20,
                                 json={"AppID": creds[0], "AppSecret": creds[1]}))["data"]
    url = data["URL"]
    if not url.startswith("wss://"):
        raise RuntimeError("unexpected endpoint")
    return url, int((data.get("ClientConfig") or {}).get("PingInterval") or 120)


def _current():
    with SessionLocal() as db:
        return config(db)


def _listen(creds, inbox: Inbox, stop: threading.Event) -> None:
    """连一次，一直收到断开、停用或改了设置。"""
    from urllib.parse import parse_qs, urlsplit

    from websockets.sync.client import connect

    url, interval = _endpoint(creds)
    service = int(parse_qs(urlsplit(url).query).get("service_id", ["0"])[0])
    parts = feishu_ws.Parts()
    with connect(url, open_timeout=20, max_size=2 ** 20) as ws:
        status.update(connected=True, error=None)
        last_ping = checked = 0.0
        while not stop.is_set():
            now = time.monotonic()
            if now - last_ping >= min(max(interval, 10), 300):
                ws.send(feishu_ws.ping(service))
                last_ping = now
            if now - checked >= 10:
                if _current() != creds:
                    return
                checked = now
            try:
                data = ws.recv(timeout=1)
            except TimeoutError:
                continue
            frame = feishu_ws.decode(data)
            if frame["method"] != feishu_ws.DATA or frame["headers"].get("type") != "event":
                continue
            payload = parts.add(frame)
            if payload is None:
                continue
            ws.send(feishu_ws.ack(frame))
            inbox.put(payload)


_stop = threading.Event()
_threads: list[threading.Thread] = []


def _run(inbox: Inbox) -> None:
    delay = 5
    while not _stop.is_set():
        try:
            creds = _current()
            if creds is None:
                status.update(connected=False, error=None)
                _stop.wait(15)
                continue
            _listen(creds, inbox, _stop)
            delay = 5
        except Exception as e:
            status["error"] = str(e)[:100] if isinstance(e, RuntimeError) else type(e).__name__
            log.warning("飞书长连接断开：%s", status["error"])
            _stop.wait(delay)
            delay = min(delay * 2, 300)
        finally:
            status["connected"] = False


def _answer(inbox: Inbox) -> None:
    while not _stop.is_set():
        try:
            if inbox.queue.empty():
                _stop.wait(.5)
            elif creds := _current():
                inbox.work(creds)
            else:
                inbox.queue.get()
        except Exception as e:  # 数据库一时读不了也不能让回答线程退出
            log.warning("飞书问答线程出错：%s", type(e).__name__)
            _stop.wait(5)


def start() -> None:
    if any(x.is_alive() for x in _threads):
        return
    _stop.clear()
    inbox = Inbox()
    _threads[:] = [threading.Thread(target=f, args=(inbox,), name=f"feishu-chat-{i}", daemon=True)
                   for i, f in enumerate((_run, _answer))]
    for x in _threads:
        x.start()


def stop() -> None:
    _stop.set()
    for x in _threads:
        x.join(timeout=3)
