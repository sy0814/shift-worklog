"""按来源、位号分组，在本机从台账、备注和画面找关联依据。"""

import re
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import islice, product

from pypinyin import Style, lazy_pinyin, pinyin

from .equipment_point_match import _tokens, code_pattern, guess_role

_ISA = re.compile(r"^([FLPTADWSV][A-Z]{0,2}[TIESCQ])[-_]?\d+[A-Z]?(?=[-_.]|$)", re.I | re.ASCII)
_DIGITS = re.compile(r"[0-9]+")
_SEP = re.compile(r"[-_.\s]+")
_WORDS = re.compile(r"[A-Z]+|[0-9]+|[\u4e00-\u9fff]+")


def split(item_id: str) -> tuple[str, str]:
    match = _ISA.match(item_id)
    if match:
        return match[0], item_id[match.end():].lstrip("-_.")
    for part in re.finditer(r"[^_.]+", item_id):
        if _DIGITS.search(part[0]):
            return item_id[:part.end()], item_id[part.end():].lstrip("_.")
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
    role = guess_role(kind, [text, *signals])
    if role != "other":
        return role
    for q, pattern in _TEXT.items():
        if q in signals or pattern.search(text):
            return q
    if isa and isa[1][0].upper() in _INSTRUMENT:
        return _INSTRUMENT[isa[1][0].upper()]
    return _UNITS.get((unit or "").strip().lower(), "other")


def point_quantity(point, prefix, suffix):
    texts = [t for t in (point["alias"], *point["name"].values()) if t != point["item_id"]]
    return quantity(texts, suffix, prefix, point["unit"], point["kind"])


def _number(s):
    return s.lstrip("0") or "0"


@lru_cache(maxsize=4096)
def _letters(char):
    return tuple(dict.fromkeys(x.upper() for x in pinyin(char, style=Style.FIRST_LETTER, heteronym=True)[0]))


def initials(text, abbreviations=()):
    """缩写表按中文名称最长优先替换。每个词最多展开 64 种多音组合。"""
    text = re.sub(r"[\s#＃._-]", "", text).upper()
    options = []
    while text:
        for name, codes in abbreviations:
            if text.startswith(name):
                options.append(codes)
                text = text[len(name):]
                break
        else:
            options.append(_letters(text[0]))
            text = text[1:]
    return {"".join(row) for row in islice(product(*options), 64)} if options else set()


def parse_name(name, abbreviations=()):
    """返回类型首字母集合和去掉前导零的序号。"""
    name = re.sub(r"\s", "", name or "")
    front = re.fullmatch(r"(\d+)[#＃号]?([^\d]+)", name)
    back = re.fullmatch(r"([^\d]+)(\d+)[#＃号]?", name)
    if front:
        number, kind = front.groups()
    elif back:
        kind, number = back.groups()
    else:
        return set(), None
    return initials(kind, abbreviations), _number(number)


def _abbreviations(items):
    names = defaultdict(list)
    for item in items:
        names[item["name"].upper()].append(item["abbr"].upper())
    return sorted(names.items(), key=lambda pair: -len(pair[0]))


def _words(text):
    return [_number(w) if w.isdecimal() else w for w in _WORDS.findall(text.upper())]


def _contains(text, name):
    # 「5#泵」不能命中「15#泵」，「泵5」不能命中「泵50」。
    start = text.find(name)
    while start >= 0:
        end = start + len(name)
        if not (name[0].isdigit() and start and text[start - 1].isdigit()
                or name[-1].isdigit() and end < len(text) and text[end].isdigit()):
            return True
        start = text.find(name, start + 1)
    return False


