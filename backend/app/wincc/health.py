"""设备健康监测：测点模板、同工况基线、异常判断。

只读：不写 WinCC / PLC，不调用 AI，不发任何通知，数据不出服务器。
判断只用小时数据里整小时稳定运行的部分；缺数据、超出物理量程的值不参与，不当成 0，也不当成停机。
规则说明见 docs/RULES.md「设备健康监测」。改判定口径要把 RULE_VERSION 加一。
"""

import logging
import re
import statistics
import time
from datetime import timezone
from types import SimpleNamespace

from sqlalchemy import delete, select

from ..db import SessionLocal, begin_sqlite_write
from ..models import (EquipmentPoint, FaultSnapshot, HealthBaseline, HealthCase, HealthSetup, Plant, WinccPoint)
from . import anomalies, scope, screen_scale
from .store import expected, history

log = logging.getLogger("wincc.health")
HOUR, DAY = 3600, 86400
RULE_VERSION = 1
RECHECK = 48  # 每小时重算最近这么多小时，接住晚到和补发的数据
BACKFILL = 7 * 24  # 第一次启用、手动重算时往回看的小时数


def _slot(key, group, kind, unit, low, high, match, zh, sr, en, multi=False):
    return dict(key=key, group=group, kind=kind, unit=unit, low=low, high=high, match=match, multi=multi,
                names=dict(zh=zh, sr=sr, en=en))


