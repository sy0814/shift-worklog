"""发到飞书群：自定义机器人的 Webhook（用户 2026-12-15：「每周报表固定发到我的飞书上」）。

为什么用群机器人：不用在飞书开放平台建应用、不用公司管理员审批。用户自己建一个群（只有自己也行），
群设置 → 群机器人 → 添加「自定义机器人」，把 Webhook 地址（和可选的「签名校验」密钥）填到系统里。
地址和密钥等于密码（谁拿到都能往群里发消息），和 AI 的 API Key 一样加密存库（secretbox）。

只接受飞书 / Lark 官方的机器人地址（https://open.feishu.cn/open-apis/bot/v2/hook/…），
免得被填成内网别的地址、让服务器去访问它。
"""

import base64
import hashlib
import hmac
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import departments, secretbox, translation_service
from .db import SessionLocal, begin_sqlite_write
from .models import AppSetting, WinccBot
from .wincc import store
from .wincc.views import revision

log = logging.getLogger(__name__)
REV = "wincc_bots_rev"
LAST = "feishu_webhook_last"
AI_TOPICS = ("daily", "weekly", "monthly")
TOPICS = (*AI_TOPICS, "wincc_report", "wincc_anomaly", "analysis_shift", "analysis_daily", "analysis_severe")
DEFAULT_TOPICS = (*AI_TOPICS, "wincc_report")  # 异常预警要自己勾，旧的共用机器人不会自动收到
KINDS = ("limit", "offline", "disk")
MAX_BOTS = 10

KEY = "feishu_webhook"
HOSTS = ("open.feishu.cn", "open.larksuite.com")
PATH_PREFIX = "/open-apis/bot/v2/hook/"
TIMEOUT = 20.0
ERRORS = {
    19021: "sign match fail",
    19024: "keywords not found",
    19001: "invalid token",
    19022: "ip not allowed",
}
SHARED_NAMES = {"zh": "共用机器人", "sr": "Zajednički bot", "en": "Shared bot"}


class FeishuError(Exception):
    pass


class _DeliveryError(FeishuError):
    """仅含本地生成的安全提示，不能带上游原文。"""


def bump_revision(db: Session) -> int:
    """锁住并更新共用的版本号，返回更新前的值供调用方核对。"""
    rev = revision(db, REV, lock=True)
    db.merge(AppSetting(key=REV, value=rev + 1))
    return rev


def validate_url(url: str) -> str:
    url = (url or "").strip()
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in HOSTS or parts.port not in (None, 443)
            or not parts.path.startswith(PATH_PREFIX) or len(parts.path) <= len(PATH_PREFIX)
            or parts.username or parts.password):
        raise ValueError("invalid feishu webhook")
    return url


def _options(row: AppSetting | None) -> dict:
    return row.value if row and isinstance(row.value, dict) else {}


def config(db: Session) -> tuple[str | None, str | None]:
    """(Webhook 地址, 签名密钥)；没设置为 (None, None)。改了 SECRET_KEY 解不开也算没设置。"""
    row = db.get(AppSetting, KEY)
    v = _options(row)
    url = secretbox.decrypt(v["url_enc"]) if v.get("url_enc") else None
    secret = secretbox.decrypt(v["secret_enc"]) if v.get("secret_enc") else None
    return url, secret


def set_credentials(row: WinccBot, url: str | None, secret: str | None) -> None:
    if url is not None or row.id is None:
        row.url_enc = secretbox.encrypt(validate_url(url or ""))
    if secret is not None:
        row.secret_enc = secretbox.encrypt(secret.strip()) if secret.strip() else None


def hint(db: Session) -> str | None:
    """页面上显示的提示：只给地址最后 4 位，不给完整地址。"""
    url, _ = config(db)
    return f"…{url[-4:]}" if url else None


def has_secret(db: Session) -> bool:
    return bool(config(db)[1])


