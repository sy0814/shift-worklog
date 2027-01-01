"""设备测点建议。编号只编译一次，各文字字段独立匹配。"""

import re
from collections import defaultdict
from functools import lru_cache
from itertools import islice, product
from typing import NamedTuple
from unicodedata import normalize

from pypinyin import Style, pinyin

# 连续拉丁字母、连续数字各为一词，汉字逐字处理，保留位置判断边界。
_WORD = re.compile(r"[a-zčćžšđ]+|[0-9]+|[^\W_]")
_FAULT = re.compile(r"故障|跳闸|kvar|fault|trip|alarm", re.I)
_RUN = re.compile(r"运行|(?<![a-z])run|\brad\b|radi\b|u radu", re.I)
_SIGNALS = {"run", "fault", "trip", "alarm", "rad", "radi", "kvar"}


def guess_role(kind: str, texts: list[str]) -> str:
    if kind != "bool":
        return "other"
    text = " ".join(texts).replace("_", " ")
    return "fault" if _FAULT.search(text) else "run" if _RUN.search(text) else "other"


def _tokens(text, start=0):
    for match in _WORD.finditer(text, start):
        word = match[0]
        if word.isdecimal():
            word = word.lstrip("0") or "0"
        yield word, match.start(), match.end()


def code_text(text):
    # 保留空格等分隔符，才能判断编号前后的边界。
    return normalize("NFKC", text).lower()


def _identifier(c):
    return (c.isascii() and c.isalnum()) or c in "čćžšđ"


def _boundary(text, start, end):
    if start and _identifier(text[start - 1]):
        return False
    if end == len(text):
        return True
    if _identifier(text[end]):
        # 数字紧跟完整信号词才放行。P1RUN 可以，P1ARUN 有歧义。
        tail = _WORD.match(text, end)
        return text[end - 1].isdecimal() and tail[0] in _SIGNALS
    if text[end - 1].isdecimal() and text[end] in "-._":
        # 连续的分隔符也不能把下级编号变成普通信号。
        pos = end + 1
        while pos < len(text) and text[pos] in "-._":
            pos += 1
        tail = _WORD.match(text, pos)
        # 编号分词不区分分隔符，P-1-2、P-1_2、P-1.2 都可能是分级编号，避免给 P-1 误报。
        if tail and tail[0].isdecimal():
            return False
        if tail and len(tail[0]) == 1 and tail[0].isascii() and tail[0].isalpha():
            # 单字母默认属于设备（P-1-A），仅 .I 和 _I 约定为电流，-I 仍算设备。
            return text[end] in "._" and tail[0] == "i"
    return True


class CodePattern:
    def __init__(self, words):
        self.words = words
        self.anchor = max(words, key=len)
        # KMP 前缀表：重复编号也只需线性扫描，不从每个候选起点重试。
        self.prefix = [0] * len(words)
        for i in range(1, len(words)):
            self.prefix[i] = self._advance(self.prefix[i - 1], words[i])

    def _advance(self, n, word):
        while n and self.words[n] != word:
            n = self.prefix[n - 1]
        return n + (self.words[n] == word)

    def search(self, text: str) -> bool:
        text = code_text(text)
        return self.possible(text) and self.search_tokens(text, list(_tokens(text)))

    def possible(self, text):
        # 最长词和尾词都必须存在；命中还要回到完整分词和边界检查。
        return self.anchor in text and self.words[-1] in text

    def search_tokens(self, text, tokens):
        """一个字段可能包含多个设备编号，索引和各个候选共用同一份分词结果。"""
        n = 0
        for i, (word, _, end) in enumerate(tokens):
            n = self._advance(n, word)
            if n == len(self.words):
                if _boundary(text, tokens[i + 1 - n][1], end):
                    return True
                n = self.prefix[n - 1]
        return False


def code_pattern(code: str) -> CodePattern | None:
    words = [word for word, _, _ in _tokens(code_text(code))]
    return CodePattern(words) if sum(map(len, words)) >= 2 else None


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


_DIGITS = re.compile(r"[0-9]+")
_WORDS = re.compile(r"[A-Z]+|[0-9]+|[\u4e00-\u9fff]+")
_CN_DIGITS = {s: str(i) for i, s in enumerate("零一二三四五六七八九")} | {"〇": "0", "两": "2"}
_CN_SERIAL = re.compile(r"(?<![零〇一二三四五六七八九两十百千万])[零〇一二三四五六七八九两十]+(?=[号#线])")
_ZEROES = re.compile(r"(?<![0-9])0+(?=[0-9])")
_BRACKET = re.compile(r"\(([0-9]+#?)\)")
_AREA_END = re.compile(r"(?:车间|厂房|工段|区域|区|系统)+$")


def _chinese_number(match):
    before, ten, after = match[0].partition("十")
    if not ten:
        return "".join(_CN_DIGITS[c] for c in before)
    if len(before) <= 1 and len(after) <= 1 and after != "十":
        return _CN_DIGITS.get(before, "1") + _CN_DIGITS.get(after, "0")
    return match[0]


def canonical(text):
    """名称、画面、备注按同样的写法比较，保留整段数字。设备编号另走 code_pattern。"""
    text = "".join(normalize("NFKC", text or "").upper().split())
    if "号" in text or "#" in text or "线" in text:
        text = _CN_SERIAL.sub(_chinese_number, text)
        text = re.sub(r"(?<=[0-9])号", "#", text)
    if "0" in text:
        text = _ZEROES.sub("", text)
    return _BRACKET.sub(r"\1", text) if "(" in text else text


def abbreviation_table(items):
    names = defaultdict(list)
    for item in items:
        if name := canonical(item["name"]):
            names[name].append(item["abbr"].upper())
    return sorted(names.items(), key=lambda pair: -len(pair[0]))


