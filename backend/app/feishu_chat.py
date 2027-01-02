"""飞书里向 MICA 提问（用户 2027-01-01）。默认关。

- 自建应用 + 长连接：服务器主动连飞书，不开任何入站端口。
- 长连接用官方 SDK（lark-oapi，启用后才导入）。回消息仍是几条 HTTP 请求。
- 私聊：每个飞书账号用 MICA 里生成的一次性绑定码申请绑定，系统运维人员批准后才能问，之后按这个账号的权限回答。
- 群聊：只理 @ 本机器人的消息；群要运维批准并指定厂；只回程序生成的运行状态和异常数量，不经过 AI。
- 走和网页「AI 问答」同一个接口（权限、限次、脱敏一样），记录在问答历史里。不带上文：撤了权限不能靠追问拿到旧内容。
- AI 用「AI 接口」里配置的模型，外部服务照样脱敏（用户 2027-01-02：飞书问答允许用 DeepSeek）；关掉开关就只用本机 / 内网模型。
- 「现在运行吗」这类问题由程序按实时信号直接回答（`feishu_status.py`）。
- 发回飞书的回答再脱敏：人名、账号、工号、电话、邮箱、证件号、IP、MAC 换掉；
  模型只拿得到 READ_TOOLS 里的查询工具：没有网络台账、公司级汇总和任何改数据的工具。
"""

import asyncio
import json
import logging
import queue
import re
import secrets
import threading
import time
from collections import deque
from functools import partial
from types import SimpleNamespace

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from . import audit, equipment_access, feishu_status, llm_config, outbound, permissions, secretbox, translation_service
from .db import SessionLocal, begin_sqlite_write
from .models import AppSetting, Plant, User

log = logging.getLogger("feishu.chat")
KEY, BINDS, GROUPS = "feishu_chat", "feishu_chat_binds", "feishu_chat_groups"
MAX_PENDING_GROUPS = 20
BASE = "https://open.feishu.cn"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_SECONDS = 600
MAX_TEXT = 1000
MAX_REPLY = 4000
# 飞书里只能用这些只读查询；新加的工具默认不开
READ_TOOLS = frozenset(("monitoring_data", "search_tasks", "equipment_history", "worker_work", "on_duty",
                        "search_documents", "recommend_workers", "search_spares", "past_cases",
                        "get_equipment_live_status"))

codes: dict[str, tuple[int, float]] = {}  # 绑定码只在内存里，重启就作废
_tries: dict[str, deque] = {}
_group_asks: dict[str, deque] = {}
_bot_ids: dict[tuple[str, str], str] = {}
status = {"connected": False, "error": None, "last_message": None}

