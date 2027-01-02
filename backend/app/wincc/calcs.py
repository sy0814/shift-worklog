"""计算测点的厂边界、实时快照与历史库适配。"""

from collections import defaultdict
from contextlib import contextmanager
from itertools import groupby
from threading import BoundedSemaphore, Lock

from fastapi import HTTPException
from sqlalchemy import select

from ..db import begin_sqlite_write
from ..models import Plant, PlantSetting, WinccCalc, WinccPoint, WinccSource
from . import calc, scope, store

SWITCH = "wincc_calc_enabled"
_slots = BoundedSemaphore(2)
# 网页服务为单进程。只记哪些厂需要加载定义，避免空厂每秒多查一次库。
_present = set()
_membership = Lock()


def prime(db):
    _present.clear()
    _present.update(db.scalars(select(WinccCalc.plant_id).distinct()))


def commit_membership(db, pid, present):
    # 调用方已锁厂。发布顺序与提交顺序一致，回滚不影响轮询。
    with _membership:
        db.commit()
        if present:
            _present.add(pid)
        else:
            _present.discard(pid)


def lock(db, pid, *, shared=False):
    # 创建/删除与版本更新独占，画面、曲线组保存共享。先锁，再读关联和版本。
    begin_sqlite_write(db)
    db.scalar(select(Plant.id).where(Plant.id == pid).with_for_update(read=shared))


def enabled(db, pid):
    row = db.get(PlantSetting, (pid, SWITCH))
    return row is None or bool(row.value)


def invalid():
    raise HTTPException(422, "invalid wincc calc")


def validate(db, pid, definition):
    try:
        program = calc.Program(definition)
    except ValueError:
        invalid()
    p = WinccPoint
    rows = db.execute(select(p.id, p.kind, p.source).where(
        p.id.in_(program.kinds), scope.source_in(db, pid))).all()
    if {i: kind for i, kind, _ in rows} != program.kinds:
        invalid()
    sources = {src for _, _, src in rows}
    if len(sources) != 1:
        raise HTTPException(422, "wincc calc points must share one source")
    return sources.pop(), program


def require(db, pid, ids):
    """只查负号对应的本厂定义，停用时仍可保存引用。"""
    keys = {-i for i in ids if i < 0}
    if not keys:
        return {}
    if max(keys) > 2147483647 or len(keys) > 100:
        raise HTTPException(404, "wincc calc not found")
    rows = db.scalars(select(WinccCalc).where(WinccCalc.plant_id == pid, WinccCalc.id.in_(keys)))
    result = {-r.id: r for r in rows}
    if len(result) != len(keys):
        raise HTTPException(404, "wincc calc not found")
    return result


def for_live(db, pid):
    if pid not in _present:
        return []
    return db.scalars(select(WinccCalc).where(WinccCalc.plant_id == pid).order_by(WinccCalc.id)).all()


def realtime(programs, sources, values, owners):
    """只用已经过来源、点归属、启停校验的快照。新点表可改变点的类型，旧定义不能误读。"""
    newest = defaultdict(int)
    for key, (_, _, at) in values.items():
        code, _ = owners[key]
        newest[code] = max(newest[code], at or 0)
    by_code = {s["code"]: s for s in sources}
    for ident, (code, program) in programs.items():
        source = by_code.get(code)
        inputs = {i: values[str(i)] for i, kind in program.kinds.items()
                  if str(i) in values and owners.get(str(i)) == (code, kind)}
        good, times = calc.live_values(inputs, source, newest[code])
        result = program.evaluate(good, times)
        if not source or source["state"] != "online":
            result.update(value=None, why="na")
        elif result["at"] is None:
            result["at"] = newest[code] or None
        yield ident, result


def add_live(db, pid, rows, sources, values, owners):
    if not enabled(db, pid):
        values.update((str(-r.id), [None, 0, 0]) for r in rows)
        return
    programs = {-r.id: (r.source, calc.Program(r.definition)) for r in rows}
    for ident, result in realtime(programs, sources, values, owners):
        v = result["value"]
        values[str(ident)] = [int(v) if type(v) is bool else v, 192 if v is not None else 0, result["at"] or 0]


@contextmanager
def history_slot():
    if not _slots.acquire(timeout=0.2):
        raise HTTPException(503, "wincc calc is busy")
    try:
        yield
    finally:
        _slots.release()


def _minutes(history, ids, start, end):
    rows = history.rows("sec", ids, start, end)
    for minute, batch in groupby(rows, key=lambda r: r._mapping["t"]):
        cols, masks = {}, {}
        for row in batch:
            cols[row.pid] = history._unpack(row.vals)
            masks[row.pid] = row.mask
        yield minute, cols, masks


def add_trends(db, pid, definitions, ids, result, start, end, cutoff, changes):
    step = result["step"]
    series = {s["id"]: s for s in result["series"]}
    series.update(store.empty_series(definitions, start, end, step))
    result["series"] = [series[i] for i in ids]
    first = max(cutoff, start)
    if first >= end or not enabled(db, pid):
        return
    programs = defaultdict(dict)
    for ident, row in definitions.items():
        programs[row.source][ident] = calc.Program(row.definition)
    p, s = WinccPoint, WinccSource
    points = {i for group in programs.values() for prog in group.values() for i in prog.kinds}
    query = (select(p.source, p.id, p.kind).join(s, s.code == p.source)
             .where(s.plant_id == pid, s.enabled, ~s.deleted, p.active, p.id.in_(points)))
    available = defaultdict(dict)
    for code, point, kind in db.execute(query):
        available[code][point] = kind
    history = store.history()
    if changes is None:
        changes = history.period_history()
    minute = store.minute_of(first)
    for code, group in programs.items():
        # 不同定义对同一个点的类型要求可能不同（采集机更换过点表）。
        for prog in group.values():
            prog.unavailable = {i for i, kind in prog.kinds.items() if available[code].get(i) != kind}
        selected = {i for prog in group.values() for i in prog.kinds if i not in prog.unavailable}
        if selected:
            calc.history(group, _minutes(history, selected, minute, end),
                         store.periods(changes[code], minute, end), start, end, step, cutoff, series)