# 顺序就是自动匹配的优先顺序（回油温度要先于油箱油温）。模板是推荐项，不是现场位号。
# low / high 是物理上说得通的范围：超出多半是倍率或点位配错，不参与判断。
SLOTS = [
    _slot("current", "motor", "num", "A", 0, 5000, r"变频器电流|主电机.*电流", "主电机电流", "Struja glavnog motora", "Main motor current"),
    _slot("power", "motor", "num", "kW", 0, 30000, r"(?<!无)功功?率|功率(?!因)", "主电机有功功率", "Aktivna snaga motora", "Motor active power"),
    _slot("speed", "motor", "num", "rpm", 0, 5000, r"转速", "主电机实际转速", "Stvarna brzina motora", "Motor actual speed"),
    _slot("stator", "motor", "temp", "℃", -40, 220, r"定子.*温度", "定子绕组温度（各相）", "Temperature namotaja statora", "Stator winding temperatures", True),
    _slot("motor_de", "motor", "temp", "℃", -40, 200, r"电机(?<!非)驱动(侧|端)轴承温度", "主电机驱动端轴承温度", "Temp. ležaja motora, pogonska strana", "Motor drive-end bearing temperature"),
    _slot("motor_nde", "motor", "temp", "℃", -40, 200, r"电机非驱动(侧|端)轴承温度", "主电机非驱动端轴承温度", "Temp. ležaja motora, nepogonska strana", "Motor non-drive-end bearing temperature"),
    _slot("motor_vib", "motor", "vib", "mm/s", 0, 100, r"电机.*轴承.*振动", "主电机轴承振动", "Vibracije ležajeva motora", "Motor bearing vibration", True),
    _slot("feed_temp", "bearing", "temp", "℃", -40, 200, r"(固定端|进料端).*轴承.*温度", "磨机进料端（固定端）主轴承温度", "Temp. glavnog ležaja mlina, ulazna strana", "Mill feed-end main bearing temperature", True),
    _slot("disch_temp", "bearing", "temp", "℃", -40, 200, r"(自由端|出料端).*轴承.*温度", "磨机出料端（自由端）主轴承温度", "Temp. glavnog ležaja mlina, izlazna strana", "Mill discharge-end main bearing temperature", True),
    _slot("pinion_temp", "bearing", "temp", "℃", -40, 200, r"小齿轮.*轴承温度", "小齿轮轴承温度", "Temp. ležajeva malog zupčanika", "Pinion bearing temperature", True),
    _slot("mill_vib", "bearing", "vib", "mm/s", 0, 100, r"(固定端|自由端|进料端|出料端|主轴承).*振动", "磨机主轴承振动", "Vibracije glavnih ležajeva mlina", "Mill main bearing vibration", True),
    _slot("pinion_vib", "bearing", "vib", "mm/s", 0, 100, r"小齿轮.*振动", "小齿轮轴承振动", "Vibracije ležajeva malog zupčanika", "Pinion bearing vibration", True),
    _slot("hp_press", "lub", "num", "MPa", 0, 60, r"高压油压|高压.*压力", "高压油压", "Pritisak ulja visokog pritiska", "High-pressure oil pressure", True),
    _slot("lp_press", "lub", "num", "MPa", 0, 10, r"低压油压|低压供油压力", "低压供油压力", "Pritisak ulja niskog pritiska", "Low-pressure oil supply pressure", True),
    _slot("return_t", "lub", "temp", "℃", -40, 150, r"回油.*(油温|温度)", "回油温度", "Temperatura povratnog ulja", "Return oil temperature", True),
    _slot("supply_t", "lub", "temp", "℃", -40, 150, r"供油温度|油箱.*油温", "供油 / 油箱油温", "Temperatura ulja (dovod / rezervoar)", "Supply / tank oil temperature", True),
    _slot("level", "lub", "num", "%", 0, 110, r"液位", "油箱液位", "Nivo ulja u rezervoaru", "Oil tank level", True),
    _slot("oil_flow", "lub", "num", "L/min", 0, 10000, r"油流", "润滑油流量", "Protok ulja", "Lubrication oil flow", True),
    _slot("filter_dp", "lub", "num", "bar", 0, 30, r"过滤器.*压差|滤芯.*压差", "过滤器压差", "Diferencijalni pritisak filtera", "Filter differential pressure", True),
    _slot("cool_flow", "cool", "num", "m³/h", 0, 10000, r"冷却水.*流量", "冷却水流量", "Protok rashladne vode", "Cooling water flow"),
    _slot("water_in", "cool", "temp", "℃", -10, 100, r"(冷却水|进水).*(进口|进水).*温|进水温度", "冷却水进口水温", "Temperatura vode na ulazu", "Cooling water inlet temperature"),
    _slot("water_out", "cool", "temp", "℃", -10, 100, r"(冷却水|出水).*(出口|出水).*温|出水温度|回水温度", "冷却水出口水温", "Temperatura vode na izlazu", "Cooling water outlet temperature"),
    _slot("feed_rate", "work", "num", "t/h", 0, 10000, r"给矿量|给料量", "给矿量", "Dotok rude", "Ore feed rate"),
    _slot("ambient", "work", "temp", "℃", -50, 70, r"环境温度", "环境温度", "Temperatura okoline", "Ambient temperature"),
    _slot("ready", "state", "bool", "", 0, 1, r"就绪|备妥", "主电机就绪", "Motor spreman", "Motor ready"),
    _slot("hp_run", "state", "bool", "", 0, 1, r"高压油泵.*运行", "高压油泵运行", "Pumpa visokog pritiska radi", "High-pressure pump running", True),
    _slot("hp_fault", "state", "bool", "", 0, 1, r"高压油泵.*故障", "高压油泵故障", "Kvar pumpe visokog pritiska", "High-pressure pump fault", True),
    _slot("lp_run", "state", "bool", "", 0, 1, r"低压油泵.*运行", "低压油泵运行", "Pumpa niskog pritiska radi", "Low-pressure pump running", True),
    _slot("lp_fault", "state", "bool", "", 0, 1, r"低压油泵.*故障", "低压油泵故障", "Kvar pumpe niskog pritiska", "Low-pressure pump fault", True),
]
SLOT = {s["key"]: s for s in SLOTS}
DERIVED = {  # 由模板项算出来的量
    "stator_spread": ("stator",), "bearing_diff": ("feed_temp", "disch_temp"),
    "motor_diff": ("motor_de", "motor_nde"), "cool_dt": ("water_out", "water_in"),
}
GROUPS = ("motor", "bearing", "lub", "cool")

