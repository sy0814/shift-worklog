"""AI 提出的网络拓扑改动 → 检查 → 改好的台账 + 给人核对的清单（纯函数，不碰数据库）。

用户 2026-12-22：可以让 AI 改网络拓扑，但 AI 只提出改动，人点确认才保存（ai_changes.py）。
能改：连线（加、改、删）、新增设备、设备备注 / 别名 / U 位、光缆去向（加、改、删）、现场核对结果。
不能改：删设备、改设备名、改端口配置（影响的线路多，只能在网页上手动做）。
"""

import copy
import re

from . import topology, topology_naming as naming
from .topology import UNKNOWN, Network, s

MAX_CHANGES = 30
MAX_TEXT = 500
# 给 AI 用的英文名 → 台账的列
FIELDS = {
    "link": {"cable": "线缆编号", "a_device": "A端设备", "a_port": "A端端口", "b_device": "B端设备", "b_port": "B端端口",
             "type": "线缆类型", "status": "状态", "note": "备注"},
    "device": {"name": "设备名", "type": "类型", "area": "区域", "cabinet": "柜号", "ports": "端口配置", "note": "备注",
               "alias": "别名", "u_position": "U位"},
    "route": {"from": "起点", "to": "终点", "cores": "光缆 / 芯数", "status": "状态", "note": "说明"},
    "check": {"result": "现场核对结果", "date": "核对日期", "note": "备注"},
}
SHEET = {"link": "links", "device": "devices", "route": "routes", "check": "checks"}
ALLOWED = {("add", "link"), ("update", "link"), ("delete", "link"), ("add", "device"), ("update", "device"),
           ("add", "route"), ("update", "route"), ("delete", "route"), ("update", "check")}
DEVICE_UPDATE = {"note", "alias", "u_position"}
SOURCE = "AI 录入"


class Bad(Exception):
    """这一条改动不行；说明是给 AI 看的（让它改正或去问人）。"""


def _options(data: dict, key: str) -> list[str]:
    return [s(x) for x in (data.get("options") or {}).get(key) or []]


def _pick(data: dict, key: str, value: str) -> str:
    opts = _options(data, key)
    if not opts or value in opts:
        return value
    raise Bad(f"'{value}' is not allowed, use one of: {', '.join(opts)}")


def _device(net: Network, name: str) -> dict:
    """只认唯一对得上的设备；拿不准就报出候选，让 AI 去问，不猜。"""
    if d := net.dev(name):
        return d
    found = net.find_devices(name)
    if len(found) == 1:
        return found[0]
    names = ", ".join(d["设备名"] for d in found[:12])
    raise Bad(f"device '{name}' " + (f"is ambiguous, ask the user which one: {names}" if found else
                                     "is not in the register; add it first (only if the user wants a new device)"))


def _port(net: Network, d: dict, text: str) -> str:
    if text in ("", UNKNOWN, "unknown"):
        return UNKNOWN
    ports = net.ports(d)
    if not ports:
        return text
    if p := net.find_port(d, text):
        return p
    atoms = topology.port_atoms(text)
    if len(atoms) > 1 and all(a in ports for a in atoms):
        return text
    raise Bad(f"{d['设备名']} has no port '{text}'; its ports: {', '.join(ports[:60])}")


def next_cable(net: Network, a_device: str, b_device: str, type: str) -> str:
    """和网页 suggestLinkId 一样。没设过规则的台账仍按 A 端区域最常用的前缀取号。"""
    area = net.area(a_device)
    if rule := net.data.get("cableNaming"):
        word = rule["areas"].get(area or net.area(b_device), "")
        code = rule["kinds"][naming.kind(type)]
        if not type or not naming.WORD.fullmatch(word) or not naming.CODE.fullmatch(code):
            return ""
        return naming.allocate(naming.maxima(net.data), word + "-" + code)
    use, top, width = {}, {}, {}
    for x in net.links:
        m = re.match(r"^([A-Za-z0-9]+-)(\d+)$", s(x.get("线缆编号")))
        if not m:
            continue
        if area and net.area(x.get("A端设备")) == area:
            use[m[1]] = use.get(m[1], 0) + 1
        top[m[1]] = max(top.get(m[1], 0), int(m[2]))
        width[m[1]] = len(m[2])
    if not use:
        return ""
    p = max(use, key=use.get)
    return p + str(top[p] + 1).zfill(width[p])


