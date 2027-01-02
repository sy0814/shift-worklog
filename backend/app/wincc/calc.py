"""计算测点的纯函数。编译时只选择固定运算，预览、实时和历史共用同一条求值路径。

内部结果是有限数、bool 或未知原因（字符串）。历史按列读一整分钟，逐秒只传偏移，
不构造测点字典、不记步骤。实时/预览另外跟踪实际参与结果的最早采样时间。
"""

import math
import operator

from .signals import bit_of

COMPARE = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le,
           "=": operator.eq, "!=": operator.ne}
ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}
EMPTY = (None,) * 60


def _require(test):
    if not test:
        raise ValueError("invalid definition")


def _number(x):
    _require(type(x) in (int, float))
    try:
        result = float(x)
    except OverflowError:
        raise ValueError("invalid number") from None
    _require(math.isfinite(result))
    return result


def _rows(group, fields):
    _require(type(group) is dict and group.keys() == fields)
    rows = group["rows"]
    _require(type(rows) is list and 1 <= len(rows) <= 12)
    return rows


def _value(x):
    return None if type(x) is str else x


def _why(x):
    return x if type(x) is str else None


def _earliest(a, b):
    if a is None:
        return b
    return a if b is None or a <= b else b


class _Trace:
    def __init__(self, times, steps):
        self.times = times
        self.at = None
        self.steps = {}
        self.detail = steps

    def record(self, path, value, **extra):
        self.steps[path] = dict(v=_value(value), why=_why(value), **extra)


class Program:
    def __init__(self, definition):
        _require(type(definition) is dict)
        self.kinds = {}
        if definition.get("kind") == "bool":
            _require(definition.keys() == {"kind", "cond"})
            self.sample = self._condition(definition["cond"], "cond")
        else:
            _require(definition.get("kind") == "number" and "calc" in definition
                     and definition.keys() <= {"kind", "calc", "when", "other"})
            calc = self._calculation(definition["calc"], "calc")
            other = definition.get("other")
            if definition.get("when") is None:
                _require(other is None)
                self.sample = calc
            else:
                when = self._condition(definition["when"], "when")
                fallback = _number(other) if other is not None else "na"

                def conditional(cols, pos, trace):
                    use = when(cols, pos, trace)
                    if use is True:
                        return calc(cols, pos, trace)
                    if trace is not None and trace.detail:
                        # 预览仍列出未采用一侧的步骤，它的时间和错误不影响结果。
                        at = trace.at
                        calc(cols, pos, trace)
                        trace.at = at
                    return fallback if use is False else use

                self.sample = conditional
        _require(1 <= len(self.kinds) <= 16)

    def _point(self, ident, kind):
        _require(type(ident) is int and 1 <= ident <= 2147483647)
        _require(self.kinds.setdefault(ident, kind) == kind)

        def read(cols, pos, trace):
            if trace is not None:
                trace.at = _earliest(trace.at, trace.times.get(ident))
            v = cols.get(ident, EMPTY)[pos]
            if v is None:
                return "na"
            if type(v) is bool and kind == "number":
                return "na"
            if type(v) is int:
                try:
                    v = float(v)
                except OverflowError:
                    return "range"
            return v if math.isfinite(v) else "range"

        return read

    def _operand(self, x, path, nested):
        _require(type(x) is dict and len(x) == 1)
        if "point" in x:
            return self._point(x["point"], "number")
        if "num" in x:
            number = _number(x["num"])
            return lambda cols, pos, trace: number
        _require(not nested and "group" in x)
        return self._calculation(x["group"], path, True)

    def _calculation(self, group, path, nested=False):
        rows = _rows(group, {"mode", "abs", "rows"})
        mode, absolute = group["mode"], group["abs"]
        _require(mode in ("seq", "max", "min") and type(absolute) is bool)
        operations = []
        for i, row in enumerate(rows):
            _require(type(row) is dict and row.keys() == {"op", "x"})
            op = row["op"]
            _require(type(op) is str and op in ARITHMETIC and (op == "+" or i and mode == "seq"))
            key = f"{path}.{i}"
            fn = ARITHMETIC[op] if mode == "seq" else max if mode == "max" else min
            operations.append((fn, self._operand(row["x"], key + ".g", nested), key))

        def calculate(cols, pos, trace):
            run = None
            for fn, read, key in operations:
                value = read(cols, pos, trace)
                if run is None:
                    run = value
                elif type(run) is not str:
                    if type(value) is str:
                        run = value
                    elif fn is operator.truediv and value == 0:
                        run = "div0"
                    else:
                        run = fn(run, value)
                        if not math.isfinite(run):
                            run = "range"
                if trace is not None and trace.detail:
                    trace.steps[key] = dict(v=_value(value), why=_why(run), run=_value(run))
                elif trace is None and type(run) is str:
                    return run
            if absolute and type(run) is not str:
                run = abs(run)
            if trace is not None and trace.detail:
                trace.record(path, run)
            return run

        return calculate

    def _test(self, row, key, nested):
        _require(type(row) is dict and type(row.get("not")) is bool)
        negate = row["not"]
        op = row.get("op")
        if "group" in row:
            _require(not nested and row.keys() == {"not", "group"})
            test = self._condition(row["group"], key + ".g", True)
        elif op in ("on", "off"):
            _require("point" in row and row.keys() <= {"op", "not", "point", "bit"})
            bit = row.get("bit")
            _require(bit is None or type(bit) is int and 0 <= bit <= 31)
            read = self._point(row["point"], "bool" if bit is None else "number")
            on = op == "on"

            def test(cols, pos, trace):
                value = read(cols, pos, trace)
                if type(value) is str:
                    return value
                if bit is not None:
                    value = bit_of(value, bit)
                    if value is None:
                        return "bit"
                return (value >= 0.5) == on
        else:
            _require(type(op) is str and op in COMPARE and row.keys() == {"op", "not", "l", "r"})
            compare = COMPARE[op]
            left = self._operand(row["l"], key + ".l", nested)
            right = self._operand(row["r"], key + ".r", nested)

            def test(cols, pos, trace):
                l = left(cols, pos, trace)
                r = right(cols, pos, trace)
                if trace is not None and trace.detail:
                    trace.steps[key] = dict(l=_value(l), r=_value(r))
                return l if type(l) is str else r if type(r) is str else compare(l, r)

        def check(cols, pos, trace):
            v = test(cols, pos, trace)
            if negate and type(v) is bool:
                v = not v
            if trace is not None and trace.detail:
                trace.steps.setdefault(key, {}).update(v=_value(v), why=_why(v))
            return v

        return check

    def _condition(self, group, path, nested=False):
        rows = _rows(group, {"mode", "rows"})
        _require(group["mode"] in ("all", "any"))
        decisive = group["mode"] == "any"  # 任一为真、全部里有假，即可确定结果
        tests = [self._test(row, f"{path}.{i}", nested) for i, row in enumerate(rows)]

        def condition(cols, pos, trace):
            result = not decisive
            if trace is not None:
                before, used = trace.at, None
            for test in tests:
                if trace is not None:
                    trace.at = None
                value = test(cols, pos, trace)
                if result is decisive:
                    continue  # 已经确定，后面的行只供预览
                if value is decisive:
                    if trace is None:
                        return value
                    result, used = value, trace.at
                    if not trace.detail:
                        break
                else:
                    if type(value) is str and type(result) is bool:
                        result = value
                    if trace is not None:
                        used = _earliest(used, trace.at)
            if trace is not None:
                trace.at = _earliest(before, used)
                if trace.detail:
                    trace.record(path, result)
            return result

        return condition

    def evaluate(self, values, times=None, *, steps=True):
        trace = _Trace(times or {}, steps)
        result = self.sample({i: (v,) for i, v in values.items()}, 0, trace)
        return dict(value=_value(result), why=_why(result), at=trace.at, steps=trace.steps)


