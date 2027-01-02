"""按工厂班次日期统计，飞书调用放在接收循环之外。"""

import logging
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from types import SimpleNamespace

from sqlalchemy import select, update

from .. import audit, departments, feishu, report_schedule, schedule_service
from ..config import get_settings
from ..db import SessionLocal
from ..models import Plant, WinccPoint, WinccReport, WinccScreen, WinccSource
from ..shifts import NIGHT
from . import ai, scope
from .screens import labelled_shapes, point_ids, real_point, waiting
from .store import Summary, expected, history, periods

log = logging.getLogger("wincc")
LANGS = ("zh", "sr", "en")
MIN_VALID_PERCENT = 80  # 暂定，待工艺确认
CAUSES = {
    "receiver": ("接收服务中断", "Prekid rada servisa za prijem", "Receiver service interrupted"),
    "stop": ("采集服务停止", "Servis kolektora je zaustavljen", "Collector service stopped"),
    "shutdown": ("采集电脑关机或重启", "Računar je ugašen ili ponovo pokrenut", "Collector PC shut down or restarted"),
    "power": ("采集电脑异常重启", "Neočekivano ponovno pokretanje računara", "Unexpected collector PC restart"),
    "crash": ("采集服务异常退出", "Neočekivan prekid rada servisa kolektora", "Collector service crashed"),
    "worker": ("采集子进程退出或卡住", "Proces za čitanje je stao ili se zaglavio", "Reading process stopped or froze"),
    "sleep": ("采集电脑睡眠或卡住", "Računar je bio u mirovanju ili blokiran", "Collector PC was asleep or frozen"),
    "local_net": ("采集电脑发送失败", "Računar nije mogao da pošalje podatke", "Collector PC failed to send data"),
    "network": ("网络传输中断", "Prekid prenosa preko mreže", "Network interruption"),
}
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
    "hour_points": ("测点：本小时平均（最小～最大，最后）", "Tačke: prosek za sat (min–maks, poslednja)", "Points: hourly average (min–max, last)"),
    "last_short": ("最后", "poslednja", "last"),
    "word": ("状态字", "Statusna reč", "Status word"),
    "fault_bit": ("故障", "kvar", "fault"),
    "back_bit": ("反转", "obrnut smer", "reverse"),
    "now_on": ("当前动作：", "Trenutno aktivno: ", "Active now: "),
    "both_ends": ("开、关同时到位，信号不对：", "Oba kraja odjednom, pogrešan signal: ", "Open and closed at once, wrong signal: "),
    "none_on": ("当前没有动作的信号", "Nema aktivnih signala", "No signal active now"),
    "run_min": ("运行 {n} 分钟", "rad {n} min", "ran {n} min"),
    "start_n": ("启动 {n} 次", "pokretanja: {n}", "starts: {n}"),
    "on": ("开", "Uključeno", "On"),
    "off": ("关", "Isključeno", "Off"),
    "arrival": ("到达率", "Procenat primljenih uzoraka", "Sample arrival rate"),
    "valid": ("有效数据率", "Procenat važećih uzoraka", "Valid data rate"),
    "missing": ("缺测", "Nedostaju uzorci", "Missing samples"),
    "bad": ("质量异常", "Loš kvalitet podataka", "Bad data quality"),
    "none": ("无应收样本", "Nema očekivanih uzoraka", "No expected samples"),
    "insufficient": (
        "数据不足，暂不判断",
        "Nedovoljno podataka, procena je odložena",
        "Insufficient data, assessment deferred",
    ),
    "skipped": (
        "AI 总结因数据不足跳过 {n} 个测点",
        "AI rezime — broj preskočenih tačaka zbog nedovoljno podataka: {n}",
        "AI summary — points skipped due to insufficient data: {n}",
    ),
}


def _epoch(local):
    return int(local.replace(tzinfo=get_settings().tz).timestamp())


