"""磨矿工艺分析（用户 2027-01-01）：按班统计处理量和单位电耗，找相似历史工况作对比。

只读，不调 AI，不外发，不写回控制系统。处理量 = 数据面板（默认 7 号皮带）里 MES 的逐小时重量，
和「每小时报表」同一口径；建议只在有粒度（P80）数据能证明「磨得一样细」时给出。
"""

import statistics
import time
from datetime import date, datetime, timedelta

from sqlalchemy import select

from ..config import get_settings
from ..models import ProcessSample, WinccPoint
from . import anomalies, reports, scope, screen_scale
from .store import expected, history

HOUR, DAY = 3600, 86400
COVER = 0.8
SHIFTS = ((7, "day"), (15, "swing"), (23, "night"))  # 白班 7-15、中班 15-23、晚班 23-7（归下班那天）
# 工艺量：(键, 单位)。都是可选的；有几项看几项
VARS = (("power", "kW"), ("speed", "rpm"), ("water", "m³/h"), ("density", "%"), ("pressure", "kPa"), ("level", "%"))
ADVISE = ("ratio", "speed", "density", "pressure", "level")  # 能调的量；功率是结果，不当建议
MIN_SHIFTS, MIN_P80 = 20, 10


def shift_of(t):
    """UTC 秒 → (班次归属日, 班)。按当地钟点分，夏令时当天自然少或多一小时。"""
    local = datetime.fromtimestamp(t, get_settings().tz)
    h = local.hour
    if h >= 23:
        return local.date() + timedelta(days=1), "night"
    return local.date(), "night" if h < 7 else "day" if h < 15 else "swing"


def belt_choices(db, pid, screens=None):
    return [dict(screen_id=s.id, name=reports.belt_name(s, "zh"), slots=slots)
            for s, slots in reports.plant_belts(db, pid, screens)]


def belt_of(db, pid, config):
    """配置里选的皮带面板；没选时用 7 号皮带。"""
    choices = belt_choices(db, pid)
    chosen = config.get("belt")
    return next((c for c in choices if c["screen_id"] == chosen), None) if chosen else \
        next((c for c in choices if c["name"] == "7# Belt"), None)


class Hourly:
    """一段时间内若干点的小时值，覆盖率不足的不要。"""

    def __init__(self, points, start, end):
        store = history()
        changes = store.period_history()
        by_id = {p.id: p for p in points}
        self.rows, need = {i: {} for i in by_id}, {}
        for r in store.rows("hour", list(by_id), start, end):
            t, src = r._mapping["t"], by_id[r.pid].source
            if (src, t) not in need:
                need[src, t] = expected(changes[src], t, t + HOUR)
            if r.n and need[src, t] and r.n >= COVER * need[src, t]:
                self.rows[r.pid][t] = (r.avg, r.min, r.max)

    def avg(self, pid, t):
        row = self.rows.get(pid, {}).get(t)
        return None if row is None else row[0]


def tonnage(data, slots, t):
    """t 起这一小时的重量。面板上的数保留一天，取两小时后的那一格（MES 早写完了、整小时不变）。"""
    pair = slots.get(datetime.fromtimestamp(t, get_settings().tz).hour)
    if not pair:
        return None
    weight, total = pair
    row = data.rows.get(weight, {}).get(t + 2 * HOUR)
    if row is None or row[2] - row[1] > max(1, abs(row[0]) * 0.005) or row[0] < 0:
        return None
    # 和整点报表同一个原则：要看得出 MES 在这一小时写进来过，看不出就算缺测
    keys = [p for p in pair if p is not None]
    old, new = ([data.avg(p, x) for p in keys] for x in (t - HOUR, t + 2 * HOUR))
    if None in old or None in new or new == old or (total is not None and not new[-1]):  # 累计清零 = 还没写
        return None
    return row[0]


def scales(db, setup):
    """每项每个点乘多少：倍率空着就跟画面。返回 ({项: {点号: 倍率} 或 None}, {项: 问题})。"""
    return screen_scale.each(db, setup.plant_id, setup.config.get("vars") or {}, dict(VARS))


