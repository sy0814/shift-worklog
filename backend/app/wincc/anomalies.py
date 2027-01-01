"""异常预警（用户 2026-12-31，试运行：只记录，不发任何通知，数据不出服务器）。

- 看的点 = 设备关联的 WinCC 测点（equipment_points）；设备要有「运行信号」才能分清运行和停机。
- 正常范围 = 过去 30 天这台设备整小时都在运行时，该点小时平均值的 5%～95% 分位，上下各再放宽一半宽度。
  不足 48 个运行小时不判断。没有模型训练，不调用 AI。
- 停机：上一小时在运行、这一小时停了，而过去 30 天这个钟点九成以上在运行。
- 缺数据（有效样本不足 80%）的小时一律不判断，不当成 0。
"""

import logging
import statistics
import time
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import select, text

from .. import departments, feishu
from ..config import get_settings
from ..db import SessionLocal
from ..models import AppSetting, Equipment, EquipmentPoint, Plant, WinccAnomaly, WinccPoint
from . import reports, scope
from .signals import is_signal
from .store import expected, history

log = logging.getLogger("wincc.anomalies")
HOUR, DAY = 3600, 86400
DAYS = 30
MIN_HOURS = 48
MIN_DAYS = 7  # 同一钟点至少看过这么多天才谈得上「平时在运行」
FULL = 0.98  # 一小时里运行信号至少这么大比例才算整小时运行（反过来才算整小时停）
WAIT = 300  # 整点后 5 分钟，等这一小时入库
CATCH_UP = 24  # 停过机最多补看这么多小时
MARK = "wincc_anomaly_hour"
PENDING = "wincc_anomaly_pending_bits"
BIT_LIMIT = 512  # 每分钟最多读 512 个点位小时，约 184 万个秒样本


class RunBit(NamedTuple):
    id: tuple[int, int]  # 同一个点可给不同设备提供不同运行位
    source: str


def request_backfill(db):
    """关联和待算标记同事务提交。整点之间也能启动；已有的待判小时不能覆盖。"""
    db.execute(text("INSERT INTO app_settings (key, value) VALUES (:key, 'null') ON CONFLICT (key) DO NOTHING"),
               dict(key=PENDING))


def _devices(db, plant_id):
    """共用设备也只用本厂的运行信号判断本厂的数值点。"""
    query = (select(EquipmentPoint, WinccPoint)
             .join(WinccPoint, WinccPoint.id == EquipmentPoint.point_id)
             .join(Equipment, Equipment.id == EquipmentPoint.equipment_id)
             .where(WinccPoint.active, scope.source_in(db, plant_id),
                    (Equipment.plant_id == plant_id) | Equipment.company_shared)
             .order_by(EquipmentPoint.equipment_id, WinccPoint.id))
    devices = {}
    for link, point in db.execute(query):
        runs, values = devices.setdefault(link.equipment_id, ([], []))
        if is_signal(link, "run"):
            runs.append(point if link.run_bit is None else RunBit((point.id, link.run_bit), point.source))
        elif not is_signal(link, "fault") and point.kind != "bool":
            values.append(point)
    return devices


class Hours:
    """一段时间内这些点的小时平均值；不够 80% 有效样本的小时当作没有。"""

    def __init__(self, points, start, end):
        store = history()
        changes = store.period_history()
        sources = {p.id: p.source for p in points if not isinstance(p, RunBit)}
        bits = {p.id: p.source for p in points if isinstance(p, RunBit)}
        need, self.data = {}, {p.id: {} for p in points}
        self.spread = {p.id: {} for p in points}  # 一小时里最大减最小，0 = 一个数都没变

        def save(pid, src, t, avg, n):
            key = src, t
            if key not in need:
                need[key] = expected(changes[src], t, t + HOUR)
            if n and need[key] and n >= 0.8 * need[key]:
                self.data[pid][t] = avg

        if sources:
            for r in store.rows("hour", list(sources), start, end):
                save(r.pid, sources[r.pid], r._mapping["t"], r.avg, r.n)
                if r._mapping["t"] in self.data[r.pid] and r.min is not None and r.max is not None:
                    self.spread[r.pid][r._mapping["t"]] = r.max - r.min
        if bits:
            for pid, bit, t, avg, n in store.run_hours(bits, start, end):
                save((pid, bit), bits[pid, bit], t, avg, n)

    def state(self, runs, t):
        """run / stop / mixed（开开停停）/ None（没信号、缺数据）。多个运行信号任一在运行就算运行。"""
        seen = [self.data[p.id].get(t) for p in runs]
        if not seen or None in seen:
            return None
        # 开关量由分钟均值加权，状态字由整小时计数相除，消除 98% 边界的浮点累加误差。
        ratio = round(max(seen), 12)
        if ratio >= FULL:
            return "run"
        return "stop" if ratio <= 1 - FULL else "mixed"