def words(text):
    return {_number(w) if w.isdecimal() else w for w in _WORDS.findall(text.upper())}


def area_words(area, abbr):
    """位置号、直接写出的区域字母都取自区域。车间等后缀可有可无。"""
    area = _CN_SERIAL.sub(_chinese_number, normalize("NFKC", area))
    result = words(area)
    area = canonical(area)
    names = {area, _AREA_END.sub("", area), *(_AREA_END.sub("", w) for w in result if not w.isascii())}
    for name in names:
        for variant in initials(name, abbr):
            # 缩写表里的数字不能替代区域中实际写的位置号。
            result.update(w for w in words(variant) if not w.isdecimal())
    return result


# 匹配类型左右紧邻的序号。保留字母、下级号和产线号的歧义，供分级时核对。
_FRONT = re.compile(r"(?<![0-9])([0-9]+)([-_.][0-9]+|[-_.]?[A-Z])?#?$")
_BACK = re.compile(r"#?([0-9]+)([-_.][0-9]+|[-_.]?[A-Z])?#?")
_VARIANT = re.compile(r"[-_.]?[A-Z]")
_LABEL_LETTER = re.compile(r"[-_.]?[A-Z](?![A-Z])")
_LABEL_NUMBER = re.compile(r"([0-9]+)([-_.][0-9]+[A-Z]?|[-_.]?[A-Z](?![A-Z]))?(#?)")


class DeviceName(NamedTuple):
    kinds: set[str]
    number: str | None
    kind: str
    extra: set[str]
    variant: bool


def device_name(name, abbr):
    name = canonical(name)
    after_kind = None
    for kind, codes in abbr:
        pos = name.find(kind)
        while pos >= 0:
            left, right = name[:pos], name[pos + len(kind):]
            front = _FRONT.search(left)
            if front:
                # 「前脱矿9#渣浆泵」两边都在表里时，9# 优先修饰右边的类型。
                extra = set(_DIGITS.findall(left[:front.start()])) | set(_DIGITS.findall(right))
                return DeviceName(set(codes), front[1], kind, extra, bool(front[2] or _VARIANT.match(right)))
            if after_kind is None and (back := _BACK.match(right)):
                tail = right[back.end():]
                extra = set(_DIGITS.findall(left)) | set(_DIGITS.findall(tail))
                after_kind = DeviceName(set(codes), back[1], kind, extra, bool(back[2] or _VARIANT.match(tail)))
            pos = name.find(kind, pos + 1)
    if after_kind:
        return after_kind

    # 没有填表的类型沿用拼音首字母（含多音字）。有明确的 # 时也认前面的车间文字。
    front = re.fullmatch(r"(.*?)([0-9]+)([-_.][0-9]+|[-_.]?[A-Z])?#([^0-9]+)", name)
    back = _FRONT.search(name)
    if front:
        left, number, suffix, kind = front.groups()
    elif back and back.start():
        left, number, suffix, kind = "", back[1], back[2], name[:back.start()]
    elif back and back[2]:
        return DeviceName(set(), back[1], "", set(), True)
    elif simple := re.fullmatch(r"([0-9]+)([-_.][0-9]+|[-_.]?[A-Z](?=[\u4e00-\u9fff]))?([^0-9]+)", name):
        left, number, suffix, kind = "", *simple.groups()
    else:
        return DeviceName(set(), None, "", set(), False)
    full_kind = kind
    kinds = initials(full_kind, abbr)
    # 只剥离明确的附注；完整类型的首字母仍可用。
    kind = re.sub(r"\(备用\)$|(?<=泵)电机$", "", kind)
    letter = re.search(r"(?<=[\u4e00-\u9fff])[-_.]?[A-Z]+$", kind)
    if letter:
        kind = kind[:letter.start()]
    if kind != full_kind:
        kinds.update(initials(kind, abbr))
    return DeviceName(kinds, number, kind, set(_DIGITS.findall(left)), bool(suffix or letter))


def parse_name(name, abbreviations=()):
    if abbreviations and isinstance(abbreviations[0], dict):
        abbreviations = abbreviation_table(abbreviations)
    parsed = device_name(name, abbreviations)
    return parsed.kinds, parsed.number


def contains_name(text, name):
    # 「9#泵」不能命中「19#泵」，「泵9」不能命中「泵90」。
    start = text.find(name)
    while start >= 0:
        end = start + len(name)
        if not (name[0].isdigit() and start and text[start - 1].isdigit()
                or name[-1].isdigit() and end < len(text) and text[end].isdigit()):
            return True
        start = text.find(name, start + 1)
    return False


def conflicting_label(label, name, abbr):
    """台账缺另一台时也核对明确的序号和类型。电流、温度等无关的数字不作序号。"""
    if not name.number:
        return False
    for m in _LABEL_NUMBER.finditer(label):
        number, variant, marked = m.groups()
        tail = label[m.end():]
        before = label[:m.start()].rstrip("-_.")
        if tail.startswith("线") and name.extra:
            if number not in name.extra:
                return True
            continue
        if name.kind and tail.startswith(name.kind):
            rest = tail[len(name.kind):]
            if _LABEL_LETTER.match(rest):
                return True
        elif marked and name.kind:
            if before.endswith(name.kind) and _LABEL_LETTER.match(tail):
                return True
            other = next((kind for kind, _ in abbr if tail.startswith(kind)), None)
            if not other and not before.endswith(name.kind):
                other = next((kind for kind, _ in abbr if before.endswith(kind)), None)
            if other and other != name.kind:
                return True
        elif not marked:
            if not ((name.kind and before.endswith(name.kind)) or before.endswith(tuple(name.kinds))):
                continue
        if number != name.number or variant and variant not in ("_I", ".I"):
            return True
    return False
