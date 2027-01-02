"""外部只读接口脱敏。对照只在本次请求中使用，不向客户端提供还原途径。"""

import hmac
import re
from collections import Counter

from pypinyin import lazy_pinyin
from sqlalchemy import select

from . import outbound, pseudonym
from .config import get_settings
from .models import User, Worker

_CONTACT = re.compile("|".join(f"(?P<{k}>{p})" for k, p in outbound._PATTERNS))
_HAN = re.compile(pseudonym._CJK.pattern + "+")
_WORD = "A-Za-z0-9À-ž"
# equipment 字符串由 _equipment_label 在拼接前单独脱敏名称，避免误伤位号。
_FIXED = {"status", "kind", "shift", "unit", "result", "fault_category", "date", "shift_date", "since", "equipment"}


def _normal(s):
    word = " ".join(s.casefold().split())
    compact = word.replace(" ", "")
    return compact if " " in word and _HAN.fullmatch(compact) else word


def _aliases(db):
    names, numbers, people = {}, set(), set()

    def add(value, person):
        word = _normal(value)
        if person:
            people.add(person)
        # 同名的人在人员字段按各自身份区分，正文无法判断时不归给其中任何一个。
        if word and names.setdefault(word, person) != person:
            names[word] = None

    for wid, name, number in db.execute(select(Worker.id, Worker.name, Worker.employee_no)):
        add(name, f"w{wid}")
        if number and number.strip():
            numbers.add(_normal(number))
    for uid, wid, name, login in db.execute(select(User.id, User.worker_id, User.full_name, User.username)):
        person = f"w{wid}" if wid else f"u{uid}"
        add(name, person)
        add(login, person)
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
        for variant in variants:
            if " " in variant:
                for sep in (" ", "", "_", "-", "."):
                    add(variant.replace(" ", sep), person)
    return names, numbers, people


def _pattern(words):
    # 按首字分组，避免扫描长段落时每个位置都遍历整份名册。同一位置先匹配长名字。
    groups = {}
    for word in sorted(words, key=lambda x: (-len(x), x)):
        # PDF 提取的文字里，连续汉字之间常夹着空格或换行。
        tail = ("".join(r"\s*" + c for c in word[1:]) if _HAN.fullmatch(word)
                else re.escape(word[1:]).replace(r"\ ", r"\s+"))
        groups.setdefault(word[0], []).append(tail)
    if not groups:
        return "(?!)"
    alts = (re.escape(k) + "(?:" + "|".join(v) + ")" for k, v in groups.items())
    return "(?:" + "|".join(alts) + ")"


class Mask:
    def __init__(self, db, user_id):
        self.names, numbers, people = _aliases(db)
        words = set(self.names) | numbers
        chinese = {s for s in words if pseudonym._CJK.search(s)}
        digits = {s for s in words if s.isdecimal()}
        latin = words - chinese - digits
        # 文件名常用下划线分隔。位号里的数字不单独当工号，例如 PU-101 中的 101。
        self.people = re.compile(
            rf"{_pattern(chinese)}|(?<![{_WORD}]){_pattern(latin)}(?![{_WORD}])"
            rf"|(?<![{_WORD}.-]){_pattern(digits)}(?![{_WORD}-]|\.\d)", re.I)
        self.latin = latin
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
        word = _normal(term)
        return self.people.search(word) is not None or any(s in word for s in self.latin if len(s) >= 3)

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