def normal_range(values):
    """(低限, 高限)；样本不够返回 None。"""
    if len(values) < MIN_HOURS:
        return None
    cuts = statistics.quantiles(values, n=20, method="inclusive")
    low, high = cuts[0], cuts[-1]
    margin = max((high - low) * 0.5, abs(statistics.median(values)) * 0.02, 1e-6)
    return low - margin, high + margin


def _record(db, eid, pid, kind, hour, value=None, limits=(None, None), *, plant_id=None, new=None):
    """连续的小时并成一条；人已经标过的那条不再加长，免得结论套到新数据上。"""
    if plant_id is None:
        plant_id = departments.legacy_plant(db)
    row = db.scalar(select(WinccAnomaly).where(
        WinccAnomaly.plant_id == plant_id,
        WinccAnomaly.equipment_id == eid, WinccAnomaly.point_id.is_(None) if pid is None
        else WinccAnomaly.point_id == pid, WinccAnomaly.kind == kind, WinccAnomaly.end == hour, WinccAnomaly.verdict == ""))
    if row is None:
        row = WinccAnomaly(plant_id=plant_id, equipment_id=eid, point_id=pid, kind=kind, start=hour, end=hour + HOUR,
                           value=value, lo=limits[0], hi=limits[1])
        db.add(row)
        if new is not None:
            new.append(row)
        return
    row.end = hour + HOUR
    if value is not None and (row.value is None or (value < row.value if kind == "low" else value > row.value)):
        row.value, row.lo, row.hi = value, limits[0], limits[1]


def _flat(hours, point, running, t):
    """平时一直在动的点，运行中连续 3 小时一个数都没变：多半是仪表或通讯卡住了。"""
    spread = getattr(hours, "spread", {}).get(point.id, {})
    recent = [t - k * HOUR for k in range(3)]
    if any(spread.get(h) != 0 for h in recent) or len({hours.data[point.id].get(h) for h in recent}) != 1:
        return False
    usual = [spread[h] for h in running if h < recent[-1] and h in spread]
    return len(usual) >= MIN_HOURS and sum(x > 0 for x in usual) >= 0.95 * len(usual)


def _drift(hours, point, running, t):
    """连续 6 个运行小时一路走高或走低，累计超过平时整个波动宽度：还没出正常范围也值得看一眼。
    返回平时的 (5%, 95%)。"""
    data = hours.data[point.id]
    recent = [data.get(t - k * HOUR) for k in range(5, -1, -1)]
    if None in recent or not set(range(t - 5 * HOUR, t, HOUR)) <= set(running):
        return None
    steps = [b - a for a, b in zip(recent, recent[1:])]
    if not (all(x > 0 for x in steps) or all(x < 0 for x in steps)):
        return None
    past = [v for h in running if h < t - 5 * HOUR and (v := data.get(h)) is not None]
    if len(past) < MIN_HOURS:
        return None
    cuts = statistics.quantiles(past, n=20, method="inclusive")
    change = abs(recent[-1] - recent[0])
    if change <= max(cuts[-1] - cuts[0], abs(statistics.median(past)) * 0.02):
        return None
    return cuts[0], cuts[-1]


