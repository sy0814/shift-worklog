"""画面信号。文件编号只在一张画面的 tags 内有效，点编号在本库永久有效。"""

import hashlib
import json
from itertools import chain, islice

from sqlalchemy import select

from .. import departments
from ..models import WinccPoint, WinccScreenCheck
from . import scope

PARAMS = {
    "run": ("runBit", "on", "inv"),
    "fault": ("faultBit", "invF"),
    "back": ("backBit", "backOn", "invB", "backRun"),
    "value": ("mul",),
    "level": ("min", "max"),
}


def shapes(data):
    return chain(data.get("items", []), data.get("pipes", []))


def _panel_cell(shape):
    key = shape.get("g"), shape.get("row"), shape.get("col")
    # 这些是画面的扩展字段。旧图中若是数组或对象，只忽略该格，仍可读图形和变量。
    if key[2] is not None and any(isinstance(v, (list, dict)) for v in key):
        return None, None, None
    return key


def labelled_shapes(data):
    """按画面顺序给出图形、变量和数据面板同行、同列的表头。文字的语言和用途由调用方决定。"""
    items = [(o, _panel_cell(o)) for o in chain(data.get("items") or (), data.get("pipes") or ()) if isinstance(o, dict)]
    cells = {}
    columns = {}
    for o, (group, row, col) in items:
        if col is None:
            continue
        if o.get("type") == "text":
            cells[group, row, col] = o
        elif o.get("type") == "value":
            columns.setdefault(group, set()).add(col)
    for o, (group, row, col) in items:
        head = column = None
        if col is not None:
            head = cells.get((group, row, 0))
            if len(columns.get(group, ())) > 1:
                column = cells.get((group, 0, col))
        variables = (v for v in o.get("vars") or () if isinstance(v, dict))
        yield o, variables, head, column


def waiting(data):
    return any(s.get("wait") or any(v.get("wait") for v in s.get("vars") or []) for s in shapes(data))


def indexed(data):
    return {str(s["id"]): s for s in shapes(data) if type(s.get("id")) in (str, int)}


def prune_checks(db, screen_id, data):
    ids = indexed(data)
    for check in db.scalars(select(WinccScreenCheck).filter_by(screen_id=screen_id)):
        if check.item_id not in ids:
            db.delete(check)


def point_ids(db, plant_id):
    # 停用、隐藏都不撤销点的身份。不要按当前可见性筛选。
    p = WinccPoint
    query = select(p.source, p.item_id, p.id).where(scope.source_in(db, plant_id))
    return {(src, tag): pid for src, tag, pid in db.execute(query)}


def point_tags(db, plant_id, ids=None):
    p = WinccPoint
    query = select(p.source, p.item_id, p.id).where(scope.source_in(db, plant_id))
    if ids is not None:
        query = query.where(p.id.in_(ids))
    return {pid: (src, tag) for src, tag, pid in db.execute(query)}


def check_signals(db, pid, layouts, codes=()):
    # 导入时先把文件编号按 tags 换成本库编号。单厂旧图允许还没登记的信号。
    if departments.single_plant(db) == pid:
        return
    ids, sources = set(), set(codes)
    for data in layouts:
        for shape in shapes(data):
            ids.update(v for k, v in shape.get("bind", {}).items() if k in PARAMS)
            sources.update(tag[0] for tag in shape.get("wait", {}).values())
            for var in shape.get("vars", []):
                if var.get("point") is not None:
                    ids.add(var["point"])
                if var.get("wait"):
                    sources.add(var["wait"][0])
    scope.check_sources(db, pid, sources)
    scope.check_points(db, pid, ids)


def resolve(data, points, tags=None):
    """原地处理请求数据或返回副本。只有导入时才把 bind 编号当作文件编号。"""
    bound = lost = 0
    waiting = set()
    for var in (v for s in shapes(data) for v in s.get("vars") or []):
        # 设备变量：导入时 point 是文件里的编号，和 bind 一样按来源、位号对上
        if var.get("point") is not None:
            var.pop("wait", None)
            if tags is None:
                continue
            pair = tags.get(str(var.pop("point")))
            if pair is None:
                lost += 1
                continue
            var["wait"] = list(pair)
        if var.get("wait"):
            pair = tuple(var["wait"])
            if pair in points:
                var["point"] = points[pair]
                del var["wait"]
                bound += 1
            else:
                waiting.add(pair)
    for shape in shapes(data):
        bind = shape.get("bind", {})
        wait = shape.get("wait", {})
        for key, params in PARAMS.items():
            if key in bind:
                wait.pop(key, None)
                if tags is None:
                    continue
                pair = tags.get(str(bind.pop(key)))
                if pair is None:
                    lost += 1
                    for param in params:
                        bind.pop(param, None)
                    continue
                wait[key] = list(pair)
            if key in wait:
                pair = tuple(wait[key])
                if pair in points:
                    bind[key] = points[pair]
                    del wait[key]
                    bound += 1
                else:
                    waiting.add(pair)
        if bind:
            shape["bind"] = bind
        if wait:
            shape["wait"] = wait
        else:
            shape.pop("wait", None)
    return dict(items=len(data.get("items", [])), pipes=len(data.get("pipes", [])),
                bound=bound, waiting=sorted(waiting), lost=lost)


def orebin_meters(shape):
    """画在图形里的变量：矿仓的物料计、旋流器组状态环的各台，最多 12 个"""
    if shape.get("type") not in ("orebin", "cyclonering"):
        return ()
    return islice((v for v in shape.get("vars") or [] if v.get("show") is True), 12)


def _number(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def signature(shape, by_id):
    # 用稳定的来源和位号表示同一个信号，使核对前后自动接点、再保存都不改变摘要。
    bind = shape.get("bind", {})
    wait = shape.get("wait", {})
    values = {}
    for key, params in PARAMS.items():
        if key in bind:
            values[key] = by_id.get(bind[key], bind[key])
        elif key in wait:
            values[key] = wait[key]
        elif key == "back":
            # 旧图允许任意数值和布尔扩展字段。未绑反转也未待接时，忽略同名参数。
            continue
        for param in params:
            if param in bind:
                values[param] = _number(bind[param])
    if shape.get("type") == "orebin":
        high = shape.get("high")
        values["high"] = 9 if high is None else _number(high)
        values["vars"] = []
        for var in orebin_meters(shape):
            point = var.get("point")
            tag = by_id.get(point, point) if point is not None else var.get("wait")
            mul = var.get("mul")
            meter = [tag, 1 if mul is None else _number(mul)]
            if var.get("pos") is not None:  # 未设置位置时保留旧摘要
                meter.append(_number(var["pos"]))
            values["vars"].append(meter)
    elif shape.get("type") == "cyclonering":  # 换了信号、顺序、倍率要重新核对
        values["vars"] = []
        for var in orebin_meters(shape):
            point, mul = var.get("point"), var.get("mul")
            tag = by_id.get(point, point) if point is not None else var.get("wait")
            dot = [tag, 1 if mul is None else _number(mul)]
            if var.get("bit") is not None:  # 没设第几位时保留旧摘要
                dot.append(var["bit"])
            if var.get("inv") or var.get("shut") is not None:  # 没用到时保留旧摘要
                dot.append([bool(var.get("inv")), var.get("shut"), bool(var.get("shutInv"))])
            values["vars"].append(dot)
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