# 试点参数，页面上可改；不能代替厂家和 WinCC 原有保护限值。
PARAMS = dict(min_samples=(48, 12, 2000), coverage=(80, 50, 100), hold_hours=(6, 1, 72), gap_hours=(24, 1, 168),
              window_days=(30, 7, 90), lag_days=(3, 0, 14), temp_delta=(3.0, 0.5, 30), diff_delta=(3.0, 0.5, 30),
              cool_delta=(2.0, 0.5, 20), vib_pct=(30, 5, 200), press_pct=(10, 2, 80), flow_pct=(10, 2, 80),
              load_pct=(8, 2, 50), power_tol=(8, 1, 50), speed_tol=(3, 1, 30))

# (规则, 分组, [(量, 判法, 参数)], 用哪些量找相近工况)
LOAD_KEYS = ("feed_rate", "speed")
SAME_KEYS = ("power", "speed")
RULES = [
    ("bearing_temp", "bearing", [(x, "rise", "temp_delta") for x in ("feed_temp", "disch_temp", "pinion_temp")]
     + [("bearing_diff", "shift", "diff_delta")], SAME_KEYS),
    ("bearing_vib", "bearing", [(x, "up_pct", "vib_pct") for x in ("mill_vib", "pinion_vib")], SAME_KEYS),
    ("stator_temp", "motor", [("stator", "rise", "temp_delta"), ("stator_spread", "shift", "diff_delta")], SAME_KEYS),
    ("motor_temp", "motor", [("motor_de", "rise", "temp_delta"), ("motor_nde", "rise", "temp_delta"),
                             ("motor_diff", "shift", "diff_delta")], SAME_KEYS),
    ("motor_vib", "motor", [("motor_vib", "up_pct", "vib_pct")], SAME_KEYS),
    ("load", "motor", [("current", "shift_pct", "load_pct"), ("power", "shift_pct", "load_pct")], LOAD_KEYS),
    ("lub", "lub", [("hp_press", "down_pct", "press_pct"), ("lp_press", "down_pct", "press_pct"),
                    ("filter_dp", "up_pct", "press_pct"), ("supply_t", "rise", "temp_delta"),
                    ("return_t", "rise", "temp_delta"), ("level", "down_pct", "press_pct"),
                    ("oil_flow", "down_pct", "flow_pct")], SAME_KEYS),
    ("cool", "cool", [("cool_flow", "down_pct", "flow_pct"), ("cool_dt", "shift", "cool_delta")], SAME_KEYS),
]


GENERIC_PARAMS = {k: PARAMS[k] for k in ("min_samples", "coverage", "hold_hours", "gap_hours", "window_days", "lag_days")}


def template_ref(config):
    return (config.get("template") or {}).get("ref", "")


def ballmill_setup():
    # 旧设备没有模板字段。只允许这条专用路径进入摘要和问答。
    return HealthSetup.config["template"].as_string().is_(None)


def generic_devices():
    return select(HealthSetup.equipment_id).where(~ballmill_setup())


def specs(config):
    return GENERIC_PARAMS if config.get("template") else PARAMS


def params(config):
    saved = config.get("params") or {}
    return {k: saved.get(k, v[0]) for k, v in specs(config).items()}


def measurements(config):
    if not config.get("template"):
        return SLOT
    return {x["key"]: x for x in config["template"]["data"]["items"]}


def derived(config):
    if not config.get("template"):
        return DERIVED
    return {x["key"]: tuple(x["of"]) for x in config["template"]["data"]["diffs"]}


def judged_metrics(config):
    if not config.get("template"):
        return {}
    data = config["template"]["data"]
    return {x["key"]: x for x in data["items"] + data["diffs"] if x["judge"]}


def pick(spec):
    return min if spec.get("pick") == "min" else max


def _matches(words, text):
    return any(all((s[1:] not in text if s.startswith("-") else s in text) for s in line.casefold().split())
               for line in words)


def suggest(points, config=None):
    """球磨机保留原有的中文正则，通用模板只在三种备注中查字面关键词。"""
    out, used = {}, set()
    for slot in measurements(config or {}).values():
        found = [pid for pid, name in points if pid not in used and name and
                 (re.search(slot["match"], name) if "match" in slot else _matches(slot["words"], name.casefold()))]
        if found:
            found = found if slot["multi"] else found[:1]
            out[slot["key"]] = found
            used.update(found)
    return out


