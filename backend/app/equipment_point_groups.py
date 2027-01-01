"""按来源、位号分组，在本机从台账、备注和画面找关联依据。"""

import re
from collections import Counter, defaultdict
from functools import lru_cache
from typing import NamedTuple

from pypinyin import Style, lazy_pinyin

from .equipment_point_match import (
    _number, _tokens, abbreviation_table, area_words, canonical, code_pattern, code_text,
    conflicting_label, contains_name, device_name, guess_role, initials as initials, parse_name as parse_name, words,
)

_ISA = re.compile(r"^([FLPTADWSV][A-Z]{0,2}[TIESCQ])[-_]?\d+[A-Z]?(?=[-_.]|$)", re.I | re.ASCII)
_DIGITS = re.compile(r"[0-9]+")
_SEP = re.compile(r"[-_.\s]+")
_SERIAL = re.compile(r"(?<![0-9])([0-9]+)([A-Z]|[-_.]+(?:[A-Z]|[0-9]+[A-Z]?))?$")
_BRANCH = re.compile(r"[_.][-_.]*([0-9]+[A-Za-z]?|[A-Za-z])(?=[_.-]|$)")
_DASH_SIGNAL = re.compile(r"(?<=[0-9])-([^-]+)$")
_SERIAL_END = re.compile(r"(?<=[A-Z])[-_]?([0-9]+)$")
_ORDER = ("linked", "screen", "code", "abbr", "comment")


def split(item_id: str) -> tuple[str, str]:
    match = _ISA.match(item_id)
    if match:
        return match[0], item_id[match.end():].lstrip("-_.")
    for part in re.finditer(r"[^_.]+", item_id):
        if _DIGITS.search(part[0]):
            end = part.end()
            signal = _DASH_SIGNAL.search(part[0])
            if signal and len(signal[1]) > 1 and signal[1].lower() in _SUFFIX:
                end = part.start() + signal.start()
                return item_id[:end], item_id[end + 1:]
            # 位置号在类型之前、序号单独一段（WTK-88SB_03）。
            if part[0][-1].isalpha() and (serial := re.match(r"_[0-9]+[a-zA-Z]?(?=[_.]|$)", item_id[end:])):
                end += serial.end()
            return item_id[:end], item_id[end:].lstrip("_.")
    return item_id, ""


# 中文原词用于名称和备注，首字母只按完整后缀段识别。
_TERMS = {
    "status": ("状态字 状态码 状态", "status state statusword"),
    "fault": ("故障 故障反馈 故障信号 跳闸 报警", "fault trip alarm kvar"),
    "run": ("运行 运行反馈 运行信号 运转", "run running rad radi"),
    "total": ("累计 累积 累计量 累计流量", "acc total totalizer accumulated"),
    "instant": ("瞬时 瞬时量 瞬时流量", "instant instantaneous"),
    "current": ("电流 电流显示 电流反馈", "current amps amp struja"),
    "speed": ("转速 速度 频率 频率反馈 频率显示 转速反馈", "speed rpm freq frequency brzina frekvencija"),
    "power": ("功率 有功功率 功率显示", "power kw snaga"),
    "level": ("液位 料位 水位", "level nivo"),
    "pressure": ("压力 压强", "pressure press pritisak"),
    "temperature": ("温度 测温", "temp temperature temperatura"),
    "vibration": ("振动 震动 振幅", "vibration vib vibracije"),
    "flow": ("流量", "flow protok"),
}
_SUFFIX = {"i": "current"}
_TEXT = {}
for _q, (_zh, _en) in _TERMS.items():
    for _word in _zh.split():
        _SUFFIX[_word] = _q
        _SUFFIX["".join(lazy_pinyin(_word, style=Style.FIRST_LETTER))] = _q
    _SUFFIX.update(dict.fromkeys(_en.split(), _q))
    _TEXT[_q] = re.compile(_zh.replace(" ", "|") + r"|\b(?:" + _en.replace(" ", "|") + r")\b", re.I)
_UNITS = {unit: q for q, units in {
    "current": "a ma ka", "power": "w kw mw", "pressure": "pa kpa mpa bar mbar",
    "temperature": "℃ °c", "speed": "rpm r/min hz m/s", "vibration": "mm/s",
    "flow": "m3/h m³/h l/min l/s t/h kg/h", "total": "m³ m3 kwh", "level": "m cm mm",
}.items() for unit in units.split()}
_INSTRUMENT = dict(F="flow", L="level", P="pressure", T="temperature", V="vibration", S="speed")


