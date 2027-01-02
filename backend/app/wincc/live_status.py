"""设备实时运行状态（只读）：只看关联到设备、标了「运行信号 / 故障信号」的测点现在的值。

判断不了就是「未知」并说明原因，绝不拿旧值、坏质量的值当现状。
"""

from sqlalchemy import select

from ..models import EquipmentPoint, WinccPoint, WinccSource
from . import scope, store
from .receiver import millis, source_version, state
from .signals import bit_of, is_signal

STATES = ("running", "stopped", "unknown")
# 判断不了的原因，越靠前越先说
REASONS = ("comm", "stale", "bad", "nosignal")


def _read(link_bit, point, sources, live, now):
    """一个信号现在是开是关：(True / False, None, 时间) 或 (None, 原因, None)。"""
    source = sources.get(point.source)
    item = live.get(point.source, {}) if source is not None and source.enabled and source.key_enc else {}
    if not item or ("version" in item and item["version"] != source_version(source)) or (
            seen := state(item, now)) not in ("online", "stale"):
        return None, "comm", None
    if seen == "stale":  # 采集端在线，但没有新的采样
        return None, "stale", None
    if (link_bit is None) != (point.kind == "bool"):  # 点后来改了类型，和关联时的用法对不上
        return None, "bad", None
    got = item.get("values", {}).get(str(point.id))
    if not got or got[0] is None or (got[1] & 192) != 192:
        return None, "bad", None
    newest = max((v[2] for v in item["values"].values()), default=0)
    if newest - got[2] > max(5000, 3 * item.get("period_ms", 1000)):  # 来源在线、这个点却不更新了
        return None, "stale", None
    on = bit_of(got[0], link_bit) if link_bit is not None else got[0] >= .5
    return (None, "bad", None) if on is None else (bool(on), None, got[2])


def status(db, plant_id: int, equipment_ids, now: int | None = None) -> dict:
    """{设备id: {state, fault, reason, at}}。at 是信号时间（毫秒）；fault = True / False / None（没有或看不出）。"""
    ids = list(equipment_ids)
    now = now or millis()
    rows = db.execute(select(EquipmentPoint, WinccPoint).join(WinccPoint, WinccPoint.id == EquipmentPoint.point_id)
                      .where(EquipmentPoint.equipment_id.in_(ids), WinccPoint.active,
                             scope.source_in(db, plant_id))).all()
    sources = {s.code: s for s in db.scalars(select(WinccSource))}
    live = store.history().live()
    out = {}
    for eid in ids:
        runs, faults = [], []
        for link, point in rows:
            if link.equipment_id != eid:
                continue
            for name, got in (("run", runs), ("fault", faults)):
                if is_signal(link, name):
                    got.append(_read(getattr(link, name + "_bit"), point, sources, live, now))
        # 任一运行信号在运行就算运行；全部看得清且都没运行才算停机
        if any(on for on, _, _ in runs):
            value, reason = "running", None
        elif runs and all(on is False for on, _, _ in runs):
            value, reason = "stopped", None
        else:
            why = {r for _, r, _ in runs if r} or {"nosignal"}
            value, reason = "unknown", next(r for r in REASONS if r in why)
        fault = True if any(on for on, _, _ in faults) else False if faults and all(
            on is False for on, _, _ in faults) else None
        times = [at for _, _, at in runs if at]
        out[eid] = dict(state=value, fault=fault, reason=reason, at=max(times) if times else None)
    return out
