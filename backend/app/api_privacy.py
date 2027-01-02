"""外部只读接口脱敏。对照只在本次请求中使用，不向客户端提供还原途径。"""

import hmac
import re
import unicodedata
from collections import Counter

from pypinyin import lazy_pinyin
from sqlalchemy import select

from . import outbound, pseudonym
from .config import get_settings
from .models import User, Worker

_CONTACT = re.compile("|".join(f"(?P<{k}>{p})" for k, p in outbound._PATTERNS))
_HAN = re.compile(pseudonym._CJK.pattern + "+")
_PLAIN = str.maketrans("čćšž", "ccsz")
_JOINERS = "_.-"
_SEPARATOR = rf"(?:\s+|[{re.escape(_JOINERS)}])"
_WORD = "A-Za-z0-9À-ž"
# equipment 字符串由 _equipment_label 在拼接前单独脱敏名称，避免误伤位号。
_FIXED = {"status", "kind", "shift", "unit", "result", "fault_category", "date", "shift_date", "since", "equipment"}


def _normal(s):
    word = " ".join(s.casefold().split())
    compact = word.replace(" ", "")
    return compact if " " in word and _HAN.fullmatch(compact) else word


def _spellings(name):
    plain = name.translate(_PLAIN)
    return {name, plain.replace("đ", "dj"), plain.replace("đ", "d")}


def _latin_words(name):
    # 复姓和中间名缩写里也会有连字符、撇号或点。
    words = re.split(r"[- .’']+", name.strip("."))
    if all(word.isalpha() for word in words) and all(
            unicodedata.name(c, "").startswith("LATIN ") for word in words for c in word):
        return words
    return ()


def _add(aliases, value, person):
    word = _normal(value)
    if len(value.strip()) < 2 or word in outbound._GENERIC:
        return
    # 同名的人在人员字段按各自身份区分，正文无法判断时不归给其中任何一个。
    if aliases.setdefault(word, person) != person:
        aliases[word] = None


def _aliases(db):
    names, singles, numbers, people = {}, {}, set(), set()

    for wid, name, number in db.execute(select(Worker.id, Worker.name, Worker.employee_no)):
        person = f"w{wid}"
        people.add(person)  # 即使名字不适合在正文中匹配，人员字段也要有代号。
        _add(names, name, person)
        if number and number.strip():
            numbers.add(_normal(number))
    for uid, wid, name, login in db.execute(select(User.id, User.worker_id, User.full_name, User.username)):
        person = f"w{wid}" if wid else f"u{uid}"
        people.add(person)
        _add(names, name, person)
        login = login.strip()
        if login.isdecimal():  # 改工号后登录名可能还是旧工号
            numbers.add(login)
        else:
            _add(names, login, person)
    for number in numbers:
        if number.isdecimal():  # 显示名也可能与数字登录名相同
            names.pop(number, None)
    for name, person in list(names.items()):
        variants = {name}
        if pseudonym._CJK.search(name):
            family, _, given = pseudonym.pinyin_name(name).partition(" ")
            if given:
                parts = {given}
                if _HAN.fullmatch(name) and len(name) > 2:
                    start = 2 if name.startswith(pseudonym._COMPOUND_SURNAMES) else 1
                    parts.add(" ".join(lazy_pinyin(name[start:])))
                for part in parts:
                    variants.update((f"{family} {part}", f"{part} {family}"))
        elif words := _latin_words(name):
            variants = _spellings(name)
            if " " in name:
                given, family = name.rsplit(" ", 1)
                variants.update(_spellings(f"{family} {given}"))
                # 只拆原有的拉丁字母姓名，不拆中文名生成的拼音。
                for part in words:
                    if len(part) >= 3:
                        for spelling in _spellings(part):
                            _add(singles, spelling, person)
        for variant in variants:
            if " " in variant:
                for sep in (" ", "", *_JOINERS):
                    _add(names, variant.replace(" ", sep), person)
            elif variant != name:
                _add(names, variant, person)
    # 恰好也是完整姓名、登录名或工号的词，正文仍须不分大小写地脱敏。
    parts_only = singles.keys() - names.keys() - numbers
    for part, person in singles.items():
        if part not in numbers:
            _add(names, part, person)
    return names, numbers, people, parts_only


