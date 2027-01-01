"""AI 问答查监控数据（用户 2027-01-01）。数字全部在本机算好，给模型的点只有代号、类别和统计。

只看关联到这台设备的测点；有运行信号的只统计整小时运行的时段。点名留在本机，回答里的 [P1] 再换回名称。
"""

import statistics
import time
from datetime import datetime

from sqlalchemy import select

from ..config import get_settings
from ..models import EquipmentPoint, WinccAnomaly, WinccPoint
from . import ai, anomalies, scope
from .store import history

HOUR = 3600
MAX_HOURS = 168
MAX_POINTS = 24
MIN_PAIRS = 30


def _devices(db, plant_id, equipment_id):
    query = (select(EquipmentPoint, WinccPoint).join(WinccPoint, WinccPoint.id == EquipmentPoint.point_id)
             .where(EquipmentPoint.equipment_id == equipment_id, WinccPoint.active, scope.source_in(db, plant_id))
             .order_by(WinccPoint.id))
    runs, values = [], []
    for link, point in db.execute(query):
        words = link.role == "other" and point.kind != "bool" and (link.run_bit, link.fault_bit) != (None, None)
        if link.role == "run":
            runs.append(point)
        elif words and link.run_bit is not None:
            runs.append(anomalies.RunBit((point.id, link.run_bit), point.source))
        elif link.role != "fault" and not words and point.kind != "bool":
            values.append(point)
    return runs, values


def _series(points, table, start, end, keep):
    """{点: {时刻: 平均值}}；keep(时刻) 决定这个时刻算不算。"""
    data = {p.id: {} for p in points}
    for r in history().rows(table, list(data), start, end):
        t = r._mapping["t"]
        if r.n and r.avg is not None and keep(t):
            data[r.pid][t] = r.avg
    return data


def _round(value):
    return None if value is None else float(f"{value:.5g}")


def summary(db, plant_id, equipment_id, hours=24, now=None, codes=None, label=None):
    """codes：{点号: 代号}，一次问答里同一个点用同一个代号。label(点) → 本机显示的名称。
    返回 (给模型的内容, {代号: 名称})。"""
    codes = {} if codes is None else codes
    hours = max(1, min(int(hours or 24), MAX_HOURS))
    end = int(now or time.time()) // HOUR * HOUR
    start = end - hours * HOUR
    runs, values = _devices(db, plant_id, equipment_id)
    if not values:
        return dict(note="no value points are linked to this equipment"), {}
    total = len(values)
    values = values[:MAX_POINTS]
    state = anomalies.Hours(runs, start - hours * HOUR, end) if runs else None
    running = ({t for t in range(start - hours * HOUR, end, HOUR) if state.state(runs, t) == "run"} if state else None)

    def keep(t):
        return running is None or t // HOUR * HOUR in running

    table = "minute" if hours <= 48 else "hour"
    now_data = _series(values, table, start, end, keep)
    before = _series(values, "hour", start - hours * HOUR, start, keep)
    names, items = {}, []
    for p in values:
        code = codes.setdefault(p.id, f"P{len(codes) + 1}")
        names[code] = label(p) if label else p.item_id
        device, quantity, unit = ai.describe(p)
        series = [v for _, v in sorted(now_data[p.id].items())]
        item = dict(code=code, device=device[0], quantity=quantity[0], unit=unit, samples=len(series))
        if series:
            third = max(1, len(series) // 3)
            old = list(before[p.id].values())
            item.update(avg=_round(statistics.fmean(series)), min=_round(min(series)), max=_round(max(series)),
                        last=_round(series[-1]),
                        start_avg=_round(statistics.fmean(series[:third])), end_avg=_round(statistics.fmean(series[-third:])),
                        previous_period_avg=_round(statistics.fmean(old)) if old else None)
        items.append(item)
    related = []
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            common = sorted(now_data[a.id].keys() & now_data[b.id].keys())
            if len(common) < MIN_PAIRS:
                continue
            try:
                r = statistics.correlation([now_data[a.id][t] for t in common], [now_data[b.id][t] for t in common])
            except statistics.StatisticsError:  # 一直不变的点
                continue
            if abs(r) >= 0.5:
                related.append(dict(a=codes[a.id], b=codes[b.id], r=round(r, 2), samples=len(common)))
    alerts = db.scalars(select(WinccAnomaly).where(
        WinccAnomaly.plant_id == plant_id, WinccAnomaly.equipment_id == equipment_id, WinccAnomaly.end > start,
        WinccAnomaly.verdict != "false").order_by(WinccAnomaly.start.desc()).limit(20))
    out = dict(
        hours=hours, sample="1 minute" if table == "minute" else "1 hour",
        running_filter="no running signal linked: stopped periods are included" if running is None
        else "only hours when the equipment was running",
        running_hours=None if running is None else sum(t >= start for t in running),
        points=items, related=sorted(related, key=lambda x: -abs(x["r"]))[:10],
        anomalies=[dict(code=codes.get(a.point_id), kind=a.kind, value=_round(a.value),
                        time=datetime.fromtimestamp(a.start, get_settings().tz).strftime("%m-%d %H:%M"))
                   for a in alerts if a.point_id is None or a.point_id in codes])
    if total > len(values):
        out["note"] = f"only {len(values)} of {total} linked value points are shown"
    return out, names