def period(db, report, now, scheduled=False):
    pid = getattr(report, "plant_id", None) or departments.legacy_plant(db)
    sched = schedule_service.load_schedule(db).for_plant(pid)
    if report.kind == "hourly":
        # 本班开始到最近一个满的小时；刚交班、本班还没满一小时就是整个上一班
        # 定时发送看 5 分钟前（等 MES 把上一小时写进来），班次也按这个时刻定。
        # 在时间戳上减：本地时间做减法会丢掉夏令时回拨的“第二个 2 点”
        at = _epoch(now) - (WRITE_WAIT if scheduled else 0)
        day, kind = sched.shift_at(datetime.fromtimestamp(at, get_settings().tz).replace(tzinfo=None))
        start = _epoch(sched.shift_start(day, kind))
        full = (at - start) // 3600
        if full >= 1:
            end = start + full * 3600
        else:
            day, kind = sched.prev_shift(day, kind)
            start, end = map(_epoch, sched.shift_window(day, kind))
        return start, end, f"{day} {LABELS[kind][LANGS.index(report.lang)]}"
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


def _quality(total, good, bad):
    received = good + bad
    missing = max(0, total - received)
    status = "none" if not total else "ok"
    if total and (missing or bad):
        status = "mixed" if missing and bad else "missing" if missing else "bad"
    arrival = min(1.0, received / total) if total else None
    return dict(
        expected_count=total,
        received_count=received,
        valid_count=good,
        bad_count=bad,
        missing_count=missing,
        completeness=arrival or 0.0,
        arrival_rate=arrival,
        valid_rate=min(1.0, good / total) if total else None,
        analysis_allowed=total > 0 and good * 100 >= total * MIN_VALID_PERCENT,
        quality_status=status,
    )


def screen_names(db, pid, lang, screens=None):
    """测点没起名时，从画面和数据面板上认：它在哪台设备、哪一行用过就叫什么；按位看的状态字记下每一位。
    只用画面上写着的字，认不出就不认。返回 ({点: 名}, {状态字点: [(位, 取反, 叫什么)]})"""
    query = select(WinccScreen) if screens is None else screens
    if pid is not None:
        query = query.where(WinccScreen.plant_id == pid)
    order, i = (lang, *LANGS), LANGS.index(lang)

    def text(o):
        return next((t for t in (str(o.get("label_" + x) or "").strip() for x in order) if t), "")

    by_var, by_value, by_signal, bits, valued = {}, {}, {}, {}, set()
    for screen in db.scalars(query.order_by(WinccScreen.sort, WinccScreen.id)):
        data = getattr(screen, "data", None) or {}
        for o, variables, row_head, col_head in labelled_shapes(data):
            own = "" if o.get("type") == "text" else text(o)
            for var in variables:
                point = var.get("point")
                if real_point(point) and isinstance(var.get("bit"), int):  # 状态环按位看的状态字，不算均值
                    entry = (var["bit"], bool(var.get("inv")), " ".join(filter(None, (own, text(var)))) or f"bit {var['bit']}")
                    if isinstance(var.get("shut"), int):  # 还接了关到位：两位都到 = 信号不对
                        entry += (var["shut"], bool(var.get("shutInv")))
                    if entry not in bits.setdefault(point, []):
                        bits[point].append(entry)
                elif real_point(point) and text(var):
                    by_var.setdefault(point, " ".join(filter(None, (own, text(var)))))
                    valued.add(point)
            bind = o.get("bind") or {}
            point = bind.get("value")
            if real_point(point):
                valued.add(point)
                label = own
                if not label and row_head:
                    head, column = text(row_head), text(col_head or {})
                    label = " ".join(filter(None, (head, column))) if head else ""
                if label:
                    by_value.setdefault(point, label)
            for key, invert in (("run", "inv"), ("fault", "invF"), ("back", "invB")):
                point = bind.get(key)
                if not real_point(point):
                    continue
                suffix = LABELS[key + "_bit"][i] if key != "run" else ""
                bit = bind.get(key + "Bit")
                if isinstance(bit, int):
                    name = " ".join(filter(None, (own or f"bit {bit}", suffix)))
                    entry = (bit, bool(bind.get(invert)), name)
                    if entry not in bits.setdefault(point, []):
                        bits[point].append(entry)
                elif own:
                    by_signal.setdefault(point, " ".join(filter(None, (own, suffix))))
    names = {**by_signal, **by_value, **by_var}
    words = {p: sorted(v) for p, v in bits.items() if p not in valued}
    for point in words:
        names.setdefault(point, LABELS["word"][i])
    return names, words