def _check(db, devices, hours, t, plant_id=None, new=None):
    if plant_id is None:
        plant_id = departments.legacy_plant(db)
    past = range(t - DAYS * DAY, t, HOUR)
    for eid, (runs, values) in devices.items():
        state = hours.state(runs, t)
        if state == "stop":
            usual = [s for k in range(1, DAYS + 1) if (s := hours.state(runs, t - k * DAY)) in ("run", "stop")]
            # 停下来的那一小时常常一半开一半停，再往前看一小时；缺数据时不推断
            before = hours.state(runs, t - HOUR)
            if before == "mixed":
                before = hours.state(runs, t - 2 * HOUR)
            fresh = (before == "run" and len(usual) >= MIN_DAYS
                     and usual.count("run") >= 0.9 * len(usual))
            going = db.scalar(select(WinccAnomaly.id).where(
                WinccAnomaly.plant_id == plant_id, WinccAnomaly.equipment_id == eid,
                WinccAnomaly.kind == "stop", WinccAnomaly.end == t))
            if fresh or going:
                _record(db, eid, None, "stop", t, plant_id=plant_id, new=new)
        if state != "run":
            continue
        running = [h for h in past if hours.state(runs, h) == "run"]
        for p in values:
            value = hours.data[p.id].get(t)
            limits = value is not None and normal_range([v for h in running if (v := hours.data[p.id].get(h)) is not None])
            if limits and not limits[0] <= value <= limits[1]:
                _record(db, eid, p.id, "low" if value < limits[0] else "high", t, value, limits,
                        plant_id=plant_id, new=new)
            elif limits and (usual := _drift(hours, p, running, t)):
                _record(db, eid, p.id, "drift", t, value, usual, plant_id=plant_id, new=new)
            if value is not None and _flat(hours, p, running, t):
                _record(db, eid, p.id, "flat", t, value, plant_id=plant_id, new=new)


def _evaluate(db, plants, first, hour, new=None):
    if first is None or first > hour:
        return
    points = [p for devices in plants.values() for runs, values in devices.values() for p in runs + values]
    if not points:
        return
    first = max(first, hour - (CATCH_UP - 1) * HOUR)
    hours = Hours(points, first - DAYS * DAY, hour + HOUR)
    for t in range(first, hour + HOUR, HOUR):
        for pid, devices in plants.items():
            _check(db, devices, hours, t, pid, new)
        db.flush()


