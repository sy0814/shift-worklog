"""智能分析摘要发飞书群（用户 2027-01-01）。默认一个机器人都没勾，由系统运维人员在机器人里勾选。

只发结论和少量指标：不发人名、复核里的自由文字、测点名、点位号、地址和原始数值清单。
同一班 / 同一天只发一次（发失败记在机器人上，不反复重发）。
"""

import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select

from .. import audit, feishu, outbound
from ..config import get_settings
from ..db import SessionLocal, begin_sqlite_write
from ..models import (AppSetting, Equipment, HealthCase, HealthSetup, Plant, ProcessCircuit, WinccAnomaly, WinccBot)
from . import health, process, store

log = logging.getLogger("wincc.digest")
HOUR, DAY = 3600, 86400
TOPICS = ("analysis_shift", "analysis_daily", "analysis_severe")
KEY = "analysis_push"
DELAY = 3 * HOUR  # 班次结束后这么久再发：MES 的小时矿量晚两小时写入
LANGS = ("zh", "sr", "en")
T = {
    "title_shift": ("MICA · 智能分析班摘要", "MICA · Pregled smene", "MICA · Shift analysis"),
    "title_daily": ("MICA · 智能分析日摘要", "MICA · Dnevni pregled", "MICA · Daily analysis"),
    "title_severe": ("MICA · 设备明显异常，请复核", "MICA · Izraženo odstupanje, proverite", "MICA · Severe deviation, please review"),
    "day": ("白班", "prva smena", "day shift"), "swing": ("中班", "druga smena", "afternoon shift"),
    "night": ("晚班", "noćna smena", "night shift"),
    "health": ("设备健康", "Stanje opreme", "Equipment health"), "process": ("工艺", "Proces", "Process"),
    "pending": ("计算未完成", "proračun nije završen", "calculation not finished"),
    "partial": ("部分项目数据不足，其余未见异常", "deo podataka nedostaje, ostalo bez odstupanja",
                "some items lack data, the rest show no deviation"),
    "normal": ("正常", "normalno", "normal"), "nodata": ("数据不足，无法判断", "nema dovoljno podataka", "not enough data"),
    "cards": ("待复核 {0} 条，已确认未消除 {1} 条", "za pregled {0}, potvrđeno {1}", "to review {0}, confirmed {1}"),
    "quality": ("{0} 个测点最近没有数据", "{0} tačaka bez novih podataka", "{0} points without recent data"),
    "anomaly": ("本时段异常预警记录 {0} 条", "Upozorenja u periodu: {0}", "Anomaly records in period: {0}"),
    "rising": ("连续三天走高", "raste tri dana", "rising three days"),
    "severe": ("明显异常", "izraženo", "severe"), "light": ("异常", "odstupanje", "deviation"),
    "run": ("运行 {0} h", "rad {0} h", "running {0} h"), "ton": ("处理量 {0} t", "količina {0} t", "{0} t"),
    "kwh": ("单耗 {0} kWh/t", "potrošnja {0} kWh/t", "{0} kWh/t"), "p80": ("P80 {0} μm", "P80 {0} μm", "P80 {0} μm"),
    "no_run": ("没有运行数据", "nema podataka o radu", "no running data"),
    "advice": ("有调整建议，请工艺人员到系统里查看", "ima predlog, pogledajte u sistemu", "advice available, see the system"),
    "no_advice": ("暂不能给工艺建议", "predlog još nije moguć", "no advice yet"),
    "circuit": ("磨矿回路", "Krug mlevenja", "Grinding circuit"),
    "where": ("详情和复核：MICA → WinCC 监控 → 智能分析", "Detalji: MICA → WinCC nadzor → Analiza",
              "Details and review: MICA → WinCC monitoring → Analysis"),
    "disclaimer": ("系统只做只读分析，结论需人工确认。", "Samo analiza; potrebna je potvrda čoveka.",
                   "Read-only analysis; a person must confirm."),
}
RULES = {"bearing_temp": ("轴承温度", "temperatura ležaja", "bearing temperature"),
         "bearing_vib": ("轴承振动", "vibracije ležaja", "bearing vibration"),
         "stator_temp": ("定子温度", "temperatura statora", "stator temperature"),
         "motor_temp": ("主电机轴承温度", "temperatura ležaja motora", "motor bearing temperature"),
         "motor_vib": ("主电机振动", "vibracije motora", "motor vibration"),
         "load": ("负载", "opterećenje", "load"), "lub": ("润滑系统", "podmazivanje", "lubrication"),
         "cool": ("冷却系统", "hlađenje", "cooling")}