def _word_text(row, lang):
    i = LANGS.index(lang)
    if row["last"] is None:
        return "—"
    word = int(row["last"])

    def active(bit, invert):
        return bool(word >> bit & 1) != invert

    on, wrong = {}, {}  # 开、关同时到位的单列，不算在动作
    for bit, invert, name, *shut in row["bits"]:
        if active(bit, invert):
            (wrong if shut and active(*shut) else on)[name] = None
    comma, stop = ("、", "；") if lang == "zh" else (", ", "; ")
    parts = [LABELS[k][i] + comma.join(names) for k, names in (("now_on", on), ("both_ends", wrong)) if names]
    return stop.join(parts) or LABELS["none_on"][i]


def preview(db, report, window=None, screens=None):
    window = window or period(db, report, schedule_service.local_now())
    if getattr(report, "kind", None) != "hourly":
        return _stats(db, report, window, screens)
    start, end, label = window
    lines = _hourly(db, report, start, end, screens)
    # 皮带面板之外选的测点：刚过去这一小时的统计。本人看不见的面板，它的重量点也不在这里露出来
    belt_points = {weight for _, slots in _chosen(db, report) for weight, _ in slots.values()}
    plain = [p for p in report.point_ids if p not in belt_points]
    if plain:
        extra = _hourly_points(db, report, plain, end, screens)
        lines += ([" "] if lines and extra else []) + extra
    return dict(title=f"{report.name} · {label}", start=start * 1000, end=end * 1000, rows=[], lines=lines)


# 每小时报表直接用 MES 已经采集的小时累计量（用户 2026-12-31）：数据面板里行名是“7-8时…”的表，
# 左边第一个读数 = 这一小时的重量，第二个 = 累计读数。
SLOT = re.compile(r"^\s*(\d{1,2})\s*[-–—~]\s*(\d{1,2})")
BELT = re.compile(r"(\d+)\s*(?:号|#)\s*(?:皮带|belt|traka)", re.I)
WRITE_WAIT = 15  # 整点后等最后一分钟入库；之后每分钟看一次，MES 一写进来就发
GIVE_UP = 3300  # 最后一小时一直没写进来：到下一个整点前 5 分钟照发，缺的写“—”


def belts(screens, points=None):
    """[(画面, {几点开始: (重量点, 累计点或 None)})]，只要有这种行的数据面板。"""
    found = []
    for screen in screens:
        items = (screen.data or {}).get("items") or []
        if not (screen.data or {}).get("panel"):
            continue
        slots, rows = {}, []
        # 旧画面里坐标可能是数组或对象，这种格子当作不在表里
        items = [i for i in items if not any(isinstance(i.get(k), (list, dict)) for k in ("g", "row", "col"))]
        for head in items:
            if head.get("type") != "text" or head.get("col") != 0:
                continue
            match = next(filter(None, (SLOT.match(str(head.get("label_" + x) or "")) for x in LANGS)), None)
            if not match or int(match[1]) > 23:
                continue
            rows.append((int(match[1]), head.get("g"), head.get("row")))
        cells = {}
        for i in items:
            if i.get("type") == "value":
                cells.setdefault((i.get("g"), i.get("row")), {}).setdefault(i.get("col") or 0, i)
        for hour, group, row in rows:
            # 第一列是重量、第二列是累计，按整组的列定位。空格、还没接上、计算测点都不能让累计顶到重量的位置。
            columns = sorted({c for _, g, r in rows if g == group for c in cells.get((g, r), ())})[:2]
            ids = []
            for col in columns:
                cell = cells.get((group, row), {}).get(col) or {}
                point = (cell.get("bind") or {}).get("value")
                pending = (cell.get("wait") or {}).get("value")
                if point is None and pending:  # 画面读取时会自动接上，这里同样认
                    point = (points or {}).get(tuple(pending))
                ids.append(point if real_point(point) else None)
            if ids and ids[0] is not None:
                slots[hour] = (ids[0], ids[1] if len(ids) > 1 else None)
        if slots:
            found.append((screen, slots))
    return found