def save(db: Session, *, url: str | None, secret: str | None, options: dict | None = None) -> None:
    """url / secret 为 None = 不改；空字符串 = 清掉。清掉地址时密钥一起清掉。"""
    # 清除地址时和 record_result 按同一顺序锁配置、结果，避免二者并发时互相等。
    row = db.get(AppSetting, KEY, with_for_update=True)
    v = _options(row) | (options or {})
    if "plant_id" not in v and url and url.strip():
        v["plant_id"] = departments.legacy_plant(db)
    if url is not None:
        if url.strip():
            v["url_enc"] = secretbox.encrypt(validate_url(url))
        else:
            for key in ("url_enc", "secret_enc", "name", "enabled", "topics", "kinds", "sources", "plant_id", "plant_ids"):
                v.pop(key, None)
            db.execute(delete(AppSetting).where(AppSetting.key == LAST))
    if secret is not None and "url_enc" in v:
        if secret.strip():
            v["secret_enc"] = secretbox.encrypt(secret.strip())
        else:
            v.pop("secret_enc", None)
    if row is None:
        db.add(AppSetting(key=KEY, value=v))
    else:
        row.value = v


def _sign(secret: str, ts: int) -> str:
    # 飞书的签名：以「时间戳 + 换行 + 密钥」为 key 对空字符串做 HmacSHA256，再 Base64
    mac = hmac.new(f"{ts}\n{secret}".encode(), b"", hashlib.sha256).digest()
    return base64.b64encode(mac).decode()


def post_message(url: str, secret: str | None, title: str, lines: list[list[dict]]) -> None:
    """发一条富文本（post）消息。lines = 段落列表，每段是飞书的元素列表（text / a）。失败抛 FeishuError。"""
    body: dict = {"msg_type": "post", "content": {"post": {"zh_cn": {"title": title, "content": lines}}}}
    if secret:
        ts = int(time.time())
        body |= {"timestamp": str(ts), "sign": _sign(secret, ts)}
    try:
        with translation_service.client_factory() as client:
            r = client.post(url, json=body, timeout=TIMEOUT)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise _DeliveryError(f"network: {type(e).__name__}") from None
    try:
        j = r.json()
    except ValueError:
        j = {}
    code = j.get("code", j.get("StatusCode")) if isinstance(j, dict) else None
    if type(code) is not int:
        code = None
    if r.status_code != 200 or code != 0:
        # 上游可能回显完整地址、令牌或签名，只按数字错误码给固定提示。
        reason = ERRORS.get(code, "delivery failed")
        raise _DeliveryError(f"feishu {r.status_code} code={code}: {reason}")


@dataclass
class Bot:
    """发送前取到的快照。解密失败仍保留目标，发送时单独报错。"""

    id: int
    name: str | None
    enabled: bool
    lang: str
    topics: list[str]
    kinds: list[str]
    sources: list[str]
    has_secret: bool
    config: tuple[str, str | None] | None = field(repr=False)
    plant_id: int | None
    plant_ids: list[int]

    def label(self, lang: str) -> str:
        return self.name or SHARED_NAMES[lang]

    def accepts(self, plant_id: int | None, company: bool = False) -> bool:
        if company:
            return self.plant_id is None and plant_id is None
        if plant_id is None:
            return False
        return self.plant_id == plant_id if self.plant_id is not None else plant_id in self.plant_ids


def shared(db: Session, cfg=None) -> Bot | None:
    row = db.get(AppSetting, KEY)
    v = _options(row)
    url, secret = config(db)
    if not url and not v.get("url_enc"):
        return None
    owner = v.get("plant_id")
    if "plant_id" not in v:
        owner = departments.single_plant(db)
        if owner is None:
            return None  # 未经迁移的旧设置不能当成公司机器人
    if cfg is None:
        cfg = store.settings(db)
    has_key = bool(v.get("secret_enc"))
    return Bot(
        0, v.get("name"), v.get("enabled", True), cfg.get("alarm_lang", "zh"),
        v.get("topics", list(DEFAULT_TOPICS) if owner else []), v.get("kinds", list(KINDS) if owner else []) if cfg["alarm_feishu"] else [],
        v.get("sources", []), has_key, (url, secret) if url and (not has_key or secret) else None,
        owner, v.get("plant_ids", []),
    )


