"""按台账草稿预览线缆编号，不改原数据。网页和 AI 新增线共用 tests/data/cable_naming_cases.json。"""

import re
from collections import Counter

from . import topology
from .topology import s

KINDS = {"outdoor": "FOUT", "intercabinet": "FCAB", "patch": "FPAT", "ethernet": "ETH", "other": "MISC"}
WORD = re.compile(r"[A-Za-z][A-Za-z0-9]{0,19}")
CODE = re.compile(r"[A-Z][A-Z0-9]{0,5}")
NUMBER = re.compile(r"([A-Za-z][A-Za-z0-9]{0,19}-[A-Za-z][A-Za-z0-9]{0,5})-([0-9]+)")
WORDS = {"磨矿": "Grinding", "浮选": "Flotation", "压滤": "Dewatering", "脱水": "Dewatering",
         "破碎": "Crushing", "碎矿": "Crushing", "尾矿": "Tailings", "中间矿": "OreBin",
         "铜精矿": "CuConcentrate", "水处理": "WaterTreatment", "化验": "Laboratory", "调度": "Dispatch"}


def default_word(area: str) -> str:
    word = next((v for k, v in WORDS.items() if k in area), "")
    m = re.match(r"([一二三四五六七八九十]+|[0-9]+)车间", area)
    if not word or not m:
        return word
    n = m[1]
    if not n.isdigit():
        digits = "零一二三四五六七八九"
        tens, sep, ones = n.partition("十")
        if len(tens) > 1 or len(ones) > 1:
            return word
        n = str((digits.find(tens or "一") * 10 + digits.find(ones)) if sep else digits.find(n))
    return word + (n if n != "1" else "")


def kind(t: str) -> str:
    if "室外光缆" in t:
        return "outdoor"
    if "光缆" in t and "柜间" in t:
        return "intercabinet"
    if "网线" in t:  # 先认网线：「网线跳线」不是光纤
        return "ethernet"
    return "patch" if "跳线" in t else "other"


def valid_shape(rule) -> bool:
    return (isinstance(rule, dict) and isinstance(rule.get("areas"), dict)
            and isinstance(rule.get("kinds"), dict) and rule["kinds"].keys() == KINDS.keys()
            and all(isinstance(v, str) for part in ("areas", "kinds") for v in rule[part].values()))


def _digits(n: str) -> str:
    return n.lstrip("0") or "0"


def _natural(item: dict):
    # 同号靠稳定排序保留表内顺序。按有效位数比较，长数字也不用转 int。
    return (not item["old"], [(len(_digits(x)), _digits(x)) if i % 2 else x
                              for i, x in enumerate(re.split("([0-9]+)", item["old"].lower()))])


def maxima(data: dict) -> dict:
    # 包括没有设备的行和旧标签，避免把现场仍在用的号分给别人。
    top = {}
    for row in topology.rows(data, "links"):
        for number in [s(row.get("线缆编号")), *topology.previous_cables(row)]:
            if m := NUMBER.fullmatch(number):
                p, n = m[1].lower(), _digits(m[2])
                top[p] = max(top.get(p, "0"), n, key=lambda x: (len(x), x))
    return top


def allocate(top: dict, prefix: str) -> str:
    key = prefix.lower()
    n = top.get(key, "0")
    # 十进制进位，不限制导入编号的位数。
    head = n.rstrip("9")
    top[key] = (head[:-1] + str(int(head[-1]) + 1) if head else "1") + "0" * (len(n) - len(head))
    return prefix + "-" + top[key].zfill(3)


def _history(row: dict, old: str, new: str) -> str:
    seen, out = {new.lower(), ""}, []
    for number in [*topology.previous_cables(row), old]:
        if number.lower() not in seen:
            seen.add(number.lower())
            out.append(number)
    return "\n".join(out)