def plant_belts(db, pid, screens=None):
    query = select(WinccScreen) if screens is None else screens
    if pid is not None:
        query = query.where(WinccScreen.plant_id == pid)
    rows = list(db.scalars(query.order_by(WinccScreen.sort, WinccScreen.id)))
    panels = belts(rows, point_ids(db, pid) if pid is not None and any(waiting(r.data or {}) for r in rows) else None)
    if not panels or pid is None or departments.single_plant(db) == pid:
        return panels
    # 第二个读数（累计点）不在报表选点里，也必须属于本厂。
    ids = set(db.scalars(scope.point_ids(db, pid)))
    return [(s, slots) for s, slots in panels
            if all(p in ids for pair in slots.values() for p in pair if p is not None)]


def _chosen(db, report, screens=None):
    """报表里选的皮带面板，按选的先后。面板的重量点全部在报表里才算选了它；同样的一组点只出一次。"""
    order = {pid: n for n, pid in enumerate(report.point_ids)}
    picked = {}
    for screen, slots in plant_belts(db, getattr(report, "plant_id", None), screens):
        weights = frozenset(weight for weight, _ in slots.values())
        if weights <= order.keys():
            picked.setdefault(weights, (min(order[w] for w in weights), screen, slots))
    return [(screen, slots) for _, screen, slots in sorted(picked.values(), key=lambda x: x[0])]


def belt_name(screen, lang):
    names = [getattr(screen, "name_" + x) or "" for x in (lang, *LANGS)]
    number = next(filter(None, map(BELT.search, names)), None)
    return f"{number[1]}# Belt" if number else next(filter(None, names), f"#{screen.id}")


def _read_at(end):
    """读哪个时刻的值：最晚到这一小时结束后 55 分钟。"""
    return min(int(time.time()) - WRITE_WAIT, end + GIVE_UP)  # 减 15 秒：上一分钟已入库


def _latest(ids, at):
    """各点在 at 时刻之前最后一个整分钟的值和它前一分钟的值；断线、坏质量、缺这一分钟 = None。"""
    values = {}
    if ids:
        for r in sorted(history().rows("minute", ids, at - 180, at), key=lambda r: r._mapping["t"]):
            t = r._mapping["t"]
            if t + 60 > at:  # 还没走完的一分钟不看
                continue
            value, _, last = values.get(r.pid, (None, None, None))
            values[r.pid] = (r.last if r.n else None, value if last == t - 60 else None, t)
    newest = at // 60 * 60 - 60  # 必须是刚走完的那一分钟，缺了就不拿更早的顶替
    return {pid: v[:2] for pid, v in values.items() if v[2] == newest}


def _slot_value(ids, pair, end):
    """end 结束的那一小时的重量。面板上的数保留一天，所以要和这一小时结束前比，
    连续两分钟稳定、累计不是 0、重量变过了才算 MES 已经写进来，否则 None。
    只有累计变了、重量没变（可能重量还没写到，也可能和昨天一样）：等到最晚时刻才认。"""
    weight, total = pair or (None, None)
    if weight is None:
        return None
    at = _read_at(end)
    before, now = _latest(ids, end - 120), _latest(ids, at)
    keys = [p for p in pair if p is not None]
    old = [before.get(p, (None,))[0] for p in keys]
    new, prior = ([now.get(p, (None, None))[i] for p in keys] for i in (0, 1))
    if None in old or None in new or new != prior or new == old or (total is not None and not new[-1]):
        return None
    if new[0] == old[0] and at < end + GIVE_UP:
        return None
    return new[0]


def _hours(start, end):
    tz = get_settings().tz
    return [datetime.fromtimestamp(a, tz).hour for a in range(start, end, 3600)]