def run_due(now=None):
    """接收服务的预警线程每分钟调一次；无运行位时仍只需原来的整点检查。"""
    now = int(now or time.time())
    hour = (now - WAIT) // HOUR * HOUR - HOUR
    try:
        with SessionLocal() as db:
            marks = {s.key: s for s in db.scalars(select(AppSetting).where(AppSetting.key.in_([MARK, PENDING])))}
            mark, pending = marks.get(MARK), marks.get(PENDING)
            due = not mark or mark.value < hour
            if not due and not pending:
                return
            regular, words, pairs = {}, {}, {}
            for pid in db.scalars(select(Plant.id).where(Plant.enabled)):
                for eid, device in _devices(db, pid).items():
                    bits = {p.id: p.source for p in device[0] if isinstance(p, RunBit)}
                    pairs.update(bits)
                    group = words if bits else regular
                    group.setdefault(pid, {})[eid] = device
            if not regular and not words and not pending:
                return
            first = mark.value + HOUR if mark else hour
            new = []
            if due:
                _evaluate(db, regular, first, hour, new)
                db.merge(AppSetting(key=MARK, value=hour))
                if words:
                    if not pending:
                        request_backfill(db)
                        pending = db.get(AppSetting, PENDING, with_for_update=True)
                    if pending.value is None:
                        pending.value = first
            db.commit()  # 补算时不占业务库连接，也不推迟普通开关量设备的判断
            notify(db, new, hour)
            new = []
            if not pending:
                return
            # 即使本小时已算出「停」，过去同一钟点的样本还没补完也会误判平时在运行。
            # 等完整一轮再从待判的第一个小时追算。崩溃重启后也不会跳过它。
            if pairs and not history().fill_run_hours(pairs, hour, BIT_LIMIT, minute=now // 60):
                return
            _evaluate(db, words, pending.value, hour, new)
            db.delete(pending)
            db.commit()
            notify(db, new, hour)
    except Exception:
        log.error("WinCC 异常预警计算失败", exc_info=True)


KIND_NAMES = {"low": ("偏低", "Prenisko", "Low"), "high": ("偏高", "Previsoko", "High"),
              "stop": ("意外停机", "Neočekivan zastoj", "Unexpected stop"),
              "drift": ("持续走高 / 走低", "Stalan rast / pad", "Steadily rising / falling"),
              "flat": ("数值卡住不动", "Vrednost stoji", "Value stuck")}
TITLE = ("MICA · 异常预警（试运行）", "MICA · Upozorenja o odstupanju (probno)", "MICA · Anomalies (trial)")
NORMAL = ("正常", "normalno", "normal")
LINES = 30


def _message(db, row, lang):
    i = ("zh", "sr", "en").index(lang)

    def named(obj, *spare):
        return next((x for x in (getattr(obj, f"name_{lang}"), *spare, obj.name_zh, obj.name_en, obj.name_sr) if x), "")

    device = db.get(Equipment, row.equipment_id)
    line = f"{datetime.fromtimestamp(row.start, get_settings().tz):%H:%M} {named(device) or device.code}"
    if row.point_id is not None and (p := db.get(WinccPoint, row.point_id)):
        line += f" · {named(p, p.alias) or p.item_id}"
    line += f"：{KIND_NAMES[row.kind][i]}"
    if row.value is not None:
        unit = p.unit or ""
        line += f" {row.value:.{p.decimals if p.decimals is not None else 1}f} {unit}".rstrip()
        if row.lo is not None:
            line += f"（{NORMAL[i]} {row.lo:.4g} ~ {row.hi:.4g}）"
    return line


def notify(db, rows, hour):
    """新出现的异常发到勾了「异常预警」的飞书机器人（默认一个都没勾）。同一件事接着发生不重复发，
    停机期间补算出来的旧记录也不发。发不出去只记日志，不影响预警本身。"""
    try:
        rows = [r for r in rows if r.start >= hour - 2 * HOUR]
        for plant_id in {r.plant_id for r in rows}:
            bots = feishu.targets(db, "wincc_anomaly", plant_id)
            mine = [r for r in rows if r.plant_id == plant_id]
            messages = {}
            for lang in {b.lang for b in bots}:
                lines = [_message(db, r, lang) for r in mine[:LINES]]
                if len(mine) > LINES:
                    lines.append(f"+{len(mine) - LINES}")
                messages[lang] = lines
            db.commit()  # 等飞书时不占业务库连接
            for bot in bots:
                lang = bot.lang
                feishu.deliver(bot.id, bot.config, lambda config: reports._post(
                    config, TITLE[("zh", "sr", "en").index(lang)], messages[lang]))
    except Exception:
        db.rollback()
        log.error("WinCC 异常预警推送失败", exc_info=True)


def _issues(values, hours, end):
    """点位体检：哪些关联的点现在没法判断或可能接错了。"""
    out = []
    for p in values:
        data, spread = hours.data[p.id], hours.spread[p.id]
        if not any(t >= end - DAY for t in data):
            out.append(dict(point_id=p.id, issue="no_data"))
        elif len(data) >= MIN_HOURS and not any(spread.values()) and len(set(data.values())) == 1:
            out.append(dict(point_id=p.id, issue="constant"))
    return out


def learning(db, now=None, visible=None, plant_id=None):
    """每台关联了测点的设备学到哪了。visible 不为空时只列符合这个条件的设备（equipment_access.visible）。"""
    end = int(now or time.time()) // HOUR * HOUR
    devices = _devices(db, plant_id if plant_id is not None else departments.legacy_plant(db))
    query = select(Equipment).where(Equipment.id.in_(devices))
    if visible is not None:
        query = query.where(visible)
    names = {e.id: e for e in db.scalars(query)}
    devices = {eid: v for eid, v in devices.items() if eid in names}
    points = [p for runs, values in devices.values() for p in runs + values]
    hours = Hours(points, end - DAYS * DAY, end) if points else None
    out = []
    for eid, (runs, values) in devices.items():
        running = [h for h in range(end - DAYS * DAY, end, HOUR) if hours and hours.state(runs, h) == "run"]
        ready = sum(sum(h in hours.data[p.id] for h in running) >= MIN_HOURS for p in values)
        e = names[eid]
        out.append(dict(equipment_id=eid, code=e.code, names={x: getattr(e, "name_" + x) for x in ("zh", "sr", "en")}, has_run=bool(runs), hours=len(running),
                        ready=ready, points=len(values),
                        issues=_issues(values, hours, end) if hours else []))
    return sorted(out, key=lambda x: x["code"] or "")