T = {
    "help": ("请先在 MICA「AI 问答」页面点「绑定飞书」，把生成的绑定码发给我，例如：绑定 ABCD2345",
             "U MICA, na strani „AI pitanja”, kliknite „Poveži Feishu” i pošaljite mi kod, npr.: poveži ABCD2345",
             "In MICA open “AI assistant”, click “Link Feishu” and send me the code, e.g.: bind ABCD2345"),
    "bound": ("已收到绑定申请，等系统运维人员批准后就能提问。发「解绑」可撤销。",
              "Zahtev je primljen; pitanja će biti moguća kad ga administrator odobri. „odveži” ga poništava.",
              "Request received; you can ask once an administrator approves it. “unbind” withdraws it."),
    "pending": ("绑定还没批准，请联系系统运维人员", "Veza još nije odobrena; obratite se administratoru",
                "The link is not approved yet; contact your administrator"),
    "bad_code": ("绑定码不对或已过期", "Kod nije ispravan ili je istekao", "Wrong or expired code"),
    "unbound": ("已解绑", "Veza je prekinuta", "Unlinked"),
    "text_only": ("现在只能处理文字问题", "Za sada samo tekstualna pitanja", "Text questions only for now"),
    "denied": ("你的账号现在不能用 AI 问答（权限、账号状态或设置），请到 MICA 查看",
               "Vaš nalog trenutno ne može da koristi AI pitanja; proverite u MICA", "Your account can't use the AI assistant now; check in MICA"),
    "busy": ("提问太频繁，请稍后再试", "Previše pitanja, pokušajte kasnije", "Too many questions, try later"),
    "failed": ("这次没能回答，请到 MICA「AI 问答」再试", "Nisam uspeo da odgovorim; probajte u MICA", "Could not answer; try in MICA"),
    "local_only": ("飞书问答现在只用本地模型，还没有配置。请到 MICA「AI 问答」提问，或联系系统运维人员。",
                   "Pitanja preko Feishu koriste samo lokalni model, koji još nije podešen. Pitajte u MICA ili se obratite administratoru.",
                   "Feishu questions use a local model only and none is configured. Ask in MICA or contact your administrator."),
    "group_pending": ("这个群还没批准，请系统运维人员到 MICA「系统设置 → 飞书问答」批准",
                      "Ova grupa još nije odobrena; administrator je odobrava u MICA: Podešavanja → Pitanja preko Feishu",
                      "This group is not approved yet; an administrator approves it in MICA: Settings → Questions via Feishu"),
    "group_help": ("群里只回运行状态和异常数量，例如：@机器人 现在哪些设备停了。详细问题请私聊。",
                   "U grupi odgovaram samo o radu opreme i broju upozorenja. Za ostalo pišite privatno.",
                   "In groups I only report running status and anomaly counts. Message me privately for details."),
    "hidden": ("（完整内容见 MICA「AI 问答」历史记录）", "(ceo odgovor je u istoriji u MICA)", "(full answer is in the MICA history)"),
}
def t(key: str, lang: str) -> str:
    return T[key][("zh", "sr", "en").index(lang if lang in ("zh", "sr", "en") else "zh")]


class Data(str):
    """带数据的回答（不是固定提示语）：发送前用 fresh() 再核一次权限。"""
    def __new__(cls, text, fresh):
        x = super().__new__(cls, text)
        x.fresh = fresh
        return x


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
    return dict(app_id=v.get("app_id", ""), has_secret=bool(v.get("secret_enc")), enabled=bool(v.get("enabled")),
                external=bool(v.get("external", not v)))  # 新配置默认开；以前存过、没有这一项的仍是关


def save(db, *, app_id: str, secret: str | None, enabled: bool, user_id: int, external: bool | None = None) -> None:
    old = settings(db)
    external = old["external"] if external is None else external  # 没传 = 不改
    v = _value(db, KEY) | dict(app_id=app_id, enabled=enabled, external=external)
    if secret:
        v["secret_enc"] = secretbox.encrypt(secret)
    if old["app_id"] and old["app_id"] != app_id:
        # 换了应用，飞书账号标识全变了，旧绑定作废
        db.merge(AppSetting(key=BINDS, value={}))
        db.merge(AppSetting(key=GROUPS, value={}))
        if not secret:
            v.pop("secret_enc", None)
    db.merge(AppSetting(key=KEY, value=v))
    audit.log(db, user_id=user_id, action="update", entity="setting", entity_id=KEY, old=old,
              new=dict(app_id=app_id, enabled=enabled, external=external, secret="changed" if secret else "unchanged"))


def binds(db) -> dict:
    return _value(db, BINDS)


def _locked_binds(db, key=BINDS) -> dict:
    """改绑定前锁住这一行（SQLite 由 begin_sqlite_write 保证），免得同时操作互相覆盖。"""
    row = db.scalar(select(AppSetting).where(AppSetting.key == key).with_for_update()
                    .execution_options(populate_existing=True))
    return dict(row.value) if row and isinstance(row.value, dict) else {}


def approve(db, user_id: int, rid: str, by: int) -> bool:
    """rid = 页面上看到的那一次申请；期间重新申请过就不算。"""
    rows = _locked_binds(db)
    for key, v in rows.items():
        if v["user_id"] == user_id and v.get("rid") == rid and not v.get("approved_by"):
            rows[key] = v | dict(approved_by=by, approved_at=int(time.time()))
            db.merge(AppSetting(key=BINDS, value=rows))
            audit.log(db, user_id=by, action="update", entity="user", entity_id=user_id, field="feishu_bind",
                      old="pending", new="approved")
            return True
    return False