def preview(data: dict, naming: dict | None) -> dict:
    net = topology.Network(data)
    rows = topology.rows(data, "links")
    rule = naming if naming is not None else data.get("cableNaming", {"areas": {}, "kinds": KINDS})
    options = data.get("options") or {}
    areas = [*options.get("区域", []), *(d.get("区域") for d in topology.rows(data, "devices"))]
    words = {a: rule["areas"].get(a, default_word(a) if naming is None else "") for a in map(s, areas) if a}
    codes = dict(rule["kinds"])
    issues, links, checks = [], [], []
    bad_kinds, bad_areas = set(), set()

    def issue(severity, code, sheet, key, value):
        issues.append({"severity": severity, "code": code, "sheet": sheet, "id": key, "value": value})

    for k, code in codes.items():
        problem = "invalid_kind_code" if not CODE.fullmatch(code) else (
            "duplicate_kind_code" if list(codes.values()).count(code) > 1 else "")
        if problem:
            bad_kinds.add(k)
            issue("error", problem, "kinds", k, k)
    uses = Counter(w.lower() for w in words.values() if w)
    for area, word in words.items():
        if word and not WORD.fullmatch(word):
            bad_areas.add(area)
            issue("error", "invalid_word", "areas", area, area)
        elif word and uses[word.lower()] > 1:
            issue("warning", "shared_prefix", "areas", area, area)

    counts = Counter(s(r.get("线缆编号")).lower() for r in rows)
    top, prefixes, pending = maxima(data), {}, []
    for r in rows:
        rid, old, t = r["_id"], s(r.get("线缆编号")), s(r.get("线缆类型"))
        a, b = s(r.get("A端设备")), s(r.get("B端设备"))
        aa, ab = net.area(a) if a else "", net.area(b) if b else ""
        area, k = aa or ab, kind(t)
        item = dict(id=rid, old=old, new=old, previous=s(r.get("原编号")), area_a=aa, area_b=ab,
                    area=area, kind=k, status="skipped", warnings=[])
        links.append(item)
        if not a and not b:
            continue
        warnings = item["warnings"]
        if not aa:
            warnings.append("area_fallback" if ab else "missing_area")
        if k == "other" and t and t != "其他":
            warnings.append("unknown_type")
        if not old and area:
            warnings.append("empty_number")
        elif old and counts[old.lower()] > 1:
            warnings.append("duplicate_old")
        for code in warnings:
            issue("warning", code, "links", rid, t if code == "unknown_type" else old)
        if not area:
            continue
        if not words[area] and area not in bad_areas:
            bad_areas.add(area)
            issue("error", "missing_area_word", "areas", area, area)
        if area in bad_areas or k in bad_kinds:
            item.update(status="blocked", new="")
            continue
        prefix = prefixes[rid] = words[area] + "-" + codes[k]
        m = NUMBER.fullmatch(old)
        if m and m[1].lower() == prefix.lower() and counts[old.lower()] == 1:
            item["status"] = "unchanged"
        else:
            pending.append(item)

    for item in sorted(pending, key=_natural):
        item.update(status="changed", new=allocate(top, prefixes[item["id"]]))

    renamed, groups, labels = {}, Counter(), {}
    for r, item in zip(rows, links):
        if item["status"] == "changed":
            item["previous"] = _history(r, item["old"], item["new"])
            renamed[item["old"].lower()] = item["new"]
        if m := NUMBER.fullmatch(item["new"]):
            p = prefixes.get(item["id"], m[1])
            labels.setdefault(p.lower(), p)
            groups[p.lower()] += 1

    for r in topology.rows(data, "checks"):
        old = s(r.get("线缆编号"))
        if not old:
            continue
        key, rid = old.lower(), r.get("_id")
        if counts[key] != 1:
            issue("warning", "ambiguous_check" if counts[key] else "unmatched_check", "checks", rid, old)
        elif key in renamed:
            checks.append(dict(id=rid, old=old, new=renamed[key]))

    totals = Counter(x["status"] for x in links)
    summary = {k: totals[k] for k in ("changed", "unchanged", "blocked", "skipped")}
    summary.update(total=len(rows), checks_changed=len(checks),
                   groups=[dict(prefix=labels[p], count=n) for p, n in groups.items()])
    return dict(naming=dict(areas=words, kinds=codes), can_apply=not bad_kinds and not bad_areas,
                summary=summary, links=links, checks=checks, issues=issues)