def quantity(texts, suffix, prefix, unit, kind):
    """texts 仅传备注、别名。分开处理位号，避免把后缀内的子串当成信号。"""
    # 没有序号时 split 保留整个位号；DEMO_RUN 仍可按完整信号词识别。
    tags = _SEP.split((suffix or ("" if _DIGITS.search(prefix) else prefix)).lower())
    isa = _ISA.match(prefix)
    if isa and isa[1].upper().startswith("F"):
        if "acc" in tags:
            return "total"
        if "ais" in tags:
            return "instant"
    text = " ".join(t for t in texts if t).replace("_", " ")
    signals = {_SUFFIX[t] for t in tags if t in _SUFFIX}
    if "status" in signals or _TEXT["status"].search(text):
        return "status"
    # 「累计运行时间」也不能当作普通运行信号一键勾选。
    if "total" in signals or _TEXT["total"].search(text):
        return "total"
    role = guess_role(kind, [text, *signals])
    if role != "other":
        return role
    for q, pattern in _TEXT.items():
        if q in ("status", "total"):
            continue
        if q in signals or pattern.search(text):
            return q
    if isa and isa[1][0].upper() in _INSTRUMENT:
        return _INSTRUMENT[isa[1][0].upper()]
    return _UNITS.get((unit or "").strip().lower(), "other")


def point_quantity(point, prefix, suffix):
    texts = [t for t in (point["alias"], *point["name"].values()) if t != point["item_id"]]
    return quantity(texts, suffix, prefix, point["unit"], point["kind"])


class Tag(NamedTuple):
    number: str | None
    kind: str
    extra: set[str]
    matches: set[int]
    covered: set[int]
    variant: bool
    loop: bool


class PointFacts(NamedTuple):
    codes: frozenset[int]
    comments: frozenset[str]
    screens: frozenset[str]


class Evidence:
    """每条明确的依据各自保留指向；不能让另一个点的好备注抵消当前点的冲突。"""

    def __init__(self, tag, linked):
        self.hits = {"abbr": tag.matches}
        # 区域、类型、序号同时指向了另一台时，即使编号命中也要人工核对。
        self.owners = [tag.covered] if tag.extra and tag.covered and not tag.variant else []
        self.labels = []
        self.direct = set()
        self.add(linked, "linked")

    def add(self, ids, reason, *, distinct=False):
        if not ids:
            return
        # 同名设备可以靠其他依据区分，两个不同的编号或关联则已明确指向多台。
        self.owners.append(() if (distinct or reason == "linked") and len(ids) > 1 else ids)
        self.hits[reason] = self.hits[reason] | ids if reason in self.hits else ids

    def add_codes(self, ids, reason):
        self.add(ids, reason, distinct=True)
        if reason != "screen":
            self.direct.update(ids)

    def conflict(self, eid, name, abbr):
        return (any(eid not in ids for ids in self.owners)
                or any(conflicting_label(label, name, abbr) for label in self.labels))