def pending(db, report, window):
    """最后一个小时还有皮带没写进来。"""
    chosen = _chosen(db, report)
    ids = [p for _, slots in chosen for pair in slots.values() for p in pair if p is not None]
    last = _hours(window[0], window[1])[-1]
    return any(last in slots and _slot_value(ids, slots[last], window[1]) is None for _, slots in chosen)


def _hourly(db, report, start, end, screens=None):
    chosen = _chosen(db, report, screens)
    ids = [p for _, slots in chosen for pair in slots.values() for p in pair if p is not None]
    lines = []
    for screen, slots in chosen:
        lines += [" "] if lines else []
        lines.append(f"Capacity: {belt_name(screen, report.lang)}")
        got = []
        for a, hour in zip(range(start, end, 3600), _hours(start, end)):
            value = _slot_value(ids, slots.get(hour), a + 3600)
            if value is not None:
                got.append(value)
            text = "—" if value is None else f"{_number(value, 0, report.lang)} t/h"
            lines.append(f"{hour:02d}-{hour + 1:02d}h: {text}")
        average = f"{_number(sum(got) / len(got), 0, report.lang)} t/h" if got else "—"
        lines += [" ", f"Average: {average}"]
    return lines


def _hourly_points(db, report, ids, end, screens=None):
    """每小时报表里的普通测点：一个点一行，手机上好读。"""
    one = SimpleNamespace(point_ids=ids, lang=report.lang, name=report.name, plant_id=getattr(report, "plant_id", None))
    rows = _stats(db, one, (end - 3600, end, ""), screens)["rows"]
    if not rows:
        return []
    digits = dict(db.execute(select(WinccPoint.id, WinccPoint.decimals).where(WinccPoint.id.in_(ids))).all())
    i, hour = LANGS.index(report.lang), datetime.fromtimestamp(end - 3600, get_settings().tz).hour
    return [f"{hour:02d}-{hour + 1:02d}h · {LABELS['hour_points'][i]}",
            *(_hour_line(row, digits[row["point_id"]], report.lang) for row in rows)]


def _hour_line(row, digits, lang):
    i = LANGS.index(lang)
    if row.get("bits"):
        text = _word_text(row, lang)
    elif row["kind"] == "bool":
        text = "—" if row["last"] is None else LABELS["on" if row["last"] else "off"][i]
        if row["run_hours"] is not None:
            text += " · " + LABELS["run_min"][i].format(n=_number(row["run_hours"] * 60, 0, lang))
        if row["starts"]:
            text += " · " + LABELS["start_n"][i].format(n=row["starts"])
    elif row["avg"] is None:
        text = "—"
    else:
        avg, low, high, last = (_number(row[k], digits, lang) for k in ("avg", "min", "max", "last"))
        unit = f" {row['unit']}" if row["unit"] else ""
        text = f"{avg}{unit} ({low} ~ {high}, {LABELS['last_short'][i]} {last})"
    if not row["analysis_allowed"]:
        text += " · " + LABELS["insufficient"][i]
    return f"{row['name']}: {text}"


