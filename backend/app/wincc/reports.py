"""按工厂班次日期统计，飞书调用放在接收循环之外。"""

import logging
from datetime import timedelta

from sqlalchemy import select, update

from .. import audit, feishu, report_schedule, schedule_service
from ..config import get_settings
from ..db import SessionLocal
from ..models import WinccPoint, WinccReport
from ..shifts import NIGHT
from . import ai
from .store import Summary, expected, history, periods

log = logging.getLogger("wincc")
LANGS = ("zh", "sr", "en")
LABELS = {
    "night": ("夜班", "Noćna smena", "Night shift"),
    "day": ("白班", "Dnevna smena", "Day shift"),
    "middle": ("中班", "Popodnevna smena", "Afternoon shift"),
    "online": ("上线", "Na mreži", "Online"),
    "offline": ("离线", "Van mreže", "Offline"),
    "lo": ("低限", "Donja granica", "Low limit"),
    "hi": ("高限", "Gornja granica", "High limit"),
    "normal": ("恢复正常", "Normalno", "Normal"),
    "disk": ("数据盘可用空间不足 15 GB", "Manje od 15 GB na disku", "Less than 15 GB free"),
    "stats": ("均值 / 最小 / 最大 / 最后", "Prosek / Min / Maks / Poslednja", "Avg / Min / Max / Last"),
    "run": ("运行小时 / 启动次数", "Sati rada / Pokretanja", "Run hours / Starts"),
    "last": ("最后状态", "Poslednje stanje", "Last state"),
    "on": ("开", "Uključeno", "On"),
    "off": ("关", "Isključeno", "Off"),
    "received": ("完整率", "Potpunost", "Completeness"),
}


def period(db, report, now, scheduled=False):
    sched = schedule_service.load_schedule(db)
    if report.kind == "shift":
        day, kind = sched.prev_shift(*sched.shift_at(now))
        start, end = sched.shift_window(day, kind)
        label = f"{day} {LABELS[kind][LANGS.index(report.lang)]}"
    else:
        # 预览最近已结束的班次日，自动任务另看发送时间。
        if not scheduled:
            now = now + timedelta(days=1) if now.time() >= sched.night_start else now
        first, last = report_schedule.due_period(report.kind, report.time if scheduled else "00:00", now)
        start = sched.shift_start(first, NIGHT)
        end = sched.shift_start(last + timedelta(days=1), NIGHT)
        label = str(first) if first == last else f"{first} – {last}"
    tz = get_settings().tz
    return int(start.replace(tzinfo=tz).timestamp()), int(end.replace(tzinfo=tz).timestamp()), label