def t(key, lang, *args):
    return T[key][LANGS.index(lang)].format(*args)


def _at(ts):
    return f"{datetime.fromtimestamp(ts, get_settings().tz):%m-%d %H:%M}"


def _name(e, lang):
    own = getattr(e, f"name_{lang}") or e.name_zh or e.name_en or e.name_sr or ""
    return f"{e.code} {own}".strip()


def periods(now):
    """最近一个可以发的班和天：(班键, 开始, 结束), (日键, 开始, 结束)。时间是 UTC 秒，交接点按当地钟点。"""
    tz, at = get_settings().tz, now - DELAY
    today = datetime.fromtimestamp(at, tz).date()
    ends = [int(datetime(d.year, d.month, d.day, h, tzinfo=tz).timestamp())
            for d in (today - timedelta(days=k) for k in (3, 2, 1, 0)) for h in (7, 15, 23)]
    done = [x for x in ends if x <= at]
    day, shift = process.shift_of(done[-2])
    nights = [x for x in done if datetime.fromtimestamp(x, tz).hour == 23]
    return ((f"{day}/{shift}", done[-2], done[-1]),
            (str(datetime.fromtimestamp(nights[-1], tz).date()), nights[-2], nights[-1]))


def _case_line(db, c, lang):
    device = db.get(Equipment, c.equipment_id)
    top = (c.evidence.get("signals") or [{}])[0]
    spec = health.SLOT.get(top.get("series"))
    detail = ""
    if "dev" in top:
        name = spec["names"][lang] if spec else RULES.get(c.rule, (c.rule,) * 3)[LANGS.index(lang)]
        detail = f"（{name} {top['dev']:+.1f}{' ' + spec['unit'] if spec and spec['unit'] else ''}）"
    rising = f" · {t('rising', lang)}" if c.evidence.get("rising") else ""
    return (f"• {_name(device, lang)}：{RULES.get(c.rule, (c.rule,) * 3)[LANGS.index(lang)]} "
            f"{t('severe' if c.level == 2 else 'light', lang)}{detail} · {_at(c.start)}{rising}")