class Index:
    def __init__(self, equipment, items=()):
        self.equipment = {e["id"]: e for e in equipment}
        self.codes = defaultdict(list)
        self.numbered = defaultdict(list)
        self.unnumbered = defaultdict(list)
        self.types = defaultdict(list)
        lengths = set()
        digits = {0}
        self.numbers = {}
        self.known = {}
        abbr = _abbreviations(items)
        reserved = {item["abbr"].upper(): item["name"].upper() for item in items}
        patterns = {}
        counts = Counter()
        for eid, e in self.equipment.items():
            pattern = code_pattern(e["code"])
            if pattern:
                patterns[eid] = pattern
                counts.update(set(pattern.words))
            kinds, number = parse_name(e["name"]["zh"], abbr)
            self.numbers[eid] = number
            for kind in kinds:
                # 已明确指定含义的缩写不能再由同首字母的另一种设备抢占。
                if kind in reserved and reserved[kind] not in e["name"]["zh"].upper():
                    continue
                self.types[kind, number].append(eid)
                lengths.add(len(kind))
                digits.add(len(kind) - len(kind.rstrip("0123456789")))
            known = _words(e["code"])
            for name in set(e["name"].values()) - {None, ""}:
                name = name.strip().lower()
                if name:
                    # 编号在末尾时，同类设备的名称开头可能全相同，按数字建索引。
                    digit = _DIGITS.search(name)
                    if digit:
                        self.numbered[digit[0]].append((name, eid))
                    else:
                        self.unnumbered[name[0]].append((name, eid))
                    known.extend(_words(name))
            for area in set(e["area"].values()) - {None, ""}:
                known.extend(_words(area))
                for variant in initials(area, abbr):
                    known.extend(_words(variant))
            self.known[eid] = set(known)
        # 先按编号中最少见的词查，最后仍由单台接口的 code_pattern 判断边界。
        for eid, pattern in patterns.items():
            self.codes[min(pattern.words, key=counts.get)].append((eid, pattern))
        self.lengths = sorted(lengths, reverse=True)
        self.digits = sorted(digits, reverse=True)

    def _in_plant(self, eid, plant_id):
        e = self.equipment[eid]
        return e["company_shared"] or e["plant_id"] == plant_id

    def _type_matches(self, prefix, plant_id):
        """缩写可含数字。先试表中较长的类型，再试普通的「字母 + 序号」。"""
        serial = re.search(r"[0-9]+$", prefix)
        if not serial:
            return None, "", ()
        for n in self.digits:
            if n >= len(serial[0]):
                continue
            end = serial.start() + n
            number = _number(prefix[end:])
            for size in self.lengths:
                if size > end:
                    continue
                start = end - size
                kind = prefix[start:end]
                ids = self.types.get((kind, number))
                if not ids:
                    continue
                extra = prefix[:start]
                # 类型前可以有区域和产线号，但不能从别的类型里截取末尾几个字母。
                matches = [eid for eid in ids if self._in_plant(eid, plant_id)
                           and (not extra or not extra[-1].isalpha() or extra in self.known[eid])]
                if matches:
                    return number, extra, matches
        return _number(serial[0]), "", ()

    def _matches(self, text, reason, found):
        text = text.lower()
        for word in {word for word, _, _ in _tokens(text)}:
            for eid, pattern in self.codes.get(word, ()):
                if pattern.search(text):
                    found[eid].add(reason)
        if reason == "code":
            return
        for key in set(_DIGITS.findall(text)):
            for name, eid in self.numbered.get(key, ()):
                if _contains(text, name):
                    found[eid].add(reason)
        if reason == "screen":
            for char in set(text):
                for name, eid in self.unnumbered.get(char, ()):
                    if name in text:
                        found[eid].add(reason)

    def suggest(self, group, plant_id, screens):
        prefix = group["prefix"].upper()
        found = defaultdict(set)
        branches = set()
        for point in group["points"]:
            for eid in point["linked"]:
                if eid in self.equipment:
                    found[eid].add("linked")
            self._matches(point["item_id"], "code", found)
            # 紧跟编号的独立数字段也可能是下级编号，不能把它当成普通信号后缀。
            branch = re.match(r"[_.]([0-9]+)(?=[_.-]|$)", point["item_id"][len(prefix):])
            if branch:
                branches.add(_number(branch[1]))
            for text in {point["alias"], *point["name"].values()} - {None, "", point["item_id"]}:
                self._matches(text, "comment", found)
            for text in screens.get(point["id"], ()):
                self._matches(text, "screen", found)

        # 仪表回路号后的 -N 等段不是设备编号的一部分。
        if _ISA.fullmatch(prefix):
            self._matches(prefix, "code", found)
        number, extra, matches = self._type_matches(prefix, plant_id)
        for eid in matches:
            found[eid].add("abbr")

        ranked = []
        order = ("linked", "screen", "code", "abbr", "comment")
        for eid, reasons in found.items():
            if not self._in_plant(eid, plant_id):
                continue
            if number and self.numbers[eid] and number != self.numbers[eid]:
                continue
            why = [key for key in order if key in reasons]
            # 只有缩写和序号对应时才扣除这部分，其余区域、数字须能在台账里找到。
            identifiers = set(_words(extra if "abbr" in reasons else prefix)) | branches
            covered = identifiers <= self.known[eid]
            score = (tuple(key in reasons for key in order), covered)
            ranked.append((score, eid, why))
        ranked.sort(key=lambda r: r[1])
        ranked.sort(key=lambda r: r[0], reverse=True)
        best = None
        if ranked and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
            (_, covered), eid, why = ranked[0]
            if covered and (why != ["abbr"] or len(prefix[len(extra):].rstrip("0123456789")) >= 2):
                best = eid
        return best, [dict(equipment_id=eid, why=why) for _, eid, why in ranked[:8]]


def build_groups(equipment, points, abbreviations=(), screens=None):
    """points 按原始顺序，来源参与分组；screen 依据不携带画面文字。"""
    index = Index(equipment, abbreviations)
    groups = {}
    plants = {}
    for point in points:
        prefix, suffix = split(point["item_id"])
        key = point["source"] + ":" + prefix.upper()
        if key not in groups:
            groups[key] = dict(key=key, source=point["source"], source_name=point["source_name"],
                               prefix=prefix, points=[])
            plants[key] = point["plant_id"]
        q = point_quantity(point, prefix, suffix)
        role = q if point["kind"] == "bool" and q in ("run", "fault") else "other"
        out = {k: point[k] for k in ("id", "item_id", "alias", "name", "unit", "kind", "linked", "hidden_links")}
        groups[key]["points"].append(dict(out, quantity=q, role=role))
    for key, group in groups.items():
        group["best"], group["candidates"] = index.suggest(group, plants[key], screens or {})
    return list(groups.values())
