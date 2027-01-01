"""单台和批量关联共用。画面只提供建议，实际用途和位号由保存的关联决定。"""

import logging
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from ..models import WinccScreen, WinccSource
from ..wincc import output, screens, store, views
from ..wincc.signals import integer
from . import transfers

log = logging.getLogger(__name__)


def screen_hints(db, who, plant_id):
    names = defaultdict(set)
    bits = defaultdict(lambda: defaultdict(set))
    if not transfers.can_view(who, "wincc", plant_id):
        return names, bits
    query = select(WinccScreen.data).where(WinccScreen.id.in_(views.screen_ids(db, who, plant_id)))
    for data in db.scalars(query):
        for shape in screens.shapes(data):
            bind = shape.get("bind") or {}
            # 没有文字的图形也可以设位。反相或无效的绑定不能当作「没设过」。
            for role, inv in (("run", "inv"), ("fault", "invF")):
                pid, bit = bind.get(role), bind.get(role + "Bit")
                if type(pid) is int and (bit is not None or bind.get(inv)):
                    valid = type(bit) is int and 0 <= bit <= 31 and not bind.get(inv)
                    bits[pid][role].add(bit if valid else None)
                    if bit is not None:
                        bits[pid]["word"].add((role, bit))  # 反相的不猜位，但看得出是状态字
            labels = {shape.get(k) for k in ("name", "label", "name_zh", "name_sr", "name_en",
                                             "label_zh", "label_sr", "label_en") if isinstance(shape.get(k), str)}
            if labels:
                # bind 也含 runBit、mul 等数值参数，不能当成点编号。
                ids = [bind.get(k) for k in screens.PARAMS]
                ids.extend(v.get("point") for v in shape.get("vars") or [])
                for pid in ids:
                    if type(pid) is int:
                        names[pid].update(labels)
    return names, bits


def suggestion(hints):
    def resolve(key, default):
        other = "fault" if key == "run" else "run"
        # 画面上另一个信号用过的位（含反相、几张画面不一致的）不能拿来当默认
        taken = (other, default) in hints.get("word", ())
        choices = hints.get(key, {None if taken else default})
        return next(iter(choices)) if len(choices) == 1 else None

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