class Index:
    """同一请求只建一次索引。候选截断和设备可见性过滤都放在竞争判定之后。"""

    def __init__(self, equipment, items=()):
        self.equipment = {e["id"]: e for e in equipment}
        self.codes = defaultdict(list)
        self.numbered = defaultdict(lambda: defaultdict(set))
        self.unnumbered = defaultdict(lambda: defaultdict(set))
        self.plants, self.serials = defaultdict(set), defaultdict(set)
        self.shared = set()
        self.types = defaultdict(list)
        lengths, digits = set(), {0}
        self.names, self.labels, self.areas, self.known = {}, {}, {}, {}
        self.patterns = {}
        abbr = self.abbr = abbreviation_table(items)
        reserved = {code: name for name, codes in abbr for code in codes}
        area_cache = {}
        counts = Counter()
        for eid, e in self.equipment.items():
            if e["company_shared"]:
                self.shared.add(eid)
            else:
                self.plants[e["plant_id"]].add(eid)
            pattern = code_pattern(e["code"])
            if pattern:
                self.patterns[eid] = pattern
                counts.update(set(pattern.words))
            zh = e["name"].get("zh") or ""
            parsed = self.names[eid] = device_name(zh, abbr)
            self.serials[parsed.number].add(eid)
            for kind in parsed.kinds:
                # 已明确指定含义的缩写不能再由同首字母的另一种设备抢占。
                if kind in reserved and reserved[kind] not in canonical(zh):
                    continue
                self.types[kind, parsed.number].append(eid)
                lengths.add(len(kind))
                digits.add(len(kind) - len(kind.rstrip("0123456789")))
            names = {canonical(t) for t in e["name"].values() if t}
            if parsed.kind and parsed.number:
                # 画面经常只写类型和序号，省略台账名称中的车间、备用等字样。
                names.update((parsed.number + "#" + parsed.kind, parsed.kind + parsed.number))
            self.labels[eid] = names - {""}
            for name in self.labels[eid]:
                digit = _DIGITS.search(name)
                if digit:
                    self.numbered[digit[0]][name].add(eid)
                else:
                    self.unnumbered[name[0]][name].add(eid)
            area = self.areas[eid] = set()
            for text in e["area"].values():
                if text:
                    if text not in area_cache:
                        area_cache[text] = area_words(text, abbr)
                    area.update(area_cache[text])
            self.known[eid] = words(e["code"]) | area
        for ids in self.plants.values():
            ids.update(self.shared)
        # 同名的一组设备只建一次集合，可直接比较不同备注和画面各自命中了谁。
        for table in (self.numbered, self.unnumbered):
            for names in table.values():
                for name, ids in names.items():
                    names[name] = frozenset(ids)
        # 先按编号中最少见的词查，再由 code_pattern 判断边界。
        for eid, pattern in self.patterns.items():
            self.codes[min(pattern.words, key=counts.get)].append((eid, pattern))
        # 编号开头相同就从该词首次出现处开始分词，仍在原文判断边界。
        # 数字可能补零，不能从中间截断。
        heads = {p.words[0] for p in self.patterns.values()}
        head = heads.pop() if len(heads) == 1 else ""
        self.code_head = "" if head.isdecimal() else head
        self.lengths = sorted(lengths, reverse=True)
        self.digits = sorted(digits, reverse=True)

    def _local(self, ids, plant_id):
        pool = self.plants.get(plant_id, self.shared)
        return ids if len(pool) == len(self.equipment) else ids & pool

    def _type_match(self, stem, number, plant_id, variant):
        for size in self.lengths:
            if size > len(stem):
                continue
            kind = stem[-size:]
            ids = self.types.get((kind, number))
            if not ids:
                continue
            extra = stem[:-size]
            # 不能从别的类型里截出末尾几个字母。连写的区域须能核实。
            pool = self.plants.get(plant_id, self.shared)
            matches = {eid for eid in ids if eid in pool
                       and (not extra or not extra[-1].isalpha() or extra in self.areas[eid])}
            if matches:
                identifiers = words(extra)
                covered = {eid for eid in matches if identifiers <= self.areas[eid]}
                return Tag(number, kind, identifiers, matches, covered, variant, False)
        return None

    def _tag(self, prefix, plant_id):
        """仪表回路号不参与序号比较。缩写可含数字，先试较长的类型。"""
        prefix = prefix.upper()
        if _ISA.fullmatch(prefix):
            return Tag(None, "", set(), set(), set(), False, True)
        serial = _SERIAL.search(prefix)
        if not serial:
            return Tag(None, "", set(), set(), set(), False, False)
        variant = bool(serial[2])
        if variant and self.digits[0] and serial[2][1:].isdecimal():
            # 若表中明确有 DP1，DP1_09 / DP1-09 的 1 是类型的一部分。
            explicit = self._type_match(prefix[:serial.end(1)], _number(serial[2][1:]), plant_id, False)
            if explicit:
                return explicit
        for n in self.digits:
            if n >= len(serial[1]):
                continue
            stem = prefix[:serial.start() + n].rstrip("-_.")
            number = _number(serial[1][n:])
            if match := self._type_match(stem, number, plant_id, variant):
                return match
        return Tag(_number(serial[1]), "", set(), set(), set(), variant, False)

    def _code_ids(self, text, plant_id):
        raw = code_text(text)
        start = raw.find(self.code_head)
        if not self.codes or start < 0:
            return frozenset()
        tokens = list(_tokens(raw, start))
        pool = self.plants.get(plant_id, self.shared)
        return frozenset(eid for word in {w for w, _, _ in tokens} for eid, pattern in self.codes.get(word, ())
                         if eid in pool and pattern.possible(raw) and pattern.search_tokens(raw, tokens))

    def _facts(self, point, tag, plant_id, screens):
        item = point["item_id"]
        codes = self._code_ids(item, plant_id)
        if tag.loop and (loop := _ISA.match(item)) and re.match(r"[-_.][A-Za-z](?:[-_.]|$)", item[loop.end():]):
            # 仪表回路号后面的 -N 等信号段不属于设备编号。
            codes |= self._code_ids(loop[0], plant_id)
        comments = {point["alias"], *point["name"].values()} - {None, "", item}
        return PointFacts(codes, frozenset(comments), frozenset(screens.get(point["id"], ())))

    def _label(self, text, reason, evidence, plant_id):
        evidence.add_codes(self._code_ids(text, plant_id), reason)
        label = canonical(text)
        evidence.labels.append(label)
        numbered = False
        for key in set(_DIGITS.findall(label)):
            for name, ids in self.numbered.get(key, {}).items():
                if contains_name(label, name):
                    local = self._local(ids, plant_id)
                    evidence.add(local, reason)
                    numbered |= bool(local)
        if not numbered and (reason == "screen" or not _DIGITS.search(label)):
            for char in set(label):
                for name, ids in self.unnumbered.get(char, {}).items():
                    # 备注中的单字（如「泵」）不足以单独指认没有序号的设备。
                    if (reason == "screen" or len(name) > 1) and name in label:
                        evidence.add(self._local(ids, plant_id), reason)

    def _evidence(self, tag, facts, linked, plant_id):
        evidence = Evidence(tag, linked)
        for point in facts:
            evidence.add_codes(point.codes, "code")
            for text in point.comments:
                self._label(text, "comment", evidence, plant_id)
            for text in point.screens:
                self._label(text, "screen", evidence, plant_id)
        return evidence

    def _ranked(self, prefix, tag, evidence, plant_id):
        """每次取并列第一的设备。按原有依据的先后逐项比较，最后比较区域等标识是否齐全。"""
        remaining = self.plants.get(plant_id, self.shared)
        if tag.number:
            remaining = remaining & (self.serials[tag.number] | self.serials[None])
        while remaining:
            tier, why = remaining, []
            for key in _ORDER:
                ids = evidence.hits.get(key)
                if ids and (preferred := tier & ids):
                    tier = preferred
                    why.append(key)
            if not why:
                return
            if "abbr" in why:
                covered = tier & tag.covered
            else:
                identifiers = words(prefix)
                covered = {eid for eid in tier if identifiers <= self.known[eid]}
            if covered:
                yield covered, why, True
            if tier != covered:
                yield tier - covered, why, False
            remaining = remaining - tier

    def _unchecked(self, tag, eid):
        name = self.names[eid]
        # 产线号还须出现在位号里；位号中的位置号只能由区域核对，不能用编号凑齐。
        return (tag.variant or name.variant or not name.extra <= tag.extra
                or any(w.isdecimal() and w not in self.areas[eid] for w in tag.extra))

    def suggest(self, group, plant_id, screens, allowed=None):
        prefix, points = group["prefix"], group["points"]
        tag = self._tag(prefix, plant_id)
        linked = {eid for point in points for eid in point["linked"]}
        facts = {self._facts(p, tag, plant_id, screens) for p in points}
        evidence = self._evidence(tag, facts, linked, plant_id)
        best, candidates = None, []
        for rank, (ids, why, covered) in enumerate(self._ranked(prefix, tag, evidence, plant_id)):
            if not rank and len(ids) == 1:
                eid = next(iter(ids))
                checked = covered or ("code" in why and words(prefix) <= self.known[eid])
                if (checked and (allowed is None or eid in allowed)
                        and (why != ["abbr"] or len(tag.kind) >= 2)
                        and not self._unchecked(tag, eid) and not evidence.conflict(eid, self.names[eid], self.abbr)
                        and not any(p["hidden_links"] for p in points)):
                    best = eid
            for eid in sorted(ids if allowed is None else ids & allowed):
                candidates.append(dict(equipment_id=eid, why=why))
                if len(candidates) == 8:
                    return best, candidates
        return best, candidates

    def _possible(self, eid, point, screens):
        """当前设备没有同组关联或缩写依据时，先排除连名称、编号都不可能命中的点。"""
        pattern = self.patterns.get(eid)
        if pattern and pattern.possible(code_text(point["item_id"])):
            return True
        for text in (point["alias"], *point["name"].values(), *screens.get(point["id"], ())):
            if text:
                if pattern and pattern.possible(code_text(text)):
                    return True
                label = canonical(text)
                if any(name in label for name in self.labels[eid]):
                    return True
        return False

    def _grade(self, prefix, tag, facts, linked, plant_id, eid, ranks):
        evidence = self._evidence(tag, (facts,), linked, plant_id)
        # 缩写和同组关联固定。其余三项命中的设备集合一致时，竞争结果一样；
        # 文字中也可能有台账未收录的其他序号，仍需逐点检查。
        key = (evidence.hits.get("code"), evidence.hits.get("comment"), evidence.hits.get("screen"))
        if key not in ranks:
            why = [k for k in _ORDER if eid in evidence.hits.get(k, ())]
            if not why:
                return None, [], False, False
            if "abbr" in why and tag.extra and eid in tag.covered:
                why.append("area")
            first, _, _ = next(self._ranked(prefix, tag, evidence, plant_id))
            high = ("code" in why or "area" in why) and not self._unchecked(tag, eid)
            ranks[key] = why, high, first == {eid}
        why, high, unique = ranks[key]
        conflict = not unique or evidence.conflict(eid, self.names[eid], self.abbr)
        return "high" if high and not conflict else "maybe", why, conflict, eid in evidence.direct

    def suggest_one(self, group, plant_id, screens, eid, links):
        """单台逐点判定。只共享同前缀的关联，备注、画面、完整编号各点单独核对。"""
        prefix, points = group["prefix"], group["points"]
        tag = self._tag(prefix, plant_id)
        name = self.names[eid]
        if tag.number and name.number and tag.number != name.number:
            # 整组序号已排除当前设备，无需再逐点给其他设备打分。仅保留旧页面的完整编号判断。
            pattern = self.patterns.get(eid)
            for p in points:
                direct = (pattern is not None and p["quantity"] not in ("status", "total")
                          and any(pattern.search(t) for t in (p["item_id"], p["alias"], *p["name"].values()) if t))
                p.update(match=None, why=[], conflict=False, quick=False, suggested=direct)
            return
        linked = {other for p in points for other in links.get(p["id"], ())}
        shared = eid in linked or eid in tag.matches
        ranks = {}

        # 同组的多种信号常共用画面和三语备注。仅在本组内缓存最近的相同证据。
        @lru_cache
        def grade(facts):
            return self._grade(prefix, tag, facts, linked, plant_id, eid, ranks)

        for p in points:
            if not shared and not self._possible(eid, p, screens):
                p.update(match=None, why=[], conflict=False, quick=False, suggested=False)
                continue
            match, why, conflict, direct = grade(self._facts(p, tag, plant_id, screens))
            safe = p["quantity"] not in ("total", "status")
            quick = (match == "high" and safe and not conflict and p["usable"]
                     and not any(other != eid for other in links.get(p["id"], ())))
            p.update(match=match, why=why, conflict=conflict, quick=quick, suggested=quick or (safe and direct))