def allowed(db, open_id: str, source: tuple[str, str]) -> tuple[User | None, str | None]:
    """(账号, None) 或 (None, 原因)。每次提问和发送前都查一遍。source = 事件里的 (app_id, tenant_key)。"""
    bound = binds(db).get(open_id)
    user = db.get(User, bound["user_id"]) if bound else None
    if user is None or (bound.get("app_id"), bound.get("tenant")) != source:
        return None, "help"
    if not bound.get("approved_by"):
        return None, "pending"
    # 和网页登录同样的限制；功能随时可能被关
    if (config(db) is None or not user.is_active or user.must_change_password
            or (user.role == "admin" and not user.is_company_admin) or not permissions.who(db, user).has("ai.ask")):
        return None, "denied"
    return user, None


def grant(db, user: User) -> str:
    """回答时按什么权限查的数据；发送前不一样了就不发。"""
    w = permissions.who(db, user)
    return json.dumps([user.id, user.role, w.is_company_admin, sorted(w.perms.items()), w.worker_id, w.home_plant,
                       w.dept_id, sorted(w.group or ()), sorted(w.plant_depts),
                       # 有些设备是靠手上没做完的任务才看得到的：任务一结束就算权限变了
                       sorted(db.scalars(equipment_access.ids(w))),
                       next((v.get("rid") for v in binds(db).values() if v["user_id"] == user.id), None)])


def new_code(user_id: int) -> str:
    now = time.time()
    for code, (uid, until) in list(codes.items()):
        if uid == user_id or until < now:
            del codes[code]
    code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    codes[code] = (user_id, now + CODE_SECONDS)
    return code


def unbind(db, user_id: int, by: int) -> bool:
    old = _locked_binds(db)
    new = {k: v for k, v in old.items() if v["user_id"] != user_id}
    if len(new) == len(old):
        return False
    db.merge(AppSetting(key=BINDS, value=new))
    audit.log(db, user_id=by, action="update", entity="user", entity_id=user_id, field="feishu_bind",
              old=True, new=False)
    return True


def _bind(open_id: str, source: tuple[str, str], code: str, lang: str) -> str:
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
        new = {k: v for k, v in _locked_binds(db).items() if v["user_id"] != user.id}
        new[open_id] = dict(user_id=user.id, at=int(now), app_id=source[0], tenant=source[1], rid=secrets.token_hex(8))
        db.merge(AppSetting(key=BINDS, value=new))
        audit.log(db, user_id=user.id, action="update", entity="user", entity_id=user.id, field="feishu_bind",
                  old=False, new="pending")
        db.commit()
    return t("bound", lang)


# ---------------- 群 ----------------
def groups(db) -> dict:
    return _value(db, GROUPS)


def approve_group(db, rid: str, plant_id: int, by: int) -> bool:
    rows = _locked_binds(db, GROUPS)
    for key, v in rows.items():
        if v.get("rid") == rid and not v.get("approved_by"):  # 批准过的要换厂：先移除再申请
            rows[key] = v | dict(approved_by=by, plant_id=plant_id)
            db.merge(AppSetting(key=GROUPS, value=rows))
            audit.log(db, user_id=by, action="update", entity="setting", entity_id=GROUPS,
                      old=dict(group=key[-8:], plant_id=v.get("plant_id")), new=dict(group=key[-8:], plant_id=plant_id))
            return True
    return False


def remove_group(db, rid: str, by: int) -> bool:
    rows = _locked_binds(db, GROUPS)
    for key, v in rows.items():
        if v.get("rid") == rid:
            del rows[key]
            db.merge(AppSetting(key=GROUPS, value=rows))
            audit.log(db, user_id=by, action="update", entity="setting", entity_id=GROUPS,
                      old=dict(group=key[-8:], plant_id=v.get("plant_id")), new=None)
            return True
    return False


def _group(db, chat_id: str, source: tuple[str, str]) -> dict | None:
    """批准过、应用和租户对得上、厂还启用的群。"""
    v = groups(db).get(chat_id)
    if not v or not v.get("approved_by") or (v.get("app_id"), v.get("tenant")) != source or config(db) is None:
        return None
    plant = db.get(Plant, v.get("plant_id"))
    return v if plant is not None and plant.enabled else None


