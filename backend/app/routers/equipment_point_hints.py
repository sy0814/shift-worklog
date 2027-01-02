"""单台和批量关联共用。画面只提供建议，实际用途和位号由保存的关联决定。"""

import logging
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import load_only

from .. import equipment_access as access
from ..models import AppSetting, Equipment, WinccScreen, WinccSource
from ..wincc import output, screens, store, views
from ..wincc.signals import integer
from . import transfers

log = logging.getLogger(__name__)
ABBR = "equipment_point_abbr"
_LANGS = ("zh", "sr", "en")
_LABELS = ("name", "label", "name_zh", "name_sr", "name_en", "label_zh", "label_sr", "label_en")


def abbreviations(db):
    row = db.get(AppSetting, ABBR)
    return row.value if row else dict(rev=0, items=[])


def tri(obj, field):
    return {lang: getattr(obj, f"{field}_{lang}") for lang in _LANGS}


def equipment_pool(db, who, plant_id, current=None):
    """同厂和公司共用的在用设备都参与竞争。仅 visible 中的编号、managed 中的候选可输出。"""
    local = (Equipment.plant_id == plant_id) | Equipment.company_shared
    visible = dict(db.execute(select(Equipment.id, Equipment.code).where(local, access.visible(who))).all())
    active = Equipment.is_active
    if current is not None:
        active = active | (Equipment.id == current)  # 仍可维护已停用设备的旧关联
    pool, managed = [], set()
    fields = load_only(Equipment.id, Equipment.code, Equipment.department_id, Equipment.plant_id,
                       Equipment.company_shared, Equipment.name_zh, Equipment.name_sr, Equipment.name_en,
                       Equipment.area_zh, Equipment.area_sr, Equipment.area_en)
    query = select(Equipment).options(fields).where(local, active).order_by(Equipment.id)
    for e in db.scalars(query):
        pool.append(dict(id=e.id, code=e.code, name=tri(e, "name"), area=tri(e, "area"),
                         plant_id=e.plant_id, company_shared=e.company_shared))
        if current is None and e.id in visible and access.allowed(who, "equipment.manage", e):
            managed.add(e.id)
    return pool, visible, managed


def _labels(obj):
    return {obj[k] for k in _LABELS if isinstance(obj.get(k), str) and obj[k].strip()}


def screen_hints(db, who, plant_id):
    names = defaultdict(set)
    bits = defaultdict(lambda: defaultdict(set))
    if not transfers.can_view(who, "wincc", plant_id):
        return names, bits
    query = select(WinccScreen.data).where(WinccScreen.id.in_(views.screen_ids(db, who, plant_id)))
    for data in db.scalars(query):
        for shape, variables, row_head, _ in screens.labelled_shapes(data):
            bind = shape.get("bind") or {}
            # 反转位也表明这是状态字，但不能拿它建议运行位或故障位。
            if screens.real_point(bind.get("back")):
                pid, bit = bind["back"], bind.get("backBit")
                bits[pid]["back"].add(bit)
                if bit is not None:
                    bits[pid]["word"].add(("back", bit))
            # 没有文字的图形也可以设位。反相或无效的绑定不能当作「没设过」。
            for role, inv in (("run", "inv"), ("fault", "invF")):
                pid, bit = bind.get(role), bind.get(role + "Bit")
                if screens.real_point(pid) and (bit is not None or bind.get(inv)):
                    valid = type(bit) is int and 0 <= bit <= 31 and not bind.get(inv)
                    bits[pid][role].add(bit if valid else None)
                    if bit is not None:
                        bits[pid]["word"].add((role, bit))  # 反相的不猜位，但看得出是状态字
            labels = _labels(shape)
            if row_head and shape.get("g") is not None and shape.get("row") is not None:
                labels.update(_labels(row_head))
            if labels:
                # bind 也含 runBit、mul 等数值参数，不能当成点编号。
                for key in screens.PARAMS:
                    pid = bind.get(key)
                    if screens.real_point(pid):
                        names[pid].update(labels)
            # 变量的标签只属于它自己，不能带到图形的其他绑定上。
            for var in variables:
                pid, bit = var.get("point"), var.get("bit")
                if screens.real_point(pid) and type(bit) is int and 0 <= bit <= 31:  # 旋流器组状态环
                    bits[pid]["run"].add(bit)
                    bits[pid]["word"].add(("run", bit))
                if screens.real_point(pid):
                    names[pid].update(labels | _labels(var))
    return names, bits


def suggestion(hints):
    def resolve(key, default):
        other = "fault" if key == "run" else "run"
        # 画面上另一个信号用过的位（含反相、几张画面不一致的）不能拿来当默认
        taken = (other, default) in hints.get("word", ())
        choices = hints.get(key, {None if taken else default})
        bit = next(iter(choices)) if len(choices) == 1 else None
        return None if bit in hints.get("back", ()) else bit

    run, fault = resolve("run", 1), resolve("fault", 2)
    if run == fault:
        # 明确指定的优先于默认；画面自身重叠则两项都不能建议。
        if "fault" in hints:
            run = None
        if "run" in hints:
            fault = None
    return dict(run=run, fault=fault, source="screen" if hints else "default")


def add_status(db, who, plant_id, points, hints):
    """points 是本厂全部可用点（单台还包含已停用的旧关联）。仅在有状态字时借一次历史库连接。"""
    active = defaultdict(set)
    words = defaultdict(list)
    for code, p in points:
        hint = hints.get(p["id"], {})
        if p["kind"] == "bool" and "back" in hint:
            # 只修正名称猜出的用途，保留人工保存的关联（批量接口另存于 linked_roles）。
            if "linked_roles" in p or not p["linked"]:
                p["role"] = "other"
            if p["quantity"] in ("run", "fault"):
                p["quantity"] = "other"
        # 画面上设过位、或已经按位关联的就是状态字，不管名称像不像
        saved = [p, *p.get("linked_bits", {}).values()]
        known = "word" in hint or any(x.get(k) is not None for x in saved for k in ("run_bit", "fault_bit", "run", "fault"))
        if p["kind"] != "bool" and known:
            p["quantity"] = "status"
        status = p["kind"] != "bool" and p["quantity"] == "status"
        p["bits"] = suggestion(hint) if status else None
        p["value"] = None
        if p.get("usable", True):
            active[code].add(str(p["id"]))
            if status:
                words[code].append(p)
    if not words or not transfers.can_view(who, "wincc", plant_id):
        return
    query = select(WinccSource).where(WinccSource.plant_id == plant_id, WinccSource.code.in_(words),
                                      WinccSource.enabled, ~WinccSource.deleted, WinccSource.key_enc.is_not(None))
    configured = {s.code: s for s in db.scalars(query)}
    if not configured:
        return
    db.commit()  # 与 output._live 一样，先释放业务库连接
    try:
        raw = store.history().live()
    except (OSError, SQLAlchemyError) as exc:
        # 实时预览不可用时仍可维护关联，尤其不能让已提交的 PUT 返回失败。
        log.warning("读取状态字实时值失败（%s）", type(exc).__name__)
        return
    _, data = output.source_data(configured, raw)
    for code, (state, item) in data.items():
        newest = max((v[2] for key, v in item.get("values", {}).items()
                      if key in active[code] and v[2] is not None), default=0)
        for p in words[code]:
            value, *_ = output.sample(p["id"], state, item, newest)
            p["value"] = integer(value)