def _row(data: dict, kind: str, target: str) -> dict:
    """要改 / 删的那一行：按查询结果里的 id；连线也认线缆编号，设备认名字。"""
    rows = topology.rows(data, SHEET[kind])
    if kind == "device":
        return _device(Network(data), target)
    hit = [r for r in rows if r.get("_id") == target]
    if not hit and kind == "link":
        hit = [r for r in rows if s(r.get("线缆编号")).lower() == target.lower()]
        if not hit:
            hit = [r for r in rows if any(n.lower() == target.lower() for n in topology.previous_cables(r))]
    if len(hit) != 1:
        raise Bad(f"{kind} '{target}' " + ("matches several rows, use its id" if hit else "not found; use the id from the search result"))
    return hit[0]


def _ports_key(text) -> list[str]:
    return sorted(topology.port_config(text))


def _new_device(data: dict, net: Network, v: dict) -> dict:
    kind = _pick(data, "设备类型", v.get("type", ""))
    area, name = _pick(data, "区域", v.get("area", "")), v.get("name", "")
    if not kind or not area or not name:
        raise Bad("a new device needs name, type and area")
    if net.dev(name):
        raise Bad(f"device '{name}' already exists")
    if "/" not in name:
        prefix = (data.get("areaPrefix") or {}).get(area, "")
        raise Bad(f"use the full name area/cabinet/device, e.g. {'/'.join(x for x in (prefix, v.get('cabinet', ''), name) if x)}")
    ports = v.get("ports", "")
    if not ports:
        raise Bad("ports missing; ask the user how many ports it has")
    if kind in ("ODF", "交换机"):  # 这两种的端口只能来自设备模板（和网页一样）
        same = [t for t in data.get("templates") or [] if t.get("类型") == kind]
        t = next((t for t in same if _ports_key(t.get("端口配置")) == _ports_key(ports)), None)
        if t is None:
            raise Bad(f"ports of a {kind} must match a template: " + "; ".join(f"{t['名称']} = {t['端口配置']}" for t in same))
        ports = t["端口配置"]
    return {"设备名": name, "别名": v.get("alias", ""), "类型": kind, "区域": area, "柜号": v.get("cabinet", ""),
            "U位": v.get("u_position", ""), "端口配置": ports, "备注": v.get("note", "")}


# 和网页 core.js 的 portMedia、wire.js 的 cableGroup / autoCable 一致，改一边要改另一边。
CABLE_DEFAULT = {
    "patch": "光跳线（接头未记录）", "trunk": "光缆（柜间）", "outdoor": "室外光缆",
    "fiber": "光纤（类型未记录）", "copper": "网线（类别未记录）",
}


def _port_media(d: dict, port: str) -> str:
    atom = next(iter(topology.port_atoms(port)), "")
    m = re.match(r"^[0-9]+口(.*)$", atom)
    label = m[1] if m else atom
    kind = s(d.get("类型"))
    if kind == "ODF" or re.search("光|SFP", label, re.I):
        return "fiber"
    if re.search("电|RJ", label, re.I):
        return "copper"
    if kind == "交换机" and m and atom in topology.port_config(d.get("端口配置")):
        return "copper"
    return ""


def _cable_group(t: str) -> str:
    if re.search(r"网线|Cat\s*[0-9]", t, re.I):
        return "copper"
    if "光" not in t:
        return ""
    if "室外" in t:
        return "outdoor"
    if "光缆" in t:
        return "trunk"
    return "patch" if "跳线" in t else "fiber"


def _auto_cable(net: Network, link: dict, old: dict) -> str:
    a, b = link["A端设备"], link["B端设备"]
    da, db = net.dev(a), net.dev(b)
    if not da or not db:
        raise Bad("device missing, ask the user to check both ends")
    ma, mb = _port_media(da, link["A端端口"]), _port_media(db, link["B端端口"])
    if ma and mb and ma != mb:
        raise Bad("fibre and copper ports conflict, ask the user to check the ports and specify the cable type")
    areas = s(da.get("区域")), s(db.get("区域"))
    cabinets = s(da.get("柜号")), s(db.get("柜号"))
    if (ma or mb) != "fiber":
        group = "copper"
    elif not all(areas):
        group = "fiber"
    elif areas[0] != areas[1]:
        group = "outdoor"
    elif not all(cabinets):
        group = "fiber"
    else:
        group = "patch" if cabinets[0] == cabinets[1] else "trunk"

    def fits(t: str) -> bool:
        g = _cable_group(t)
        return g == group or (group == "fiber" and g not in ("", "copper"))

    keep = s(old.get("线缆类型"))
    if fits(keep):
        return keep
    same = {t for x, _, other, _ in net.ends(a)
            if x is not old and other.lower() == b.lower() != a.lower() and fits(t := s(x.get("线缆类型")))}
    if len(same) == 1:
        return next(iter(same))
    opts = _options(net.data, "线缆类型")
    if CABLE_DEFAULT[group] in opts:
        return CABLE_DEFAULT[group]
    for t in opts:
        if _cable_group(t) == group:
            return t
    for t in opts:
        if fits(t):
            return t
    raise Bad(f"no matching cable type, ask the user which type to use. Options: {', '.join(opts)}")