def bot(row: WinccBot) -> Bot:
    url = secretbox.decrypt(row.url_enc)
    secret = secretbox.decrypt(row.secret_enc) if row.secret_enc else None
    return Bot(
        row.id, row.name, row.enabled, row.lang, row.topics, row.kinds, row.sources,
        bool(row.secret_enc), (url, secret) if url and (not row.secret_enc or secret) else None,
        row.plant_id, row.plant_ids or [],
    )


def configured_bots(db: Session, cfg=None):
    common = shared(db, cfg)
    if common:
        yield common
    for row in db.scalars(select(WinccBot).order_by(WinccBot.id)):
        yield bot(row)


def enabled_bots(db: Session, cfg=None):
    return (b for b in configured_bots(db, cfg) if b.enabled)


def targets(db: Session, topic: str, plant_id: int | None = None, *, company=False) -> list[Bot]:
    if plant_id is None and not company:
        plant_id = departments.single_plant(db)
    bots = [b for b in enabled_bots(db) if b.accepts(plant_id, company)]
    if topic == "manual":
        # 单厂原先优先发给共用机器人。公司机器人必须另行勾选手动分析。
        local = [b for b in bots if b.plant_id is not None]
        selected = [b for b in local if b.id == 0] or [b for b in local if any(t in AI_TOPICS for t in b.topics)]
        return selected + [b for b in bots if b.plant_id is None and "manual" in b.topics]
    return [b for b in bots if topic in b.topics]


def record_result(bot_id: int, error: str | None) -> None:
    """独立短事务。发送和配置保存都不依赖这次写入。"""
    at = time.time_ns() // 1_000_000
    with SessionLocal.begin() as db:
        if bot_id:
            db.execute(
                update(WinccBot)
                .where(WinccBot.id == bot_id, (WinccBot.last_at.is_(None) | (WinccBot.last_at <= at)))
                .values(last_at=at, last_ok=error is None, last_error=error)
            )
        else:
            begin_sqlite_write(db)
            row = db.get(AppSetting, KEY, with_for_update=True)
            if _options(row).get("url_enc"):
                last = db.get(AppSetting, LAST)
                if not last or last.value["at"] <= at:
                    db.merge(AppSetting(key=LAST, value=dict(at=at, ok=error is None, error=error)))


def _attempt(config: tuple[str, str | None] | None, send: Callable) -> str | None:
    """一次可能拆成多条，整次都成功才记成功。异常原文不能进日志、接口或数据库。"""
    if config is None:
        return "cannot decrypt webhook or secret"
    try:
        send(config)
    except _DeliveryError as exc:
        return str(exc)[:300]
    except Exception:
        return "delivery failed"
    return None


def _record(bot_id: int, error: str | None) -> None:
    try:
        record_result(bot_id, error)
    except Exception:
        log.warning("飞书发送结果保存失败，机器人 %s", bot_id)


def deliver(bot_id: int, config: tuple[str, str | None] | None, send: Callable) -> str | None:
    error = _attempt(config, send)
    _record(bot_id, error)
    return error


def broadcast(bots: list[Bot], send: Callable, lang: str = "zh") -> list[tuple[str, str]]:
    if not bots:
        return []
    if len(bots) == 1:
        b = bots[0]
        error = deliver(b.id, b.config, send)
        return [(b.label(lang), error)] if error else []
    # 只并行等待网络。由调用线程逐个记结果，避免并发使用 SQLite 测试共用的连接。
    errors = {}
    with ThreadPoolExecutor(max_workers=min(len(bots), MAX_BOTS + 1), thread_name_prefix="feishu") as pool:
        pending = {pool.submit(_attempt, b.config, send): b.id for b in bots}
        for future in as_completed(pending):
            bot_id = pending[future]
            errors[bot_id] = future.result()
            _record(bot_id, errors[bot_id])
    return [(b.label(lang), errors[b.id]) for b in bots if errors[b.id]]