def group_points(points):
    """来源参与分组。保留点的原始顺序，下级编号单独成组，不继承上级的关联。"""
    groups = {}
    for point in points:
        item = point["item_id"]
        prefix, suffix = split(item)
        branch = _BRANCH.match(item[len(prefix):])
        if branch and branch[1].upper() != "I" and not _ISA.fullmatch(prefix):
            prefix += branch[0]
            suffix = item[len(prefix):].lstrip("_.")
        # 同来源的 ZJB9、ZJB09、ZJB-09、ZJB_09 共用关联，仍展示第一条的原始位号。
        key = point["source"], _SERIAL_END.sub(lambda m: _number(m[1]), prefix.upper())
        if key not in groups:
            groups[key] = dict(key=point["source"] + ":" + prefix.upper(), source=point["source"],
                               source_name=point["source_name"], prefix=prefix, points=[])
        point["quantity"] = point_quantity(point, prefix, suffix)
        groups[key]["points"].append(point)
    return list(groups.values())


def build_groups(equipment, points, abbreviations=(), screens=None, *, allowed=None):
    """批量接口只在输出时筛选可管理设备，且不返回画面文字。"""
    index = Index(equipment, abbreviations)
    groups = group_points(dict(point) for point in points)
    for group in groups:
        plant_id = group["points"][0]["plant_id"]
        group["best"], group["candidates"] = index.suggest(group, plant_id, screens or {}, allowed)
        for i, p in enumerate(group["points"]):
            q = p["quantity"]
            out = {k: p[k] for k in ("id", "item_id", "alias", "name", "unit", "kind", "linked", "hidden_links", "quantity")}
            out["role"] = q if p["kind"] == "bool" and q in ("run", "fault") else "other"
            group["points"][i] = out
    return groups


def suggest_points(equipment, groups, eid, plant_id, links, abbreviations=(), screens=None):
    """点先经 group_points 和画面状态位核对，累计量、状态字一律不进快捷勾选。"""
    index = Index(equipment, abbreviations)
    for group in groups:
        index.suggest_one(group, plant_id, screens or {}, eid, links)