def _link(data: dict, net: Network, old: dict, v: dict, today: str) -> dict:
    out = {k: s(old.get(k)) for k in FIELDS["link"].values()}
    out |= {FIELDS["link"][k]: x for k, x in v.items()}
    if not out["A端设备"] or not out["B端设备"]:
        raise Bad("a link needs a_device and b_device")
    for e in "AB":
        if old and all(out[e + c] == s(old.get(e + c)) for c in ("端设备", "端端口")):
            continue  # 这一端没动：原来怎么写就怎么留
        d = _device(net, out[e + "端设备"])
        out[e + "端设备"], out[e + "端端口"] = d["设备名"], _port(net, d, out[e + "端端口"])
    if v.get("type"):
        out["线缆类型"] = _pick(data, "线缆类型", v["type"])
    elif not old or any(out[e + c] != s(old.get(e + c)) for e in "AB" for c in ("端设备", "端端口")):
        out["线缆类型"] = _auto_cable(net, out, old)
    else:
        out["线缆类型"] = s(old.get("线缆类型"))
    if "status" in v or not old:
        out["状态"] = _pick(data, "状态", out["状态"] or "待核实")
    if not out["线缆编号"]:
        out["线缆编号"] = next_cable(net, out["A端设备"], out["B端设备"], out["线缆类型"])
    return out if old else out | {"来源": f"{SOURCE} {today}"}


def _route(data: dict, net: Network, old: dict, v: dict, today: str) -> dict:
    out = {k: s(old.get(k)) for k in FIELDS["route"].values()} | {FIELDS["route"][k]: x for k, x in v.items()}
    if not out["起点"] or not out["终点"]:
        raise Bad("a fibre route needs from and to")
    if "status" in v or not old:
        out["状态"] = _pick(data, "去向状态", out["状态"] or "待核实")
    end = out["终点"]
    if end != s(old.get("终点")):
        device = net.route_device(end)
        if device:
            area = s(device.get("区域"))
        elif end in _options(data, "区域") or any(end == s(d.get("区域")) for d in net.devices):
            area = end
        else:
            area = ""
        out["终点对应本表区域"] = area
    if old:
        return out
    levels = _options(data, "光缆层级")
    want = "配线架级（已核实）" if out["状态"] == "已记录" else "配线架级（推断）"
    return {"层级": want if want in levels or not levels else levels[0], **out, "来源": f"{SOURCE} {today}"}


def _line(r: dict) -> str:
    return f"{s(r.get('A端设备'))} [{s(r.get('A端端口'))}] → {s(r.get('B端设备'))} [{s(r.get('B端端口'))}]"


def _in_list(net: Network, place: str) -> bool:
    """起点 / 终点写的是不是清单里的设备（后面可以带「下块」之类）。"""
    return net.route_device(place) is not None


def _check_links(net: Network, touched: list[dict]) -> list[str]:
    """改完以后，动过的线两端不能和别的线抢端口。"""
    out = []
    for x in touched:
        name = s(x.get("线缆编号")) or _line(x)
        for e in "AB":
            d, port = net.dev(x[e + "端设备"]), x[e + "端端口"]
            limit = topology.capacity(d)
            if port == UNKNOWN:
                continue
            device = s(x[e + "端设备"])
            for atom in topology.use_keys(port):
                if net.use[device.lower(), atom] > limit:
                    others = "; ".join(f"{s(o.get('线缆编号'))} {_line(o)}" for o, p, *_ in net.ends(device)
                                       if o is not x and atom in topology.use_keys(p))
                    out.append(f"link {name}: port {atom} of {x[e + '端设备']} is already used by {others}. Ask the user: replace that link or use another port")
        if not out and (p := net.problem(x)):
            out.append(f"link {name}: {p}")
    return out