def _stats(db, report, window, screens=None):
    start, end, label = window
    query = select(WinccPoint).where(WinccPoint.active, WinccPoint.id.in_(report.point_ids))
    if pid := getattr(report, "plant_id", None):
        query = query.where(scope.source_in(db, pid))
    points = {p.id: p for p in db.scalars(query)}
    # 保留上一段末秒，统计恰好在交班时启动的设备。
    previous = {r.pid: r.tail for r in history().rows("minute", points, start - 60, start)}
    grouped = {pid: Summary(previous.get(pid), start) for pid in points}
    changes = history().period_history()
    totals = {}
    for src in {p.source for p in points.values()}:
        ids = [pid for pid, p in points.items() if p.source == src]
        totals[src] = expected(changes[src], start, end)
        # 在周期变更处拆段，跨变更的小时改读两边的分钟。均值仍按有效样本数加权。
        for a, b, seconds in periods(changes[src], start, end):
            if seconds > 1 and (a, seconds) in changes[src]:
                # 变更恰在整点时也单独核对第一分钟。分钟已过期则继续使用小时表。
                if minutes := history().changed_minute(ids, a, seconds):
                    for r in minutes:
                        grouped[r.pid].add(a, r, 60, seconds)
                    a += 60
            for r, size in _rows(ids, a, b):
                grouped[r.pid].add(r._mapping["t"], r, size, seconds)
    rows = []
    found, words = screen_names(db, getattr(report, "plant_id", None), report.lang, screens) if points else ({}, {})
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
                name=(getattr(p, "name_" + report.lang) or p.alias or (words[pid][0][2] if switch and pid in words else found.get(pid))
                      or next(filter(None, (getattr(p, "name_" + x, "") for x in LANGS)), "") or p.item_id),
                **({"bits": words[pid]} if pid in words and not switch else {}),  # 开关量没有位，和画面一样
                avg=avg,
                min=stats.low,
                max=stats.high,
                last=stats.last,
                run_hours=stats.on_seconds / 3600 if switch and avg is not None else None,
                starts=stats.starts if switch and stats.n else None,
                **_quality(totals[p.source], stats.n, stats.bad),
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
    if row.get("bits"):
        line = f"{row['name']}   {_word_text(row, lang)}"
    elif row["kind"] == "bool":
        last = "—" if row["last"] is None else LABELS["on" if row["last"] else "off"][i]
        hours = _number(row["run_hours"], 3, lang)
        starts = _number(row["starts"], 0, lang)
        line = f"{row['name']}   {LABELS['run'][i]} {hours} / {starts}   {LABELS['last'][i]} {last}"
    else:
        values = " / ".join(_number(row[k], digits, lang) for k in ("avg", "min", "max", "last"))
        line = f"{row['name']} {row['unit']}   {LABELS['stats'][i]} {values}"
    if "quality_status" not in row:  # 兼容旧格式的报表行
        return line
    for key in ("arrival", "valid"):
        rate = row[key + "_rate"]
        value = "—" if rate is None else _number(int(rate * 1000) / 10, 1, lang) + "%"
        line += f"   {LABELS[key][i]} {value}"
    if not row["analysis_allowed"]:
        line += "   " + LABELS["insufficient"][i]
    status = row["quality_status"]
    if status != "ok":
        for reason in ("missing", "bad") if status == "mixed" else (status,):
            line += " · " + LABELS[reason][i]
    return line


def ai_input(db, report, body):
    """本期和上一段同样长的时间一起给 AI，它才说得出变化"""
    start, end = body["start"] // 1000, body["end"] // 1000
    return ai.payload(db, report, body, preview(db, report, (2 * start - end, start, "")))


def _targets(db, report):
    """发送前再查各测点的来源。小时报表还可能用到面板上的累计点。"""
    pid = report.plant_id
    if pid is None:
        return []
    ids = set(report.point_ids)
    if report.kind == "hourly":
        for screen, slots in _chosen(db, report):
            if screen.plant_id != pid:
                return []
            ids.update(p for pair in slots.values() for p in pair if p is not None)
    owners = dict(db.execute(select(WinccPoint.id, WinccSource.plant_id)
                             .outerjoin(WinccSource, WinccPoint.source == WinccSource.code)
                             .where(WinccPoint.id.in_(ids))).all())
    if any(p is not None and p != pid for p in owners.values()):
        return []
    if (len(owners) != len(ids) or None in owners.values()) and departments.single_plant(db) != pid:
        return []
    return feishu.targets(db, "wincc_report", pid)