def handle_group(chat_id: str, source: tuple[str, str], kind: str, text: str) -> str | None:
    """群里 @ 机器人的消息。只回程序生成的内容。"""
    now = time.time()
    asked = _group_asks.setdefault(chat_id, deque(maxlen=10))
    if len(asked) == 10 and now - asked[0] < 60:
        return None
    asked.append(now)
    text = re.sub(r"@_(user_\d+|all)", "", text).strip()
    lang = language(text, "zh")
    with SessionLocal() as db:
        v = _group(db, chat_id, source)
        if v is None:
            begin_sqlite_write(db)
            rows = _locked_binds(db, GROUPS)
            if chat_id not in rows:
                if sum(not x.get("approved_by") for x in rows.values()) >= MAX_PENDING_GROUPS:
                    return None
                rows[chat_id] = dict(app_id=source[0], tenant=source[1], at=int(now), rid=secrets.token_hex(8))
                db.merge(AppSetting(key=GROUPS, value=rows))
                db.commit()
            return t("group_pending", lang)
        if kind != "text":
            return t("group_help", lang)
        plant_id = v["plant_id"]
        items = feishu_status.devices(db, plant_id)
        status_only = feishu_status.asks(text)
        named = feishu_status.match(items, text) if text else items
        if named is not None and len(named) < len(items):  # 点名问某几台
            lines = feishu_status.report(db, [(plant_id, named)], lang)
        elif status_only or not text or re.search("摘要|异常|概况|总体|pregled|summary|overview", text, re.I):
            lines = feishu_status.report(db, [(plant_id, items)], lang,
                                         brief=not feishu_status.WHICH_RUN.search(text))
            lines += feishu_status.plant_counts(db, plant_id, lang)
        else:
            return t("group_help", lang)

    def fresh():
        with SessionLocal() as db:
            got = _group(db, chat_id, source)
            return got is not None and got["rid"] == v["rid"] and got["plant_id"] == v["plant_id"]
    return Data(outbound.scrub("\n".join(lines))[0][:MAX_REPLY], fresh)


# ---------------- 回答 ----------------
def _live(db, user: User, dept: int | None, question: str, lang: str) -> str | None:
    """按本人能看的设备和监控权限回答「现在运行吗」；对不上任何设备返回 None（交给 AI）。"""
    from . import app_settings, departments, plant_scope
    from .routers import transfers

    w = permissions.who(db, user)
    # 选厂和核对与 /assistant/ask 一样；不通过的交给它去拒绝
    if w.scope("ai.ask") == "plant" and not w.dept_ok("ai.ask", dept):
        return None
    try:
        plant = departments.page_plant(db, w, None)
        plant_scope.require_enabled(db, [plant])
    except HTTPException:
        return None
    if (dept is not None and app_settings.plant_for(db, dept) != plant) or not transfers.can_view(w, "wincc", plant):
        return None
    items = feishu_status.devices(db, plant, equipment_access.visible(w))
    named = feishu_status.match(items, question) if items else None
    if not named:
        return None
    return "\n".join(feishu_status.report(db, [(plant, named)], lang))