def plan(data: dict, changes: list, today: str) -> tuple[dict, list[dict], list[str]]:
    """返回（改好的台账, 给人核对的清单, 问题）。有问题时前两个不能用。

    清单每项：{action, sheet, name, device, line?, warn?, fields: [{field, old, new}]}，字段名是台账的中文列名。
    """
    data = copy.deepcopy(data)
    out, errors, touched = [], [], []
    if not isinstance(changes, list) or not changes:
        return data, [], ["changes must be a non-empty list"]
    if len(changes) > MAX_CHANGES:
        return data, [], [f"at most {MAX_CHANGES} changes at a time"]
    for i, c in enumerate(changes, 1):
        try:
            item, row = _one(data, c, today)
        except Bad as e:
            errors.append(f"change {i}: {e}")
            continue
        if item is None:
            continue  # 和现在一样，没什么可改
        out.append(item)
        if c["item"] == "link" and c["action"] != "delete":
            touched.append(row)
    if not errors:
        errors = _check_links(Network(data), [x for x in touched if any(x is y for y in topology.rows(data, "links"))])
    if not errors and not out:
        errors = ["nothing to change: the register already says this"]
    return data, out, errors


def _one(data: dict, c, today: str) -> tuple[dict | None, dict]:
    if not isinstance(c, dict):
        raise Bad("must be an object")
    action, kind = c.get("action"), c.get("item")
    if (action, kind) not in ALLOWED:
        raise Bad(f"cannot {action} {kind}; tell the user to do this by hand on the network topology page")
    values = c.get("values") or {}
    if not isinstance(values, dict):
        raise Bad("values must be an object")
    v = {k: s(x) for k, x in values.items() if x is not None}
    if unknown := sorted(set(v) - set(FIELDS[kind])):
        raise Bad(f"unknown fields {unknown}; allowed: {', '.join(FIELDS[kind])}")
    if any(len(x) > MAX_TEXT for x in v.values()):
        raise Bad(f"text longer than {MAX_TEXT} characters")
    rows, net = topology.rows(data, SHEET[kind]), Network(data)
    old = {} if action == "add" else _row(data, kind, s(c.get("target")))
    if action == "delete":
        rows.remove(old)
        return _item(net, action, kind, old, old, {}), old
    if action == "update" and not v:
        raise Bad("values missing")
    if kind == "link":
        new = _link(data, net, old, v, today)
    elif kind == "route":
        new = _route(data, net, old, v, today)
    elif kind == "check":
        if v.get("result") and not v.get("date"):
            v["date"] = today
        new = {FIELDS["check"][k]: x for k, x in v.items()}
    elif action == "add":
        new = _new_device(data, net, v)
    else:
        if set(v) - DEVICE_UPDATE:
            raise Bad("only note, alias and u_position of an existing device can be changed here; the rest by hand on the topology page")
        new = {FIELDS["device"][k]: x for k, x in v.items()}
    new = {k: x for k, x in new.items() if x != s(old.get(k))}
    if not new:
        return None, old
    if action == "add":
        data["nid"] = max(int(data.get("nid") or 0), *(int(m[1]) for sh in topology.SHEETS for r in topology.rows(data, sh)
                                                       if (m := re.match(r"^r(\d+)$", s(r.get("_id"))))), 0) + 1
        row = {**new, "_id": f"r{data['nid']}"}
        rows.append(row)
        return _item(net, action, kind, {}, row, new), row
    before = dict(old)
    old.update(new)
    return _item(net, action, kind, before, old, new), old


def _item(net: Network, action: str, kind: str, before: dict, row: dict, new: dict) -> dict:
    sheet = SHEET[kind]
    name = topology.row_name(sheet, before or row)
    out = {"action": {"add": "create"}.get(action, action), "sheet": sheet, "name": name,
           "fields": [{"field": k, "old": s(before.get(k)), "new": x} for k, x in new.items() if x or before]}
    if kind == "link":
        out |= {"line": _line(row), "device": row["A端设备"]}
    elif kind == "device":
        out["device"] = row["设备名"]
    elif kind == "route":
        out["line"] = f"{s(row.get('起点'))} → {s(row.get('终点'))}"
        if net.dev(row.get("起点")):
            out["device"] = row["起点"]
        if action != "delete" and not all(_in_list(net, s(row.get(k))) for k in ("起点", "终点")):
            out["warn"] = "place"  # 有一头不是清单里的设备（外部地点，或者名字写得不一样）：让人留意
    elif kind == "check":
        out["line"] = s(row.get("位置"))
    return out