def _state_of(db, setup, end):
    """按时段结束时的数据逐项看：绑了测点的指标全部能判断才说正常。"""
    from ..routers.wincc_health import _data  # 只在发摘要时用
    data, stable, _, base, _ = _data(db, setup, min(end // HOUR * HOUR - HOUR, health.last_hour()))
    recent = [x for x in stable if end - DAY <= x < end]
    wanted = {(series, keys) for _, _, signals, keys in health.RULES for series, _, _ in signals if series in data.series}
    if not recent or not wanted:
        return "nodata"
    latest, cache = max(recent), {}
    got = [latest in data.series[series] and base.of(series, keys, latest, cache) is not None for series, keys in wanted]
    return "normal" if all(got) else "partial" if any(got) else "nodata"


def _health_lines(db, plant_id, end, lang):
    out = []
    for setup in db.scalars(select(HealthSetup).where(HealthSetup.plant_id == plant_id, HealthSetup.enabled,
                                                      health.ballmill_setup(),
                                                      HealthSetup.paused.is_(False))):
        device = db.get(Equipment, setup.equipment_id)
        cases = db.scalars(select(HealthCase).where(
            HealthCase.equipment_id == setup.equipment_id, HealthCase.plant_id == plant_id, HealthCase.template == "",
            HealthCase.last_seen > end - DAY, HealthCase.start < end,  # 时段结束后才出现的留给下一份
            HealthCase.verdict.in_(("", "real"))).order_by(HealthCase.level.desc(), HealthCase.last_seen.desc())).all()
        ids = sorted({i for ids, _ in health.bound(setup.config).values() for i in ids})
        recent = {r.pid for r in store.history().rows("hour", ids, end - 3 * HOUR, end) if r.n}
        behind = (setup.mark or 0) < end - HOUR  # 没算完：有没有异常卡都要说明
        if cases:
            review = sum(not c.verdict for c in cases)
            out.append(f"{_name(device, lang)}：{t('cards', lang, review, len(cases) - review)}")
            out += [_case_line(db, c, lang) for c in cases[:4]]
            if behind:
                out.append(f"  {t('pending', lang)}")
        else:
            # 没有新数据、基线样本不够都不能说正常
            out.append(f"{_name(device, lang)}：{t('pending' if behind else _state_of(db, setup, end) if recent else 'nodata', lang)}")
        if missing := len(set(ids) - recent):
            out.append(f"  {t('quality', lang, missing)}")
    return out


def _process_lines(db, plant_id, start, end, lang, now):
    out = []
    generic = health.generic_devices().where(HealthSetup.plant_id == plant_id)
    for c in db.scalars(select(ProcessCircuit).where(
            ProcessCircuit.plant_id == plant_id,
            ProcessCircuit.equipment_id.is_(None) | ProcessCircuit.equipment_id.not_in(generic))):
        got = process.analyse(db, c, 30, now)
        mill = db.get(Equipment, c.equipment_id) if c.equipment_id else None
        # 回路名称是手填的文字，不外发
        name = _name(mill, lang) if mill else f"{t('circuit', lang)} {c.id}"
        wanted = {(str(d), shift) for d, shift in (process.shift_of(x) for x in range(start + HOUR, end, 8 * HOUR))}
        rows = [r for r in got["shifts"] if (str(r["date"]), r["shift"]) in wanted]
        run = sum(r.get("run_hours") or 0 for r in rows)
        ton = sum(r.get("ton") or 0 for r in rows)
        parts = [t("run", lang, run)] if run else [t("no_run", lang)]
        if ton:
            parts.append(t("ton", lang, round(ton)))
        # 单耗按总电量 ÷ 总处理量，不能把各班单耗直接平均
        paired = [(r["kwh_t"] * r["kwh_ton"], r["kwh_ton"]) for r in rows if r.get("kwh_t") is not None]
        if paired:
            parts.append(t("kwh", lang, round(sum(e for e, _ in paired) / sum(n for _, n in paired), 2)))
        for key, label, digits in (("p80", "p80", 0),):
            values = [r[key] for r in rows if r.get(key) is not None]
            if values:
                parts.append(t(label, lang, round(sum(values) / len(values), digits or None)))
        out.append(f"{name}：{' · '.join(parts)}")
        out.append("  " + t("advice" if got["advice"]["changes"] else "no_advice", lang))
    return out


def summary(db, plant_id, start, end, lang, now):
    """一个厂一段时间的摘要正文；没有启用任何健康监测和磨矿回路时返回空。"""
    health_lines = _health_lines(db, plant_id, end, lang)
    process_lines = _process_lines(db, plant_id, start, end, lang, now)
    if not health_lines and not process_lines:
        return []
    count = db.scalar(select(func.count()).select_from(WinccAnomaly).where(
        WinccAnomaly.plant_id == plant_id, WinccAnomaly.start < end, WinccAnomaly.end > start))
    out = [f"{_at(start)} – {_at(end)}"]
    if health_lines:
        out += [f"【{t('health', lang)}】", *health_lines]
    if process_lines:
        out += [f"【{t('process', lang)}】", *process_lines]
    if count:
        out.append(t("anomaly", lang, count))
    return out


def _send(bot, title, lines):
    lang = bot.lang
    # 不附链接（服务器地址多半是内网 IP）；设备名称是手填的，发出前整条再过一遍
    scrub = outbound.scrubber()  # 一份消息只查一次人员名单
    body = [scrub(x)[0] for x in (*lines, t("disclaimer", lang), t("where", lang))]
    rows = [[dict(tag="text", text=x)] for x in body]

    def send(config):
        feishu.post_message(*config, title, rows)
    return feishu.deliver(bot.id, bot.config, send)


def _state(db):
    row = db.get(AppSetting, KEY)
    return dict(row.value) if row else {}


def _claim(bot, plant_id, key, value):
    """发送前先记下（独立事务）：同一份只发一次，进程重启也不重发。返回要发的内容，已发过返回 None。"""
    with SessionLocal() as db:
        begin_sqlite_write(db)
        state = _state(db)
        name = f"{bot.id}:{plant_id}:{key}"
        if key == "severe":
            done = state.get(name, [])
            fresh = [x for x in value if x not in done][:20]
            if not fresh:
                return None
            state[name] = (done + fresh)[-2000:]
        else:
            if state.get(name) == value:
                return None
            state[name], fresh = value, value
        db.merge(AppSetting(key=KEY, value=state))
        db.commit()
        return fresh


def _record(bot, plant_id, topic, period, error):
    with SessionLocal() as db:
        begin_sqlite_write(db)
        audit.log(db, user_id=None, entity="wincc_bot" if bot.id else "feishu_webhook", entity_id=bot.id,
                  action="export", field="analysis_push",
                  new=dict(topic=topic, period=period, result="failed" if error else "sent"),
                  extra={"plant_id": plant_id})
        db.commit()


def _behind(db, plant_id, end):
    marks = db.scalars(select(HealthSetup.mark).where(HealthSetup.plant_id == plant_id, HealthSetup.enabled,
                                                      health.ballmill_setup(),
                                                      HealthSetup.paused.is_(False)))
    return any((m or 0) < end - HOUR for m in marks)


def _push(db, plant_id, now):
    shift, day = periods(now)
    for topic, key, period in (("analysis_shift", "shift", shift), ("analysis_daily", "daily", day)):
        for bot in feishu.targets(db, topic, plant_id):
            # 发过就不再算：这个函数每分钟跑一次
            if _state(db).get(f"{bot.id}:{plant_id}:{key}") == period[0]:
                continue
            # 健康计算还没算到时段末（停机后补算）就下一分钟再看；三小时还没算出来也照发
            if now < period[2] + DELAY + 3 * HOUR and _behind(db, plant_id, period[2]):
                continue
            lines = summary(db, plant_id, period[1], period[2], bot.lang, now)
            db.commit()  # 等飞书时不占业务库连接
            if lines and _claim(bot, plant_id, key, period[0]):
                title = t("title_shift", bot.lang)
                if key == "shift":
                    title += f" · {period[0].split('/')[0]} {t(period[0].split('/')[1], bot.lang)}"
                else:
                    title = f"{t('title_daily', bot.lang)} · {period[0]}"
                _record(bot, plant_id, topic, period[0], _send(bot, title, lines))
    bots = feishu.targets(db, "analysis_severe", plant_id)
    if not bots:
        return
    # 先取全部再排除发过的：前面的一直没复核也不能挡住后面的
    severe = select(HealthCase).join(HealthSetup, HealthSetup.equipment_id == HealthCase.equipment_id).where(
        HealthCase.template == "", health.ballmill_setup(), HealthSetup.plant_id == plant_id,
        HealthCase.plant_id == plant_id, HealthSetup.enabled, HealthSetup.paused.is_(False), HealthCase.level == 2,
        HealthCase.verdict == "", HealthCase.last_seen > now - DAY).order_by(HealthCase.id)
    ids = db.scalars(severe.with_only_columns(HealthCase.id)).all()
    db.commit()
    for bot in bots:
        if fresh := _claim(bot, plant_id, "severe", list(ids)):
            # 认领期间可能已换模板或复核，发送前仍按同一条件查。
            lines = [_case_line(db, c, bot.lang) for c in db.scalars(severe.where(HealthCase.id.in_(fresh)))]
            db.commit()
            if not lines:
                continue
            _record(bot, plant_id, "analysis_severe", ",".join(map(str, fresh)),
                    _send(bot, t("title_severe", bot.lang), lines))


def run_due(now=None):
    """接收服务每分钟调一次。没有机器人勾这几项时什么都不算。"""
    now = int(now or time.time())
    try:
        with SessionLocal() as db:
            if not any(set(b.topics) & set(TOPICS) for b in feishu.enabled_bots(db)):
                return
            for plant_id in db.scalars(select(Plant.id).where(Plant.enabled)).all():
                try:
                    _push(db, plant_id, now)
                except Exception:
                    db.rollback()
                    log.error("智能分析摘要发送失败（厂 %s）", plant_id, exc_info=True)
    except Exception:
        log.error("智能分析摘要发送失败", exc_info=True)