def send(db, report, user_id, window=None, *, failed_names=None):
    bots = _targets(db, report)
    result = "unconfigured"
    end = None
    ai_ok = None
    if bots:
        body = preview(db, report, window)
        end = body["end"]
        digits = dict(
            db.execute(select(WinccPoint.id, WinccPoint.decimals).where(WinccPoint.id.in_(report.point_ids))).all()
        )
        texts = body.get("lines")
        if texts is None:
            texts = [_line(row, digits[row["point_id"]], report.lang) for row in body["rows"]]
        if report.ai and report.kind != "hourly" and texts and any(bot.config for bot in bots):
            content, names = ai_input(db, report, body)
            lang = report.lang
            db.commit()  # 等 AI 时不占着数据库连接
            skipped = len(body["rows"]) - len(names)
            if names:
                extra, ai_ok = ai.scheduled(content, names, lang)
                texts += extra
            texts.append(LABELS["skipped"][LANGS.index(lang)].format(n=skipped))
            # 等模型时机器人可能已停用、换厂或更换地址。只发给开始时就选中的、现在仍匹配的群。
            db.expire_all()
            current = _targets(db, report)
            bots = [b for b in bots if b in current]
            db.commit()
        else:
            db.commit()  # 等飞书时同样释放连接
        result = "empty" if bots else "unconfigured"
        if texts and bots:
            failures = feishu.broadcast(bots, lambda config: _post(config, body["title"], texts), report.lang)
            result = "sent" if not failures else "failed" if len(failures) == len(bots) else "partial"
            if failed_names is not None:
                failed_names.extend(name for name, _ in failures)
    audit.log(
        db,
        user_id=user_id,
        action="feishu",
        entity="wincc_report",
        entity_id=report.id,
        extra={"plant_id": report.plant_id},
        new=dict(result=result, period=end) | ({} if ai_ok is None else dict(ai=ai_ok)),
    )
    db.commit()
    return result


def _missed_shift(db, kind, last, window, lang, plant_id=None):
    """每小时报表：停机跨过了交班，上一班的最后一份（整班）没发出去 → 补这一份。
    更早的不补；本班内漏的几个小时下一份本来就带着。"""
    if kind != "hourly" or last is None:
        return None
    sched = schedule_service.load_schedule(db).for_plant(plant_id or departments.legacy_plant(db))
    day, shift = sched.shift_at(datetime.fromtimestamp(window[0], get_settings().tz).replace(tzinfo=None))
    day, shift = sched.prev_shift(day, shift)
    start, end = map(_epoch, sched.shift_window(day, shift))
    if not (start * 1000 <= last < end * 1000 and end <= window[0]):
        return None
    return start, end, f"{day} {LABELS[shift][LANGS.index(lang)]}"


def run_due(now=None):
    now = now or schedule_service.local_now()
    with SessionLocal() as db:
        enabled = (WinccReport.enabled.is_(True), WinccReport.feishu.is_(True))
        for r in db.scalars(select(WinccReport).join(Plant).where(Plant.enabled, *enabled)).all():
            try:
                # 最后一分钟在结束后约 10 秒入库。
                window = period(db, r, now - timedelta(seconds=15) if r.kind == "shift" else now, True)
                end = window[1] * 1000
                if r.last_period is not None and r.last_period >= end:
                    continue
                if r.kind == "hourly" and _epoch(now) - window[1] < GIVE_UP + WRITE_WAIT and pending(db, r, window):
                    continue
                # 发送之前先提交占位。网络超时也可能已经送达，失败后由用户决定是否手动重发。
                last = r.last_period
                claimed = db.execute(
                    update(WinccReport)
                    .where(WinccReport.id == r.id, WinccReport.plant_id == r.plant_id, *enabled, WinccReport.last_period == r.last_period)
                    .values(last_period=end)
                ).rowcount
                if claimed:
                    missed = _missed_shift(db, r.kind, last, window, r.lang, r.plant_id)
                    db.commit()
                    if missed:
                        send(db, r, None, missed)
                    send(db, r, None, window)
            except Exception:
                db.rollback()
                log.error("WinCC 定时报表生成失败")


# 每个机器人只占一个工作线程，队列满时丢最早的待发批次，事件仍可在网页查到。
ALARM_POOL = ThreadPoolExecutor(max_workers=11, thread_name_prefix="wincc-alarms")
_queues = {}
_lock = threading.Lock()


def _deliver(key):
    while True:
        with _lock:
            if not _queues[key]:
                del _queues[key]
                return
            config, lines, snapshot = _queues[key].popleft()
        if snapshot is not None:
            with SessionLocal() as db:
                if snapshot not in feishu.enabled_bots(db):
                    continue
        if feishu.deliver(key, config, lambda target: _post(target, "MICA · WinCC", lines)):
            log.warning("WinCC 报警发送失败，机器人 %s", key)