def bound(config):
    """模板里绑了点的项：{项: (点号列表, 倍率)}。"""
    items = measurements(config)
    return {k: (v["points"], v.get("scale", 1)) for k, v in (config.get("slots") or {}).items()
            if k in items and v.get("points")}


class Data:
    """计算只读设备上冻结的模板，库里改名、撤回或删除不改变已启用的判断。"""

    def __init__(self, config, points, start, end):
        store = history()
        changes = store.period_history()
        p = params(config)
        self.slots = bound(config)
        self.items, self.derived = measurements(config), derived(config)
        self.conditions = {k: x["tol"] for k, x in self.items.items() if x.get("tol")}
        self.rules, self.metrics = RULES, {}
        self.generic = bool(config.get("template"))
        if self.generic:
            self.rules = []
            for key, x in judged_metrics(config).items():
                self.metrics[key] = x | dict(limit=config.get("limits", {}).get(key, x["limit"]))
                self.rules.append(("i:" + key, x["group"], [(key, x["judge"], None)], self.same_keys(key)))
        by_id = {x.id: x for x in points}
        ids = sorted({i for ids, _ in self.slots.values() for i in ids if i in by_id and by_id[i].kind != "bool"})
        need, raw = {}, {i: {} for i in ids}
        for r in store.rows("hour", ids, start, end):
            t, src = r._mapping["t"], by_id[r.pid].source
            if (src, t) not in need:
                need[src, t] = expected(changes[src], t, t + HOUR)
            if r.n and need[src, t] and r.n >= p["coverage"] / 100 * need[src, t]:
                raw[r.pid][t] = (r.avg, (r.max - r.min) if r.min is not None else None)
        self.raw, self.series, self.bad = raw, {}, set()
        for key, (slot_ids, scale) in self.slots.items():
            spec, values = self.items[key], {}
            if spec["kind"] == "bool":
                continue
            if scale is None:  # 倍率说不准：当没有数据。是工况量的话，要比工况的规则也不判断
                self.series[key] = {}
                continue
            for i in slot_ids:
                for t, (avg, _) in raw.get(i, {}).items():
                    v = avg * scale
                    if not spec["low"] <= v <= spec["high"]:
                        self.bad.add(i)
                        continue
                    values.setdefault(t, []).append(v)
            choose = pick(spec)
            self.series[key] = {t: choose(v) for t, v in values.items()}
            for name, parts in self.derived.items():
                if parts == (key,) and len(slot_ids) > 1:
                    self.series[name] = {t: max(v) - min(v) for t, v in values.items() if len(v) > 1}
        for key, (a, b) in ((k, v) for k, v in self.derived.items() if len(v) == 2):
            if a not in self.series or b not in self.series:
                continue  # 两头没配齐就没有这个派生量
            x, y = self.series[a], self.series[b]
            self.series[key] = {t: x[t] - y[t] for t in x.keys() & y.keys()}

    def same_keys(self, key):
        if not self.generic:
            return SAME_KEYS
        # 被判断的量及其来源若也要相近，会把要找的偏差本身排除。
        return tuple(k for k in self.conditions if k not in self.derived.get(key, (key,)))


def similar(data, keys, t, h, p):
    """h 这一小时的工况和 t 相近吗。绑了工况点但 t 没有数据时，没法比。"""
    for key in keys:
        if key not in data.slots:
            continue
        now, then = data.series[key].get(t), data.series[key].get(h)
        tol = (data.conditions[key] if data.generic else p["speed_tol" if key == "speed" else "power_tol"]) / 100
        if now is None or then is None or abs(then - now) > abs(now) * tol:
            return False
    return True


def statistics_of(values):
    cuts = statistics.quantiles(values, n=20, method="inclusive")
    return dict(n=len(values), mean=statistics.fmean(values), median=statistics.median(values), p5=cuts[0],
                p95=cuts[-1], std=statistics.pstdev(values))