def _ask(open_id: str, source: tuple[str, str], question: str, lang: str) -> str:
    from . import assistant as engine, departments
    from .routers import assistant as api

    with SessionLocal() as db:
        user, why = allowed(db, open_id, source)
        if why:
            return t(why, lang)
        before = grant(db, user)
        user.acting_header = None
        try:
            dept = departments.get_dept(SimpleNamespace(headers={}), db, user)
        except HTTPException:
            return t("denied", lang)
        live = _live(db, user, dept, question, lang) if feishu_status.asks(question) else None
        if live is not None:
            got_answer = live
        else:
            external = settings(db)["external"]
            if not (external or outbound.is_local(llm_config.current().base_url)):
                return t("local_only", lang)
            tools = engine.ALLOWED_TOOLS.set(READ_TOOLS)
            local = engine.LOCAL_ONLY.set(not external)
            try:
                got_answer = api.ask(api.AskIn(question=outbound.cutter()(question, 0, MAX_TEXT), lang=user.lang, history=[]), db=db, user=user,
                                     dept=dept).answer
                got_answer = engine.plain_doc_links(got_answer)
            except HTTPException as e:
                db.rollback()
                return t("busy" if e.status_code == 429 else "denied" if e.status_code in (403, 404, 409)
                         else "failed", lang)
            finally:
                engine.ALLOWED_TOOLS.reset(tools)
                engine.LOCAL_ONLY.reset(local)
    answer, changed = outbound.scrub(got_answer)
    if len(answer) > MAX_REPLY:
        answer, changed = answer[:MAX_REPLY] + "…", True
    if live is None and changed:
        answer += "\n" + t("hidden", lang)

    def fresh():
        with SessionLocal() as db:
            user, why = allowed(db, open_id, source)
            return not why and grant(db, user) == before
    return Data(answer, fresh) if fresh() else t("denied", lang)


def handle(open_id: str, source: tuple[str, str], chat_type: str, kind: str, text: str) -> str | None:
    """一条消息 → 回复文字；None = 不回。"""
    if chat_type != "p2p":
        return None
    with SessionLocal() as db:
        bound = binds(db).get(open_id)
        user = db.get(User, bound["user_id"]) if bound else None
        default = user.lang if user else "zh"
    text = re.sub(r"@_user_\d+", "", text).strip()
    lang = language(text, default)
    if kind != "text" or not text:
        return t("text_only", lang)
    m = re.fullmatch(r"(?:绑定|bind|poveži|povezi)\s*[:：]?\s*([A-Za-z0-9]{8})", text, re.I)
    if m:
        return _bind(open_id, source, m[1], lang)
    if text.lower() in ("解绑", "unbind", "odveži", "odvezi"):
        with SessionLocal() as db:
            begin_sqlite_write(db)
            bound = binds(db).get(open_id)
            if bound:
                unbind(db, bound["user_id"], bound["user_id"])
                db.commit()
        return t("unbound", lang)
    return _ask(open_id, source, text, lang)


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


def _token(client, creds: tuple[str, str]) -> str:
    return _json(client.post(f"{BASE}/open-apis/auth/v3/tenant_access_token/internal",
                             json={"app_id": creds[0], "app_secret": creds[1]}, timeout=20))["tenant_access_token"]


def reply(creds: tuple[str, str], message_id: str, text: str, check=None) -> None:
    """uuid 用原消息号：重试不会发出两条。check 在换到 token 之后、发正文之前再核一次。"""
    with translation_service.client_factory() as client:
        token = _token(client, creds)
        if check and not check():
            return
        _json(client.post(f"{BASE}/open-apis/im/v1/messages/{message_id}/reply", timeout=20,
                          headers={"Authorization": f"Bearer {token}"},
                          json={"msg_type": "text", "content": json.dumps({"text": text}, ensure_ascii=False),
                                "uuid": message_id[-50:]}))