def hours(db, setup, start, end):
    """逐小时记录：t、run（整小时运行）、ton、各工艺量。"""
    config = setup.config
    belt = belt_of(db, setup.plant_id, config)
    slots = belt["slots"] if belt else {}
    bound = {k: v for k, v in (config.get("vars") or {}).items() if v.get("points")}
    factors, _ = scales(db, setup)
    ids = {i for v in bound.values() for i in v["points"]} | {p for pair in slots.values() for p in pair if p}
    points = db.scalars(select(WinccPoint).where(WinccPoint.id.in_(ids), scope.source_in(db, setup.plant_id))).all()
    data = Hourly(points, start - HOUR, end + 3 * HOUR)
    runs = anomalies._devices(db, setup.plant_id).get(setup.equipment_id, ([], []))[0]
    states = anomalies.Hours(runs, start, end) if runs else None
    out = []
    for t in range(start // HOUR * HOUR, end, HOUR):
        row = dict(t=t, run=states.state(runs, t) == "run" if states else None, ton=tonnage(data, slots, t))
        for key, v in bound.items():
            got = [data.avg(i, t) for i in v["points"]]  # 多个点 = 相加（几路给水、几台泵），缺一路就不算总量
            factor = factors.get(key)
            row[key] = None if not got or None in got or not factor else \
                sum(x * factor[i] for x, i in zip(got, v["points"]))
        out.append(row)
    return out


def _mean(values):
    values = [v for v in values if v is not None]
    return statistics.fmean(values) if values else None


def shifts(rows, samples, lag):
    """按班汇总。单位电耗只用功率和矿量都有的小时；P80 等化验值按取样时刻往前推 lag 归班。"""
    groups = {}
    for r in rows:
        groups.setdefault(shift_of(r["t"]), []).append(r)
    labs = {}
    for s in samples:
        if s.kind == "lab":
            labs.setdefault(shift_of(s.sampled_at - lag), []).append(s)
    balls = {}
    for s in samples:
        if s.kind == "balls" and s.balls_kg:
            key = shift_of(s.sampled_at)
            balls[key] = balls.get(key, 0) + s.balls_kg
    order = dict(night=0, day=1, swing=2)
    out = []
    for (day, shift), got in sorted(groups.items(), key=lambda x: (x[0][0], order[x[0][1]])):
        run = [r for r in got if r["run"]]
        tons = [r["ton"] for r in got if r["ton"] is not None]
        paired = [r for r in got if r["ton"] is not None and r.get("power") is not None]
        paired_ton = sum(r["ton"] for r in paired)
        rate = [r["ton"] for r in run if r["ton"] is not None]
        row = dict(date=day.isoformat(), shift=shift, hours=len(got), run_hours=len(run), ton_hours=len(tons),
                   ton=sum(tons) if tons else None, rate=_mean(rate),
                   kwh_t=sum(r["power"] for r in paired) / paired_ton if paired_ton else None, kwh_ton=paired_ton,
                   balls_kg=balls.get((day, shift)))
        for key, _ in VARS:
            row[key] = _mean([r.get(key) for r in run])
        row["ratio"] = row["water"] / row["rate"] if row["water"] is not None and row["rate"] else None
        lab = labs.get((day, shift), [])
        for key in ("p80", "f80", "solids"):
            row[key] = _mean([getattr(s, key) for s in lab])
        row["ore"] = next((s.ore for s in lab if s.ore), "")
        out.append(row)
    return out


def advise(rows, config):
    """当前（最近 3 个完整运行的班）和相似工况里表现最好的四分之一比。返回缺什么 / 对比 / 建议。"""
    goal = config.get("goal") or "rate"  # rate 多处理 / energy 省电
    target = config.get("p80_max")
    full = [r for r in rows if r["run_hours"] >= 7 and r["ton_hours"] >= 7 and r["rate"]
            and (goal == "rate" or r["kwh_t"])]
    out = dict(goal=goal, p80_max=target, reasons=[], current=None, best=None, changes=[], confidence=None,
               shifts=len(full), compared=0, with_p80=0)
    if len(full) < MIN_SHIFTS:
        out["reasons"].append("few_shifts")
        return out
    recent, past = full[-3:], full[:-3]
    ore = next((r["ore"] for r in reversed(recent) if r["ore"]), "")
    f80 = _mean([r["f80"] for r in recent])
    similar = [r for r in past if (not ore or not r["ore"] or r["ore"] == ore)
               and (f80 is None or r["f80"] is None or abs(r["f80"] - f80) <= 0.15 * f80)]
    with_p80 = [r for r in similar if r["p80"] is not None]
    out["with_p80"] = len(with_p80)
    # 有目标细度且样本够：只在「磨得够细」的班里挑；否则只作参考对比，不给建议
    usable = [r for r in with_p80 if r["p80"] <= target] if target and len(with_p80) >= MIN_P80 else []
    pool = usable if len(usable) >= MIN_P80 else similar
    if not target:
        out["reasons"].append("no_target")
    if len(usable) < MIN_P80:
        out["reasons"].append("no_p80")
    if len(pool) < 8:
        out["reasons"].append("few_similar")
        return out
    ordered = sorted(pool, key=(lambda r: -r["rate"]) if goal == "rate" else (lambda r: r["kwh_t"]))
    best = ordered[:max(4, len(ordered) // 4)]
    keys = ("rate", "kwh_t", "p80", *ADVISE)
    out.update(compared=len(pool), current={k: _mean([r[k] for r in recent]) for k in keys},
               best={k: statistics.median(v) if (v := [r[k] for r in best if r[k] is not None]) else None for k in keys})
    if not out["reasons"]:
        for k in ADVISE:
            now, good = out["current"][k], out["best"][k]
            if now and good is not None and abs(good - now) > 0.05 * abs(now):
                out["changes"].append(dict(key=k, current=now, best=good))
        out["confidence"] = "medium" if len(usable) >= 3 * MIN_P80 else "low"
    return out


def analyse(db, setup, days, now=None):
    now = int(now or time.time())
    end = (now - 3 * HOUR) // HOUR * HOUR  # MES 的数两小时后才稳定
    tz = get_settings().tz
    first = datetime.fromtimestamp(end, tz).date() - timedelta(days=days - 1)
    start = int(datetime(first.year, first.month, first.day, tzinfo=tz).timestamp()) - HOUR  # 从前一天 23 点的晚班起
    samples = db.scalars(select(ProcessSample).where(
        ProcessSample.circuit_id == setup.id, ProcessSample.deleted.is_(False),
        ProcessSample.sampled_at >= start - DAY).order_by(ProcessSample.sampled_at)).all()
    rows = shifts(hours(db, setup, start, end), samples, int(setup.config.get("lag_min", 30)) * 60)
    rows = [r for r in rows if date.fromisoformat(r["date"]) >= first]
    return dict(shifts=rows, advice=advise(rows, setup.config), belt=(belt_of(db, setup.plant_id, setup.config)
                                                                     or {}).get("name"))
