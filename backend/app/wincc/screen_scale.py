"""画面上给测点设的「倍率」：智能分析默认跟着画面换算，和画面、曲线窗显示同一个数。

只认单位和模板相同（或没写单位）的显示；几处倍率不一样时不猜，这一项先不判断，交给人填。
"""

from collections import defaultdict

from sqlalchemy import select

from ..models import EquipmentPoint, WinccPoint, WinccScreen
from . import scope, screens

LOW, HIGH = 1e-6, 1e6  # 和设置里能填的倍率范围一致
ALIAS = {"°c": "℃", "r/min": "rpm", "m3/h": "m³/h"}


def unit(text):
    key = (text or "").strip().lower().replace(" ", "")
    return ALIAS.get(key, key)


def follows(slot):
    """这一项的倍率是不是跟画面走。早先存的没有 auto：倍率还是默认的 1、也没核对过，当没设过。"""
    auto = slot.get("auto")
    return auto if auto is not None else slot.get("scale", 1) == 1 and not slot.get("checked")


def shown(db, plant_id):
    """本厂各张画面怎样显示每个点：{点号: {(倍率, 单位)}}。一次请求（同一个会话）只读一遍画面。"""
    cache = db.info.setdefault("wincc_screen_scale", {})
    if plant_id in cache:
        return cache[plant_id]
    out = cache[plant_id] = defaultdict(set)

    def add(pid, mul, label):
        mul = 1 if mul is None else mul
        if type(pid) is int and type(mul) in (int, float) and LOW <= mul <= HIGH:
            out[pid].add((float(mul), unit(label) if isinstance(label, str) else ""))
    points = None
    for data in db.scalars(select(WinccScreen.data).where(WinccScreen.plant_id == plant_id)):
        if screens.waiting(data):  # 导入时还没有的点，后来有了也算接上，和打开画面时一样
            points = screens.point_ids(db, plant_id) if points is None else points
            screens.resolve(data, points)
        for shape, variables, _, _ in screens.labelled_shapes(data):
            bind = shape.get("bind") or {}
            add(bind.get("value"), bind.get("mul"), shape.get("unit"))
            for var in variables:
                add(var.get("point"), var.get("mul"), var.get("unit"))
    return out


def choose(displays, points, spec_unit):
    """(倍率, 问题)。points = {点号: 测点自己的单位}。没有画面显示过 = (None, None)。

    unit = 画面上的单位都和模板对不上；scale = 说法不一样，或有的点画面上没有，不能替它猜。
    """
    found, wrong, missing = set(), False, False
    for pid, own in points.items():
        every = displays.get(pid, ())
        fits = {mul for mul, label in every if (label or unit(own)) in ("", unit(spec_unit)) or not spec_unit}
        found |= fits
        wrong = wrong or bool(every) and not fits
        missing = missing or not every
    if len(found) > 1 or ((missing or wrong) and found - {1}):
        return None, "scale"
    if wrong:
        return None, "unit"
    return next(iter(found), None), None


def resolve(db, setup, slots, specs):
    """返回 (换好倍率的 slots, {项: 问题})。存着的设置不动；取消关联、停用、别的厂的点不算数。

    问题是 scale 的项没有可信的倍率：scale = None，不参与判断。
    """
    picked = {k: v for k, v in slots.items()
              if k in specs and specs[k]["kind"] != "bool" and v.get("points")}
    ids = {i for v in picked.values() for i in v["points"]}
    usable = dict(db.execute(select(WinccPoint.id, WinccPoint.unit)
                             .join(EquipmentPoint, EquipmentPoint.point_id == WinccPoint.id)
                             .where(EquipmentPoint.equipment_id == setup.equipment_id, WinccPoint.active,
                                    WinccPoint.id.in_(ids), scope.source_in(db, setup.plant_id))).all())
    displays = shown(db, setup.plant_id)
    out, issues = dict(slots), {}
    for key, slot in picked.items():
        points = {i: usable[i] for i in slot["points"] if i in usable}
        mul, issue = choose(displays, points, specs[key]["unit"])
        if follows(slot):
            out[key] = slot | dict(scale=None if issue == "scale" else 1 if mul is None else mul)
            if issue:
                issues[key] = issue
        elif mul is not None and abs(mul - slot.get("scale", 1)) > 1e-9 * mul:
            issues[key] = "screen"  # 人填的优先，但和画面不一样要提示
        elif issue == "scale" and slot.get("scale", 1) not in {m for i in points for m, _ in displays.get(i, ())}:
            issues[key] = "screen"  # 几张画面不一样，填的和哪张都对不上
        elif issue == "unit" and slot.get("scale", 1) == 1:
            issues[key] = issue
    return out, issues


def keep_choice(slot, old):
    """旧网页保存时不带 auto：倍率没动就保留原来的选择，动了就是人填的。"""
    if slot.get("auto") is None and old is not None:
        slot["auto"] = follows(old) and slot.get("scale", 1) == old.get("scale", 1)
    return slot
