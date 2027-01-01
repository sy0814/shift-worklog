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

from sqlalchemy import select

from .. import departments
from ..db import SessionLocal
from ..models import AppSetting, Equipment, EquipmentPoint, Plant, WinccAnomaly, WinccPoint
from . import scope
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
        if link.role == "run":
            runs.append(point)
        elif link.role != "fault" and point.kind != "bool":
            values.append(point)
    return devices


class Hours:
    """一段时间内这些点的小时平均值；不够 80% 有效样本的小时当作没有。"""

    def __init__(self, points, start, end):
        store = history()
        changes = store.period_history()
        sources = {p.id: p.source for p in points}
        need, self.data = {}, {pid: {} for pid in sources}
        for r in store.rows("hour", list(sources), start, end):
            key = sources[r.pid], r.t
            if key not in need:
                need[key] = expected(changes[key[0]], r.t, r.t + HOUR)
            if r.n and need[key] and r.n >= 0.8 * need[key]:
                self.data[r.pid][r.t] = r.avg

    def state(self, runs, t):
        """run / stop / mixed（开开停停）/ None（没信号、缺数据）。多个运行信号任一在运行就算运行。"""
        seen = [self.data[p.id].get(t) for p in runs]
        if not seen or None in seen:
            return None
        if max(seen) >= FULL:
            return "run"
        return "stop" if max(seen) <= 1 - FULL else "mixed"


def normal_range(values):
    """(低限, 高限)；样本不够返回 None。"""
    if len(values) < MIN_HOURS:
        return None
    cuts = statistics.quantiles(values, n=20, method="inclusive")
    low, high = cuts[0], cuts[-1]
    margin = max((high - low) * 0.5, abs(statistics.median(values)) * 0.02, 1e-6)
    return low - margin, high + margin


def _record(db, eid, pid, kind, hour, value=None, limits=(None, None), *, plant_id=None):
    """连续的小时并成一条；人已经标过的那条不再加长，免得结论套到新数据上。"""
    if plant_id is None:
        plant_id = departments.legacy_plant(db)
    row = db.scalar(select(WinccAnomaly).where(
        WinccAnomaly.plant_id == plant_id,
        WinccAnomaly.equipment_id == eid, WinccAnomaly.point_id.is_(None) if pid is None
        else WinccAnomaly.point_id == pid, WinccAnomaly.kind == kind, WinccAnomaly.end == hour, WinccAnomaly.verdict == ""))
    if row is None:
        db.add(WinccAnomaly(plant_id=plant_id, equipment_id=eid, point_id=pid, kind=kind, start=hour, end=hour + HOUR,
                            value=value, lo=limits[0], hi=limits[1]))
        return
    row.end = hour + HOUR
    if value is not None and (row.value is None or (value < row.value if kind == "low" else value > row.value)):
        row.value, row.lo, row.hi = value, limits[0], limits[1]


def _check(db, devices, hours, t, plant_id=None):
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
                _record(db, eid, None, "stop", t, plant_id=plant_id)
        if state != "run":
            continue
        running = [h for h in past if hours.state(runs, h) == "run"]
        for p in values:
            value = hours.data[p.id].get(t)
            limits = value is not None and normal_range([v for h in running if (v := hours.data[p.id].get(h)) is not None])
            if limits and not limits[0] <= value <= limits[1]:
                _record(db, eid, p.id, "low" if value < limits[0] else "high", t, value, limits, plant_id=plant_id)


def run_due(now=None):
    """接收服务每分钟调一次；每个整点实际只算一次。出错只记日志，不影响接收和报表。"""
    hour = (int(now or time.time()) - WAIT) // HOUR * HOUR - HOUR  # 最后一个走完的小时
    try:
        with SessionLocal() as db:
            mark = db.get(AppSetting, MARK)
            if mark and mark.value >= hour:
                return
            plants = {pid: _devices(db, pid) for pid in db.scalars(select(Plant.id).where(Plant.enabled))}
            points = [p for devices in plants.values() for runs, values in devices.values() for p in runs + values]
            if not points:
                return
            first = max(mark.value + HOUR, hour - (CATCH_UP - 1) * HOUR) if mark else hour
            hours = Hours(points, first - DAYS * DAY, hour + HOUR)
            for t in range(first, hour + HOUR, HOUR):
                for pid, devices in plants.items():
                    _check(db, devices, hours, t, pid)
                db.flush()
            db.merge(AppSetting(key=MARK, value=hour))
            db.commit()
    except Exception:
        log.error("WinCC 异常预警计算失败", exc_info=True)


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
                        ready=ready, points=len(values)))
    return sorted(out, key=lambda x: x["code"] or "")