def _rows(ids, start, end):
    # 完整的小时直接读小时表。管理员设了非整点的班次时，两端读分钟。
    left = min(end, (start + 3599) // 3600 * 3600)
    right = max(left, end // 3600 * 3600)
    for name, a, b, step in (("minute", start, left, 60), ("hour", left, right, 3600), ("minute", right, end, 60)):
        if a < b:
            for r in history().rows(name, ids, a, b):
                yield r, step


def preview(db, report, window=None):
    start, end, label = window or period(db, report, schedule_service.local_now())
    points = {p.id: p for p in db.scalars(select(WinccPoint).where(WinccPoint.id.in_(report.point_ids)))}
    # 保留上一段末秒，统计恰好在交班时启动的设备。
    previous = {r.pid: r.tail for r in history().rows("minute", report.point_ids, start - 60, start)}
    grouped = {pid: Summary(previous.get(pid), start) for pid in points}
    changes = history().period_history()
    totals = {}
    for src in {p.source for p in points.values()}:
        ids = [pid for pid, p in points.items() if p.source == src]
        totals[src] = expected(changes[src], start, end)
        # 在周期变更处拆段，跨变更的小时改读两边的分钟。均值仍按有效样本数加权。
        for a, b, seconds in periods(changes[src], start, end):
            for r, size in _rows(ids, a, b):
                grouped[r.pid].add(r, size, seconds)
    rows = []
    for pid in report.point_ids:
        if pid not in points:
            continue
        p = points[pid]
        stats = grouped[pid]
        avg = stats.avg
        switch = p.kind == "bool"
        rows.append(
            dict(
                point_id=pid,
                kind=p.kind,
                unit=p.unit,
                name=getattr(p, "name_" + report.lang) or p.alias or p.item_id,
                avg=avg,
                min=stats.low,
                max=stats.high,
                last=stats.last,
                run_hours=stats.on_seconds / 3600 if switch and avg is not None else None,
                starts=stats.starts if switch else None,
                completeness=min(1.0, (stats.n + stats.bad) / max(1, totals[p.source])),
            )
        )
    return dict(title=f"{report.name} · {label}", start=start * 1000, end=end * 1000, rows=rows)


def _post(config, title, texts):
    # 长报表按完整行拆分，不能把错误响应或机器人地址写入日志。
    lines, size = [], 0
    for line in texts:
        length = len(line.encode()) + 64
        if lines and size + length > 14000:
            feishu.post_message(*config, title, lines)
            lines, size = [], 0
        lines.append([dict(tag="text", text=line)])
        size += length
    if lines:
        feishu.post_message(*config, title, lines)


def _number(value, digits, lang):
    if value is None:
        return "—"
    formatted = f"{value:,.{digits}f}"
    return formatted.translate(str.maketrans(",.", ".,")) if lang == "sr" else formatted


def _line(row, digits, lang):
    i = LANGS.index(lang)
    if row["kind"] == "bool":
        last = "—" if row["last"] is None else LABELS["on" if row["last"] else "off"][i]
        hours = _number(row["run_hours"], 3, lang)
        starts = _number(row["starts"], 0, lang)
        return f"{row['name']}   {LABELS['run'][i]} {hours} / {starts}   {LABELS['last'][i]} {last}"
    values = " / ".join(_number(row[k], digits, lang) for k in ("avg", "min", "max", "last"))
    received = _number(100 * row["completeness"], 1, lang)
    return f"{row['name']} {row['unit']}   {LABELS['stats'][i]} {values}   {LABELS['received'][i]} {received}%"


def ai_input(db, report, body):
    """本期和上一段同样长的时间一起给 AI，它才说得出变化"""
    start, end = body["start"] // 1000, body["end"] // 1000
    return ai.payload(db, report, body, preview(db, report, (2 * start - end, start, "")))


def send(db, report, user_id, window=None):
    config = feishu.config(db)
    result = "unconfigured"
    end = None
    ai_ok = None
    if config[0]:
        body = preview(db, report, window)
        end = body["end"]
        digits = dict(
            db.execute(select(WinccPoint.id, WinccPoint.decimals).where(WinccPoint.id.in_(report.point_ids))).all()
        )
        texts = [_line(row, digits[row["point_id"]], report.lang) for row in body["rows"]]
        if report.ai:
            content, names = ai_input(db, report, body)
            lang = report.lang
            db.commit()  # 等 AI 时不占着数据库连接
            extra, ai_ok = ai.scheduled(content, names, lang)
            texts += extra
        try:
            _post(config, body["title"], texts)
            result = "sent"
        except feishu.FeishuError:
            result = "failed"
    audit.log(
        db,
        user_id=user_id,
        action="feishu",
        entity="wincc_report",
        entity_id=report.id,
        new=dict(result=result, period=end) | ({} if ai_ok is None else dict(ai=ai_ok)),
    )
    db.commit()
    return result


def run_due(now=None):
    now = now or schedule_service.local_now()
    with SessionLocal() as db:
        enabled = (WinccReport.enabled.is_(True), WinccReport.feishu.is_(True))
        for r in db.scalars(select(WinccReport).where(*enabled)).all():
            try:
                # 最后一分钟在结束后约 10 秒入库。
                window = period(db, r, now - timedelta(seconds=15) if r.kind == "shift" else now, True)
                end = window[1] * 1000
                if r.last_period is not None and r.last_period >= end:
                    continue
                # 发送之前先提交占位。网络超时也可能已经送达，失败后由用户决定是否手动重发。
                claimed = db.execute(
                    update(WinccReport)
                    .where(WinccReport.id == r.id, *enabled, WinccReport.last_period == r.last_period)
                    .values(last_period=end)
                ).rowcount
                if claimed:
                    db.commit()
                    send(db, r, None, window)
            except Exception:
                db.rollback()
                log.error("WinCC 定时报表生成失败")


def notify(events, lang):
    with SessionLocal() as db:
        config = feishu.config(db)
        if not config[0]:
            return
        names = {
            p.id: getattr(p, "name_" + lang) or p.alias or p.item_id
            for p in db.scalars(
                select(WinccPoint).where(WinccPoint.id.in_([e["point_id"] for e in events if e.get("point_id")]))
            )
        }
        texts = []
        for e in events:
            value = str(e["value"]) if "value" in e else ""
            texts.append(
                f"{e['source']} {names.get(e.get('point_id'), '')} {LABELS[e['kind']][LANGS.index(lang)]} {value}"
            )
        try:
            _post(config, "MICA · WinCC", texts)
        except feishu.FeishuError:
            log.warning("WinCC 报警发送失败，请检查飞书配置和网络")