def judge(kind, limit, value, base, min_delta=0):
    """偏离程度：限值的几倍（≥1 才算异常），0 = 正常。同时要超出历史 5%～95% 范围。"""
    median, low, high = base["median"], base["p5"], base["p95"]
    diff = value - median
    if kind in ("rise", "fall", "shift"):
        size, unit = {"rise": diff, "fall": -diff, "shift": abs(diff)}[kind], limit
    else:
        size = {"up_pct": diff, "down_pct": -diff, "shift_pct": abs(diff)}[kind]
        unit = abs(median) * limit / 100
        if abs(diff) < min_delta:
            return 0
    outside = (value > high if kind in ("rise", "up_pct") else
               value < low if kind in ("fall", "down_pct") else not low <= value <= high)
    return size / unit if unit > 0 and outside and size >= unit - 1e-9 else 0


class Baseline:
    """某一小时的正常样本：稳定运行、不在异常时段、工况相近。"""

    def __init__(self, data, stable, excluded, p, pinned=None):
        self.data, self.p, self.pinned = data, p, pinned
        self.hours = sorted(stable - excluded)

    def window(self, t):
        end = self.pinned if self.pinned else t - self.p["lag_days"] * DAY
        return end - self.p["window_days"] * DAY, min(end, t)

    def of(self, series, keys, t, cache):
        if (keys, t) not in cache:
            start, end = self.window(t)
            cache[keys, t] = [h for h in self.hours if start <= h < end and similar(self.data, keys, t, h, self.p)]
        values = self.data.series.get(series, {})
        sample = [values[h] for h in cache[keys, t] if h in values]
        return statistics_of(sample) if len(sample) >= self.p["min_samples"] else None

    def comparable(self, series, keys, t, cache):
        stats = self.of(series, keys, t, cache)
        metric = self.data.metrics.get(series)
        if stats and metric and metric["judge"].endswith("_pct") and stats["median"] == 0:
            return None
        return stats


def stable_hours(state, start, end):
    """这一小时和上一小时都整小时在运行：启动、停机过渡的小时不算。"""
    run = {t for t in range(start - HOUR, end, HOUR) if state(t) == "run"}
    return {t for t in run if t >= start and t - HOUR in run}


def detect(data, base, stable, first, last):
    """first～last（含）里每条规则持续超限的时段。缺数据的小时不算正常，也不打断（超过 3 小时才打断）。"""
    p, found, cache = base.p, [], {}
    for rule, group, signals, keys in data.rules:
        if rule == "load" and "feed_rate" not in data.slots:
            continue
        flags = []  # (t, [超限信号] 或 [] = 正常)
        for t in range(first, last + HOUR, HOUR):
            if t not in stable:
                continue
            hits, judged = [], False
            for series, kind, name in signals:
                value = data.series.get(series, {}).get(t)
                stats = base.comparable(series, keys, t, cache) if value is not None else None
                if stats is None:
                    continue
                judged = True
                metric = data.metrics.get(series)
                score = (judge(kind, metric["limit"], value, stats, metric["min_delta"] or 0)
                         if metric else judge(kind, p[name], value, stats))
                if score:
                    hits.append(dict(series=series, score=score, value=value, dev=value - stats["median"],
                                     **{k: stats[k] for k in ("median", "p5", "p95", "n")}))
            if judged:
                flags.append((t, hits))
        episode = []
        for t, hits in flags + [(None, [])]:
            if episode and (not hits or t - episode[-1][0] > 3 * HOUR):
                if len(episode) >= p["hold_hours"]:
                    found.append(_episode(rule, group, episode, data))
                episode = []
            if hits:
                episode.append((t, hits))
    return found