class Inbox:
    """收到的事件：去重、丢掉太旧的重发，排队给一个线程回答。排满时抛 queue.Full（不确认，让飞书重发）。"""

    def __init__(self):
        self.seen = deque(maxlen=500)
        self.queue: queue.Queue = queue.Queue(maxsize=20)

    def put(self, payload: bytes, now: float | None = None) -> bool:
        try:
            body = json.loads(payload)
            source = (body["header"].get("app_id"), body["header"].get("tenant_key"))
            if body["header"]["event_type"] != "im.message.receive_v1":
                return False
            event = body["event"]
            message = event["message"]
            chat_type = message["chat_type"]
            mentions = tuple(m["id"]["open_id"] for m in message.get("mentions") or ())
            # 群里没 @ 任何人的消息不进队列；@ 的是不是本机器人，回答前再核
            if event["sender"].get("sender_type") != "user" or (chat_type != "p2p" and
                                                                (chat_type != "group" or not mentions)):
                return False
            item = (event["sender"]["sender_id"]["open_id"], chat_type, message["message_type"],
                    json.loads(message["content"]).get("text", "") if message["message_type"] == "text" else "",
                    message["message_id"], source, message.get("chat_id", ""), mentions)
            old = (now or time.time()) - int(message["create_time"]) / 1000 > 300
        except (KeyError, TypeError, ValueError, AttributeError):
            return False
        if old or item[4] in self.seen or not all(isinstance(x, str) for x in (*item[:5], *source, item[6])):
            return False
        self.queue.put_nowait(item)
        self.seen.append(item[4])
        status["last_message"] = int(time.time())
        return True

    def work(self, creds: tuple[str, str]) -> None:
        open_id, chat_type, kind, text, message_id, source, chat_id, mentions = self.queue.get()
        try:
            if source[0] != creds[0]:  # 换过应用了
                return
            if chat_type == "p2p":
                answer = handle(open_id, source, chat_type, kind, text)
            elif bot_open_id(creds) in mentions:
                answer = handle_group(chat_id, source, kind, text)
            else:
                return
            if answer is None:
                return
            for attempt in range(3):
                # 每次发送前核对：期间停用、撤权、解绑、关掉功能就不发
                check = None
                if isinstance(answer, Data):
                    def check(answer=answer):
                        return _current() == creds and answer.fresh()
                    if not check():
                        return
                try:
                    return reply(creds, message_id, answer, check)
                except Exception:
                    if attempt == 2:
                        raise
                    _stop.wait(2 * (attempt + 1))
        except Exception as e:  # 问题和回答不进日志
            log.warning("飞书问答处理失败：%s", type(e).__name__)


def bot_open_id(creds: tuple[str, str]) -> str:
    """本机器人自己的 open_id，用来认群里 @ 的是不是它。"""
    if creds not in _bot_ids:
        with translation_service.client_factory() as client:
            token = _token(client, creds)
            got = _json(client.get(f"{BASE}/open-apis/bot/v3/info", timeout=20,
                                   headers={"Authorization": f"Bearer {token}"}))
        _bot_ids[creds] = got["bot"]["open_id"]
    return _bot_ids[creds]


def _current():
    with SessionLocal() as db:
        return config(db)


def handler(inbox: Inbox):
    """官方 SDK 的事件分发。排队满时异常抛给 SDK，它回失败，飞书稍后重发。"""
    import lark_oapi as lark

    def got(data):
        inbox.put(lark.JSON.marshal(data).encode())
    return lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(got).build()


async def _session(creds, inbox: Inbox, stop: threading.Event) -> None:
    import lark_oapi as lark

    # 日志一律关掉：SDK 会记连接票据，调试级还会记消息内容
    client = lark.ws.Client(creds[0], creds[1], event_handler=handler(inbox), log_level=lark.LogLevel.CRITICAL,
                            auto_reconnect=False)  # 重连由我们做，才能随时停用、换应用
    # SDK 只提供一直阻塞、停不下来的 start()，这里用它里面的几步（版本固定在 requirements.txt）
    await client._connect()
    ping = asyncio.create_task(client._ping_loop())
    try:
        status.update(connected=True, error=None)
        checked = time.monotonic()
        while not stop.is_set() and client._conn is not None:
            await asyncio.sleep(1)
            if time.monotonic() - checked >= 10:
                if _current() != creds:
                    return
                checked = time.monotonic()
    finally:
        ping.cancel()
        await client._disconnect()


def _listen(creds, inbox: Inbox, stop: threading.Event) -> None:
    """连一次，一直收到断开、停用或改了设置。"""
    import requests
    from lark_oapi.ws import client as sdk

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    sdk.loop = loop  # SDK 用模块里的这一个事件循环
    # SDK 取连接地址的请求没有超时，飞书一直不响应时会卡住、停用不了；它只用到 requests.post
    sdk.requests = SimpleNamespace(post=partial(requests.post, timeout=20))
    try:
        loop.run_until_complete(_session(creds, inbox, stop))
    finally:
        for task in asyncio.all_tasks(loop):
            task.cancel()
        loop.run_until_complete(asyncio.gather(*asyncio.all_tasks(loop), return_exceptions=True))
        loop.close()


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
            _stop.wait(delay)
        except Exception as e:
            status["connected"] = False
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