def _enqueue(key, config, lines, snapshot=None):
    with _lock:
        if key not in _queues:
            _queues[key] = deque(maxlen=60)
            ALARM_POOL.submit(_deliver, key)
        queue = _queues[key]
        if len(queue) == queue.maxlen:
            log.warning("WinCC 报警队列已满，机器人 %s", key)
        queue.append((config, lines, snapshot))


def _matches(bot, event, owners, points):
    if event["kind"] == "disk":
        return "disk" in bot.kinds
    if not bot.accepts(owners.get(event["source"])):
        return False
    point = points.get(event.get("point_id"))
    if event.get("point_id") is not None and (not point or point.source != event["source"]):
        return False
    group = "offline" if event["kind"] in ("online", "offline") else "limit"
    return group in bot.kinds and (not bot.sources or event["source"] in bot.sources)


def _alarm_line(e, lang, points, sources):
    i = LANGS.index(lang)
    kind = e["kind"]
    if kind == "disk":
        return "MICA · " + LABELS[kind][i]
    source = sources.get(e["source"]) or e["source"]
    if kind in ("online", "offline"):
        status = {
            "online": ("已恢复连接", "Veza je ponovo uspostavljena", "Connection restored"),
            "offline": ("连接中断", "Veza je prekinuta", "Connection lost"),
        }
        # 只拼固定译文，采集机的错误原文不发到飞书。
        cause = CAUSES.get(e.get("cause"))
        return f"{source} · {status[kind][i]}" + (f" · {cause[i]}" if cause else "")
    p = points.get(e.get("point_id"))
    name = (getattr(p, "name_" + lang) or p.alias or p.item_id) if p else ""
    title = f"{source} · {name}" if name else source
    if "value" not in e:
        return f"{title} · {LABELS[kind][i]}"

    def fmt(value):
        with localcontext() as ctx:
            ctx.rounding = ROUND_HALF_UP
            text = f"{Decimal(str(value)):.{p.decimals if p else 2}f}"
        if lang == "sr":
            text = text.replace(".", ",")
        unit = p.unit.strip() if p else ""
        return text + (unit if unit in ("", "%") else " " + unit)

    value = fmt(e["value"])
    if kind == "normal":
        return (
            f"{title}：{value}，已恢复正常",
            f"{title}: {value}, ponovo u granicama",
            f"{title}: {value}, back within limits",
        )[i]
    limit, seconds = fmt(e["limit"]), e["duration_s"]
    condition = {
        "lo": ("低于低限", "ispod donje granice", "below low limit"),
        "hi": ("高于高限", "iznad gornje granice", "above high limit"),
    }[kind][i]
    if lang == "zh":
        return f"{title}：{value}，{condition} {limit}，已持续 {seconds} 秒"
    if lang == "sr":
        return f"{title}: {value}, {condition} {limit}, traje {seconds} s"
    return f"{title}: {value}, {condition} {limit} for {seconds} s"


def notify(events, cfg):
    jobs = []
    with SessionLocal() as db:
        active = set(db.scalars(select(Plant.id).where(Plant.enabled)))
        sources, owners = {}, {}
        for code, name, pid in db.execute(select(WinccSource.code, WinccSource.name, WinccSource.plant_id)
                                          .where(WinccSource.plant_id.in_(active))):
            sources[code], owners[code] = name, pid
        ids = {e["point_id"] for e in events if e.get("point_id")}
        points = {p.id: p for p in db.scalars(select(WinccPoint).where(WinccPoint.id.in_(ids)))}
        for bot in feishu.enabled_bots(db, cfg):
            if bot.plant_id is not None and bot.plant_id not in active:
                continue
            lines = [_alarm_line(e, bot.lang, points, sources) for e in events if _matches(bot, e, owners, points)]
            if lines:
                jobs.append((bot.id, bot.config, lines, bot))
    for job in jobs:
        _enqueue(*job)