def _episode(rule, group, episode, data):
    peak = {}
    for _, hits in episode:
        for hit in hits:
            if hit["series"] not in peak or hit["score"] > peak[hit["series"]]["score"]:
                peak[hit["series"]] = hit
    # 标题和趋势用实测量；温差这类算出来的量只有它自己超限时才排在前面
    signals = sorted(peak.values(), key=lambda x: (x["series"] in data.derived, -x["score"]))
    top, score = signals[0], max(x["score"] for x in signals)
    start, last = episode[0][0], episode[-1][0]
    days = {}
    for t in range(last - 3 * DAY + HOUR, last + HOUR, HOUR):
        if (v := data.series[top["series"]].get(t)) is not None:
            days.setdefault((last - t) // DAY, []).append(v)
    daily = [round(statistics.median(days[k]), 3) for k in (2, 1, 0) if k in days]
    keys = data.same_keys(top["series"]) if data.generic else ("power", "speed", "feed_rate")
    condition = {k: round(v, 2) for k in keys
                 if (v := data.series.get(k, {}).get(last)) is not None}
    for signal in signals:
        for key, value in signal.items():
            if isinstance(value, float):
                signal[key] = round(value, 3)
        if metric := data.metrics.get(signal["series"]):
            signal.update({k: metric[k] for k in ("names", "unit", "judge", "limit")})
    return dict(rule=rule, grp=group, start=start, end=last + HOUR, level=2 if score >= 2 else 1,
                score=round(score, 3),
                evidence=dict(signals=signals, daily=daily, hours=len(episode), condition=condition,
                              rising=len(daily) == 3 and daily[0] < daily[1] < daily[2]))


# 这些结论的时段不进正常样本；「误报」「正常工况变化」照常算正常数据
EXCLUDE = ("", "real", "unsure", "sensor")


def excluded_hours(db, equipment_id, plant_id, start, end, verdicts=EXCLUDE):
    out = set()
    for a, b in db.execute(select(HealthCase.start, HealthCase.last_seen).where(
            HealthCase.equipment_id == equipment_id, HealthCase.plant_id == plant_id, HealthCase.verdict.in_(verdicts),
            HealthCase.last_seen > start, HealthCase.start < end)):
        out.update(range(a, b, HOUR))
    # 故障快照前后一天：检修和故障过程不当正常样本
    for at in db.scalars(select(FaultSnapshot.fault_at).where(
            FaultSnapshot.equipment_id == equipment_id, FaultSnapshot.ignored.is_(False))):
        t = int((at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()) // HOUR * HOUR
        out.update(range(t - DAY, t + DAY, HOUR))
    return out


def merge(db, setup, found):
    """同一规则相隔不久的时段并成一张卡。复核过的卡只记「最后出现」；明显加重才另开一张。"""
    gap = params(setup.config)["gap_hours"] * HOUR
    ref = template_ref(setup.config)
    new = []
    for f in found:
        row = db.scalar(select(HealthCase).where(
            HealthCase.equipment_id == setup.equipment_id, HealthCase.plant_id == setup.plant_id,
            HealthCase.rule == f["rule"], HealthCase.template == ref,
            HealthCase.start <= f["end"] + gap, HealthCase.last_seen >= f["start"] - gap)
            .order_by(HealthCase.id.desc()).limit(1))
        if row and (not row.verdict or f["end"] <= row.end or f["score"] < row.score + 1):
            if not row.verdict:
                row.start, row.end = min(row.start, f["start"]), max(row.end, f["end"])
                if f["score"] >= row.score:
                    row.score, row.level, row.evidence = f["score"], f["level"], f["evidence"]
            row.last_seen = max(row.last_seen, f["end"])
            continue
        new.append(HealthCase(equipment_id=setup.equipment_id, plant_id=setup.plant_id, last_seen=f["end"],
                              template=ref, rule_version=RULE_VERSION, **f))
        db.add(new[-1])
        db.flush()
    return new


def load(db, setup, start, end):
    """读出判断要用的东西。返回 (数据, 稳定运行小时, 状态函数)。"""
    runs = anomalies._devices(db, setup.plant_id).get(setup.equipment_id, ([], []))[0]
    ids = {i for ids, _ in bound(setup.config).values() for i in ids}
    linked = select(EquipmentPoint.point_id).where(EquipmentPoint.equipment_id == setup.equipment_id)  # 取消关联就不再用
    points = db.scalars(select(WinccPoint).where(WinccPoint.id.in_(ids), WinccPoint.id.in_(linked), WinccPoint.active,
                                                 scope.source_in(db, setup.plant_id))).all()
    # 取消关联 / 停用的点当没配：留着空项会让工况比对把全部历史样本都拒掉
    usable = {p.id for p in points}
    slots = {k: v | dict(points=[i for i in v.get("points") or [] if i in usable])
             for k, v in (setup.config.get("slots") or {}).items()}
    slots, _ = screen_scale.resolve(db, setup, slots, measurements(setup.config))
    data = Data(setup.config | dict(slots=slots), points, start, end)
    run_data = anomalies.Hours(runs, start - HOUR, end) if runs else None

    def state(t):
        return run_data.state(runs, t) if run_data else None
    return data, stable_hours(state, start, end), state


def follow_screen(db, setup):
    """画面上的倍率改了：用到它的未复核卡作废，返回 True = 要往回重算。复核过的不动。"""
    saved = setup.config.get("slots") or {}
    slots, _ = screen_scale.resolve(db, setup, saved, measurements(setup.config))
    now = {k: v["scale"] for k, v in slots.items()
           if v.get("points") and screen_scale.follows(saved[k]) and v.get("scale", 1) != 1}
    old = setup.config.get("screen_scale") or {}
    if now == old:
        return False
    changed = {k for k in now.keys() | old.keys() if now.get(k, 1) != old.get(k, 1)}
    changed |= {k for k, parts in derived(setup.config).items() if changed & set(parts)}
    # 每条规则用到的量：被判断的和比工况的。按规则算，不看卡里的证据（并过的卡证据不全）
    if template_ref(setup.config):
        items, parts = measurements(setup.config), derived(setup.config)
        uses = {"i:" + k: {k} | {c for c, x in items.items() if x.get("tol") and c not in parts.get(k, (k,))}
                for k in judged_metrics(setup.config)}
    else:
        uses = {rule: {series for series, _, _ in signals} | set(keys) for rule, _, signals, keys in RULES}
    for case in db.scalars(select(HealthCase).where(HealthCase.equipment_id == setup.equipment_id,
                                                    HealthCase.plant_id == setup.plant_id, HealthCase.verdict == "",
                                                    HealthCase.template == template_ref(setup.config))):
        if changed & uses.get(case.rule, set()):
            # 带着条件删：刚刚被人复核的不能删
            db.execute(delete(HealthCase).where(HealthCase.id == case.id, HealthCase.verdict == ""))
    setup.config = setup.config | {"screen_scale": now}
    return True


def evaluate(db, setup, hour, count):
    """重新判断最近 count 小时（到 hour 为止）。重复跑结果一样。"""
    p = params(setup.config)
    count = max(count, int(p["hold_hours"]) + 24)  # 持续时间设得长时，回看范围要盖得住
    first = hour - (count - 1) * HOUR
    pinned = setup.config.get("baseline_until")
    begin = min(first, pinned or first) - (p["window_days"] + p["lag_days"]) * DAY
    data, stable, _ = load(db, setup, begin, hour + HOUR)
    base = Baseline(data, stable, excluded_hours(db, setup.equipment_id, setup.plant_id, begin, hour + HOUR), p, pinned)
    return merge(db, setup, detect(data, base, stable, first, hour))


def baseline_filter(setup):
    # 0106 已保存的基线没有模板字段，均属于球磨机。
    ref = HealthBaseline.data["template"].as_string()
    wanted = template_ref(setup.config)
    return (HealthBaseline.equipment_id == setup.equipment_id,
            ref == wanted if wanted else (ref.is_(None) | (ref == "")))


def snapshot(db, setup, until):
    """当天的基线存一版（只给人看和固定用，判断时按工况现取样本）。"""
    p = params(setup.config)
    start = until - p["window_days"] * DAY
    data, stable, _ = load(db, setup, start, until)
    sample = sorted(stable - excluded_hours(db, setup.equipment_id, setup.plant_id, start, until))
    stats = {}
    for key, values in data.series.items():
        got = [values[h] for h in sample if h in values]
        if len(got) >= 2:
            stats[key] = {k: round(v, 3) for k, v in statistics_of(got).items()}
    row = db.scalar(select(HealthBaseline).where(HealthBaseline.equipment_id == setup.equipment_id,
                                                 HealthBaseline.until == until))
    if row is None:
        row = HealthBaseline(equipment_id=setup.equipment_id, until=until)
        db.add(row)
    row.version, row.created_at = RULE_VERSION, int(time.time())
    row.data = dict(hours=len(sample), series=stats, template=template_ref(setup.config))


def backtest(db, setup, candidates, days, hour):
    """同一段历史分别按几组参数重跑，和已复核的结论对照。只算不存。

    基线只取判断时刻之前的样本（和线上一样）。复核过的结论事后才有，这里只用它排除
    确认异常的时段和做对照；没复核的卡是现在参数的产物，不参与，免得偏向现在的参数。
    """
    first = hour - (days * 24 - 1) * HOUR
    span = max(params(c)["window_days"] + params(c)["lag_days"] for c in candidates) * DAY
    pinned = setup.config.get("baseline_until")
    begin = min(first, pinned or first) - span
    excluded = excluded_hours(db, setup.equipment_id, setup.plant_id, begin, hour + HOUR, ("real", "unsure", "sensor"))
    cases = db.execute(select(HealthCase.rule, HealthCase.start, HealthCase.last_seen, HealthCase.verdict).where(
        HealthCase.equipment_id == setup.equipment_id, HealthCase.plant_id == setup.plant_id, HealthCase.verdict != "",
        HealthCase.template == template_ref(setup.config), HealthCase.last_seen > first,
        HealthCase.start <= hour)).all()
    out = []
    for config in candidates:
        p = params(config)
        fake = SimpleNamespace(config=config, plant_id=setup.plant_id, equipment_id=setup.equipment_id)
        data, stable, _ = load(db, fake, begin, hour + HOUR)
        found = []
        for f in sorted(detect(data, Baseline(data, stable, excluded, p, pinned), stable, first, hour),
                        key=lambda x: (x["rule"], x["start"])):
            last = found[-1] if found else None
            if last and last["rule"] == f["rule"] and f["start"] <= last["end"] + p["gap_hours"] * HOUR:
                last["end"], last["level"] = f["end"], max(last["level"], f["level"])
            else:
                found.append(dict(rule=f["rule"], start=f["start"], end=f["end"], level=f["level"]))

        def over(f, c):
            return f["rule"] == c.rule and f["start"] < c.last_seen and f["end"] > c.start
        hit = {c: any(over(f, c) for f in found) for c in cases}
        real, noise = [c for c in cases if c.verdict == "real"], [c for c in cases if c.verdict in ("false", "normal")]
        out.append(dict(total=len(found), severe=sum(f["level"] == 2 for f in found),
                        caught=sum(hit[c] for c in real), real=len(real),
                        noise=sum(hit[c] for c in noise), noise_cases=len(noise),
                        unseen=sum(not any(over(f, c) for c in cases) for f in found),
                        stable=sum(t >= first for t in stable),
                        items=sorted(found, key=lambda x: -x["start"])[:30]))
    return out


def last_hour(now=None):
    return (int(now or time.time()) - anomalies.WAIT) // HOUR * HOUR - HOUR


def run_due(now=None):
    """接收服务每分钟调一次；每台试点设备每小时算一次，每天存一版基线。"""
    hour = last_hour(now)
    try:
        with SessionLocal() as db:
            ids = db.scalars(select(HealthSetup.equipment_id).join(Plant, Plant.id == HealthSetup.plant_id).where(
                Plant.enabled, HealthSetup.enabled, HealthSetup.paused.is_(False),
                (HealthSetup.mark.is_(None)) | (HealthSetup.mark < hour))).all()
        for eid in ids:
            # 一台出错不耽误别的
            try:
                with SessionLocal() as db:
                    begin_sqlite_write(db)
                    setup = db.get(HealthSetup, eid, with_for_update=True)
                    if not setup.enabled or setup.paused or (setup.mark or 0) >= hour:
                        continue
                    again = follow_screen(db, setup)
                    evaluate(db, setup, hour, BACKFILL if again or setup.mark is None else RECHECK)
                    day = (hour + HOUR) // DAY * DAY
                    if not db.scalar(select(HealthBaseline.id).where(*baseline_filter(setup), HealthBaseline.until == day)):
                        snapshot(db, setup, day)
                    setup.mark = hour
                    db.commit()
            except Exception:
                log.error("设备健康监测计算失败（设备 %s）", eid, exc_info=True)
    except Exception:
        log.error("设备健康监测计算失败", exc_info=True)