def live_values(values, source, newest):
    """与 app.js 的 now() 同口径。newest 是同一来源所有在用点的最新采样时间。"""
    times = {i: sample[2] for i, sample in values.items()}
    good = {}
    if source and source["state"] == "online":
        limit = max(5000, 3 * (source.get("period_ms") or 1000))
        for i, (value, quality, at) in values.items():
            if (at is not None and newest - at <= limit and quality is not None
                    and quality & 192 == 192 and value is not None):
                good[i] = value
    return good, times


def _average(values, low, high):
    try:
        return math.fsum(values) / len(values)
    except OverflowError:
        # 多个接近浮点上限的有限数也能有合法均值。
        scale = max(abs(low), abs(high))
        return scale * (math.fsum(v / scale for v in values) / len(values))


def history(programs, available, minutes, periods, start, end, step, cutoff, series):
    """同来源的多条曲线共用一遍分钟流。只将每分钟内同一格的有效样本合入输出格。

    minutes 依次提供 (分钟 UTC 秒, 各点的 60 个值, 各点收到的秒位图)。
    periods 是覆盖查询窗口的 (起, 止, 周期秒数)，周期只在分钟边界变化。
    """
    periods = iter(periods)
    until = 0
    plans = []
    for ident, program in programs.items():
        points = [i for i, kind in program.kinds.items() if available.get(i) == kind]
        if points:
            dst = series[ident]
            plans.append((program.sample, points, len(points) < len(program.kinds), dst, [0] * len(dst["t"])))
    for t, cols, masks in minutes:
        while t >= until:
            _, until, period = next(periods)
            cycle = sum(1 << n for n in range(0, 60, period))
        first, stop = max(0, start - t, cutoff - t), min(60, end - t)
        if first >= stop:
            continue
        window = cycle & ((1 << stop) - (1 << first))
        for sample, points, missing, dst, ns in plans:
            mask = 0
            for point in points:
                mask |= masks.get(point, 0)
            mask &= window
            inputs = {i: cols[i] for i in points if i in cols} if missing else cols
            while mask:
                pos = (mask & -mask).bit_length() - 1
                index = (t + pos - start) // step
                bound = min(stop, start + (index + 1) * step - t)
                part = mask & ((1 << bound) - 1)
                mask ^= part
                batch = []
                while part:
                    bit = part & -part
                    value = sample(inputs, bit.bit_length() - 1, None)
                    part ^= bit
                    if type(value) is not str:
                        batch.append(int(value) if type(value) is bool else value)
                if not batch:
                    continue
                low, high = min(batch), max(batch)
                avg = _average(batch, low, high)
                n = ns[index]
                ns[index] += len(batch)
                if n:
                    weight = len(batch) / ns[index]
                    prev = dst["avg"][index]
                    # 同号用差值避免相加溢出，异号不能先相减。
                    avg = (prev + (avg - prev) * weight if (prev < 0) == (avg < 0)
                           else prev * (1 - weight) + avg * weight)
                    low, high = min(dst["min"][index], low), max(dst["max"][index], high)
                dst["avg"][index], dst["min"][index], dst["max"][index] = avg, low, high