def _pattern(words):
    # 两段姓名共用一个分隔符分支，按实际写法查代号。连写的短一位，仍按原长度排序。
    joined, covered = set(), set()
    for word in words:
        if word.count(" ") == 1:
            forms = {word.replace(" ", sep) for sep in _JOINERS}
            if forms <= words:
                joined.add(word)
                covered.update(forms)
    # 按首字分组，避免扫描长段落时每个位置都遍历整份名册。同一位置先匹配长名字。
    groups = {}
    for word in sorted(words - covered, key=lambda x: (-len(x), x)):
        # PDF 提取的文字里，连续汉字之间常夹着空格或换行。
        sep = _SEPARATOR if word in joined else r"\s+"
        tail = ("".join(r"\s*" + c for c in word[1:]) if _HAN.fullmatch(word)
                else re.escape(word[1:]).replace(r"\ ", sep))
        groups.setdefault(word[0], []).append(tail)
    if not groups:
        return "(?!)"
    alts = (re.escape(k) + "(?:" + "|".join(v) + ")" for k, v in groups.items())
    return "(?:" + "|".join(alts) + ")"


class Mask:
    def __init__(self, db, user_id):
        self.names, numbers, people, self.parts_only = _aliases(db)
        words = set(self.names) | numbers
        chinese = {s for s in words if pseudonym._CJK.search(s)}
        digits = {s for s in words if s.isdecimal()}
        latin = words - chinese - digits
        # 文件名常用下划线分隔。位号里的数字不单独当工号，例如 PU-101 中的 101。
        self.people = re.compile(
            rf"{_pattern(chinese)}|(?<![{_WORD}]){_pattern(latin)}(?![{_WORD}])"
            rf"|(?<![{_WORD}.-]){_pattern(digits)}(?![{_WORD}-]|\.\d)", re.I)
        self.short = {n for n in numbers if n.isdecimal() and len(n) < 3 and n not in self.names}
        key = hmac.digest(get_settings().secret_key.encode(), f"api:{user_id}".encode(), "sha256")
        # 在整份名册里决定短码长度。相同前缀双方都用长码，与查询顺序无关。
        hashes = {p: hmac.digest(key, p.encode(), "sha256").hex() for p in people}
        counts = Counter(h[:16] for h in hashes.values())
        self.codes = {p: "NAME_" + (h[:16] if counts[h[:16]] == 1 else h) for p, h in hashes.items()}
        self.reported = set(self.codes.values())

    def worker(self, worker_id):
        return self.codes[f"w{worker_id}"]

    def forbidden(self, term):
        # 按整词判断：名册里有 Ana 时，stanica、kanal 这些词照样能搜。
        return self.people.search(_normal(term)) is not None

    def _matches(self, s):
        matches = list(_CONTACT.finditer(s))
        if "_" in s:
            # 文件名也要识别下划线旁的电话、MAC 等。保留原文匹配，邮箱本身也可能有下划线。
            matches.extend(_CONTACT.finditer(s.replace("_", "!")))
        matches.extend(self.people.finditer(s))
        for m in sorted(matches, key=lambda x: (x.start(), -x.end())):
            kind = m.lastgroup
            if kind == "IPSIX":
                if not outbound._ip(m[0]):
                    continue
                kind = "IP"
            if kind:
                yield m, outbound._PLACEHOLDER[kind]
                continue
            word = _normal(m[0])
            if word in self.parts_only and not m[0][0].isupper():
                continue
            if word in self.short and not s[:m.start()].endswith(outbound._LABELS):
                continue
            code = self.codes.get(self.names.get(word))
            yield m, code or outbound._PLACEHOLDER["NAME" if word in self.names else "NO"]

    def excerpt(self, s, start, size):
        # 工具截取正文时不切开姓名或联系方式，完整的匹配留给出口统一处理。
        end = start + size
        if start or len(s) > end:
            for m, _ in self._matches(s):
                if m.start() < start < m.end():
                    start = m.start()
                if m.start() < end < m.end():
                    end = m.end()
        return s[start:end]

    def text(self, s):
        if not s or s in self.reported:
            return s
        out, pos = [], 0
        for m, replacement in self._matches(s):
            if m.start() >= pos:
                out.extend((s[pos:m.start()], replacement))
            pos = max(pos, m.end())
        return "".join(out) + s[pos:]

    def clean(self, value, field=None):
        if isinstance(value, dict):
            if field == "faults_by_part":  # 只有这里的键是业务文字，脱敏后重名的部件合计。
                counts = Counter()
                for name, count in value.items():
                    counts[self.text(name)] += count
                return dict(counts)
            return {k: v if k == "code" and "plant_id" in value else self.clean(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.clean(x, field) for x in value]
        if isinstance(value, str) and field not in _FIXED:
            return self.text(value)
        return value
