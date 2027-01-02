"""飞书里的「现在运行吗」和群里的摘要：全由程序生成，不经过 AI。"""

import re
from datetime import datetime

from sqlalchemy import func, select

from .config import get_settings
from .models import Equipment, EquipmentPoint, HealthCase, HealthSetup, WinccAnomaly, WinccPoint
from .wincc import health, live_status, scope
from .wincc.receiver import millis
from .wincc.signals import is_signal

LANGS = ("zh", "sr", "en")
MAX_LINES = 30
# 问的是不是「现在开没开」；提到故障、历史的交给 AI 按记录回答
ASKS = re.compile(r"运行状态|在运行|运行吗|运行没|停机了?吗|停了吗|停没停|开着|开了吗|开没开|现在.{0,20}(运行|停)|"
                  r"\b(is|are)\b.{0,40}\brunning\b|\bstatus\b|\bradi li\b|\bda li\b.{0,40}\brad[ie]\b|\bstanje opreme\b", re.I)
HISTORY = re.compile(r"故障|报警|异常|检修|维修|昨天|最近|历史|上周|小时|kvar|juče|juce|alarm|fault|yesterday|history", re.I)
# 问「哪些在运行」：要把运行的也列出来
WHICH_RUN = re.compile(r"哪[些几].{0,8}(运行|开着)|\bwhich\b.{0,40}\brunning\b|\bkoj[aei]\b.{0,40}\brad[ie]\b", re.I)
FILLER = re.compile(r"现在|目前|当前|是否|有没有|是不是|有哪些|有几台|运行状态|状态|运行|停机|停了|停没停|开着|开机|开了|开没开|没有|吗|呢|么|的|了|在|着|"
                    r"[几一二两三四五六七八九十\d]+台|这些|那些|所有|全部|哪些|哪几个|设备|查一下|看一下|查查|请|帮我|[？?，。！!,.:：]|"
                    r"\b(is|are|the|running|status|now|currently|all|equipment|radi|rade|li|da|sada|trenutno|stanje|opreme)\b",
                    re.I)
T = {
    "title": ("设备运行状态（{0}）", "Stanje rada opreme ({0})", "Equipment running status ({0})"),
    "running": ("运行", "radi", "running"), "stopped": ("停机", "stoji", "stopped"), "unknown": ("未知", "nepoznato", "unknown"),
    "comm": ("通讯中断", "nema veze", "no communication"), "stale": ("数据过期", "zastareli podaci", "data out of date"),
    "bad": ("数据无效", "nevažeći podaci", "invalid data"), "nosignal": ("没有运行信号", "nema signala rada", "no run signal"),
    "fault": ("有故障信号", "signal kvara", "fault signal"),
    "total": ("共 {0} 台：运行 {1}，停机 {2}，未知 {3}", "Ukupno {0}: radi {1}, stoji {2}, nepoznato {3}",
              "{0} in total: running {1}, stopped {2}, unknown {3}"),
    "more": ("另有 {0} 台没列出", "još {0} nije prikazano", "{0} more not listed"),
    "none": ("没有接入运行信号的设备", "Nema opreme sa signalom rada", "No equipment with a run signal"),
    "cards": ("待复核的设备健康异常卡：{0}", "Kartice odstupanja za pregled: {0}", "Health cards awaiting review: {0}"),
    "today": ("今天的异常预警记录：{0}", "Upozorenja danas: {0}", "Anomaly records today: {0}"),
}


def t(key, lang, *args):
    return T[key][LANGS.index(lang if lang in LANGS else "zh")].format(*args)


def asks(text: str) -> bool:
    return bool(ASKS.search(text)) and not HISTORY.search(text)


def devices(db, plant_id: int, *where) -> list[Equipment]:
    """本厂（含公司共用）接了运行信号的设备。"""
    rows = db.execute(select(EquipmentPoint).join(WinccPoint, WinccPoint.id == EquipmentPoint.point_id)
                      .where(WinccPoint.active, scope.source_in(db, plant_id))).scalars().all()
    ids = {x.equipment_id for x in rows if is_signal(x, "run")}
    return list(db.scalars(select(Equipment).where(
        Equipment.id.in_(ids), Equipment.is_active.is_(True), *where,
        (Equipment.plant_id == plant_id) | Equipment.company_shared.is_(True)).order_by(Equipment.code)))


def match(items: list[Equipment], text: str) -> list[Equipment] | None:
    """问的是哪几台：点名编号 / 名称；或去掉问话用词后剩下的词。没说是哪台 = 全部；说了但对不上 = None。"""
    low = text.lower()
    hit = [e for e in items
           if any(x and re.search(rf"(?<![0-9a-z])(?<![0-9a-z][-_./]){re.escape(x.lower())}(?![-_./]?[0-9a-z])", low)
                  for x in (e.code, e.name_zh, e.name_sr, e.name_en))]
    if hit:
        return hit
    term = FILLER.sub("", low).strip()
    if not term:
        return items
    return [e for e in items if any(term in (x or "").lower() for x in (e.code, e.name_zh, e.name_sr, e.name_en))] or None


def _name(e, lang):
    own = getattr(e, f"name_{lang}", "") or e.name_zh or e.name_en or e.name_sr or ""
    return f"{e.code} {own}".strip()


def report(db, groups: list[tuple[int, list[Equipment]]], lang: str, *, brief=False) -> list[str]:
    """groups = [(厂, 设备)]。brief：台数多时只列停机和未知的。"""
    now = millis()
    got = []
    for plant_id, items in groups:
        found = live_status.status(db, plant_id, [e.id for e in items], now)
        got += [(e, found[e.id]) for e in items]
    if not got:
        return [t("none", lang)]
    counts = [sum(s["state"] == x for _, s in got) for x in live_status.STATES]
    listed = [x for x in got if x[1]["state"] != "running" or x[1]["fault"]] if brief and len(got) > 8 else got
    out = [t("title", lang, f"{datetime.fromtimestamp(now / 1000, get_settings().tz):%m-%d %H:%M}")]
    for e, s in listed[:MAX_LINES]:
        line = f"{_name(e, lang)}：{t(s['state'], lang)}"
        if s["reason"]:
            line += f"（{t(s['reason'], lang)}）"
        if s["fault"]:
            line += f" · {t('fault', lang)}"
        out.append(line)
    if len(listed) > MAX_LINES:
        out.append(t("more", lang, len(listed) - MAX_LINES))
    out.append(t("total", lang, len(got), *counts))
    return out


def plant_counts(db, plant_id: int, lang: str) -> list[str]:
    """只给数量：不带人名、任务内容和复核文字。"""
    now = datetime.now(get_settings().tz)
    midnight = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    # 和飞书摘要一样只算球磨机：通用分析模板的设备不进飞书
    cards = db.scalar(select(func.count()).select_from(HealthCase).join(
        HealthSetup, HealthSetup.equipment_id == HealthCase.equipment_id).where(
        HealthCase.plant_id == plant_id, HealthSetup.plant_id == plant_id, HealthCase.template == "",
        health.ballmill_setup(), HealthCase.verdict == ""))
    today = db.scalar(select(func.count()).select_from(WinccAnomaly).where(
        WinccAnomaly.plant_id == plant_id, WinccAnomaly.end > midnight))
    return [t("cards", lang, cards), t("today", lang, today)]
