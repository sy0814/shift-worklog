"""网络拓扑台账的查询（纯函数，不碰数据库）：检查数据形状、两版之间的差别、找设备、端口追线、概况。给 AI 问答和保存留痕用。

规则和网页程序（frontend/public/topology-app/core.js、viz.js）一致，改一边要改另一边：
- 同一台设备的同一个端口只能登记一次；ODF（配线架）可以两次（前面板跳线 + 后面光缆）。
- 追线：经过 ODF 按同一端口的前后两条继续；光纤收发器继续到它的其他口；视频光端机同号的光 ↔ 电口互通；到交换机等停止。
"""

import re
from collections import Counter

SHEETS = {"devices": "设备清单", "links": "连接表", "checks": "待核对清单", "routes": "光缆去向", "ips": "IP 地址表"}
LATER = {"ips"}  # 后来加的表：以前存的台账、还开着旧网页的人存上来的都没有它
MAX_ROWS = 20000
UNKNOWN = "未记录"

# 问的人可能用外文说区域、设备类型；台账里是中文
TERMS = {
    "flotation": "浮选", "flotacija": "浮选", "grinding": "磨矿", "mlevenje": "磨矿", "crushing": "破碎", "drobljenje": "破碎",
    "tailings": "尾矿", "jalovina": "尾矿", "switch": "交换机", "svič": "交换机", "svic": "交换机", "camera": "摄像头",
    "kamera": "摄像头", "konvertor": "收发器", "converter": "收发器", "transceiver": "收发器", "patch": "odf",
    "razdelnik": "odf", "server": "服务器", "cabinet": "柜", "ormar": "柜", "dewatering": "压滤", "filter": "压滤",
    "odvodnjavanje": "压滤", "脱水": "压滤",
}


def s(v) -> str:
    return "" if v is None else str(v).strip()


def valid(data) -> bool:
    """能不能存：各张表都在（后来加的可以没有），每行都是「列 → 值」。"""
    from .topology_naming import valid_shape

    try:
        sheets = data["sheets"]
        if "cableNaming" in data and not valid_shape(data["cableNaming"]):
            return False
        return all(isinstance(sheets[k]["rows"], list) and len(sheets[k]["rows"]) <= MAX_ROWS
                   and all(isinstance(r, dict) for r in sheets[k]["rows"]) for k in SHEETS if k in sheets or k not in LATER)
    except (KeyError, TypeError):
        return False


def rows(data: dict, sheet: str) -> list[dict]:
    return data["sheets"].get(sheet, {}).get("rows", []) if data else []


def previous_cables(row: dict) -> list[str]:
    return [v.strip() for v in s(row.get("原编号")).splitlines() if v.strip()]


def row_name(sheet: str, r: dict) -> str:
    """这一行在操作记录里怎么叫。"""
    if sheet == "devices":
        return s(r.get("设备名")) or "?"
    if sheet == "links":
        return s(r.get("线缆编号")) or f"{s(r.get('A端设备'))} → {s(r.get('B端设备'))}"
    if sheet == "routes":
        return f"{s(r.get('起点'))} → {s(r.get('终点'))}"
    if sheet == "ips":
        return s(r.get("IP 地址")) or "?"
    return f"{SHEETS[sheet]} {s(r.get('序号'))}"


def diff(old: dict | None, new: dict) -> tuple[list[dict], dict]:
    """两版差在哪：([{action, sheet, name, field, old, new}], 摘要)。行按 _id 对应。"""
    out, summary = [], {}
    for sheet in SHEETS:
        a = {r.get("_id"): r for r in rows(old or {}, sheet)}
        b = {r.get("_id"): r for r in rows(new, sheet)}
        n = Counter()
        for i, r in b.items():
            if i not in a:
                n["added"] += 1
                out.append({"action": "create", "sheet": sheet, "name": row_name(sheet, r), "row": r})
                continue
            fields = [k for k in dict.fromkeys([*a[i], *r]) if not k.startswith("_") and s(a[i].get(k)) != s(r.get(k))]
            n["changed"] += bool(fields)
            if sheet == "links" and "线缆编号" in fields:
                n["cable_renumbered"] += 1
            out += [{"action": "update", "sheet": sheet, "name": row_name(sheet, a[i]), "field": k,
                     "old": a[i].get(k), "new": r.get(k)} for k in fields]
        for i, r in a.items():
            if i not in b:
                n["removed"] += 1
                out.append({"action": "delete", "sheet": sheet, "name": row_name(sheet, r), "row": r})
        entry = {k: v for k, v in n.items() if v}
        if [i for i in a if i in b] != [i for i in b if i in a]:
            entry["reordered"] = True
        if entry:
            summary[sheet] = entry
    skip = {"sheets", "meta", "nid", "saveHistory"}
    settings = [k for k in dict.fromkeys([*(old or {}), *new]) if k not in skip and (old or {}).get(k) != new.get(k)]
    return out, {"sheets": summary, "settings": settings if old else []}


# ---------------- 端口 ----------------
def port_atoms(p) -> list[str]:
    p = s(p)
    if not p or p == UNKNOWN:
        return []
    if re.fullmatch(r"[A-Za-z][\w-]*(?:/\d+)+|\d+(?:/\d+){2,}", p, re.ASCII):
        return [p]  # GE1/0/1、1/0/1 是完整接口名
    m = re.match(r"^(\d+)/(\d+)口(.*)$", p)  # 收发成对：01/02口
    if m:
        return [f"{m[1]}口{m[3]}", f"{m[2]}口{m[3]}"]
    return [x.strip() for x in p.split("/") if x.strip()]


def _nums(text: str) -> list[str]:
    out = []
    for part in re.split(r"[、,，]", text):
        t = part.strip()
        m = re.match(r"^(\d+)\s*[–\-~～]\s*(\d+)$", t)
        if m:
            a, b = int(m[1]), int(m[2])
            if 0 <= b - a < 400:
                out += [str(i).zfill(max(len(m[1]), 2)) for i in range(a, b + 1)]
        elif t.isdigit():
            out.append(t.zfill(2))
    return out


def port_config(text) -> list[str]:
    """「端口配置」展开成一个个端口：01–24口；光口1–4；X1P1、X2P1。"""
    out = []
    for seg in re.split(r"[；;]", re.sub(r"^表中记录\s*", "", s(text))):
        seg = re.sub(r"[（(]\d+个[)）]\s*$", "", seg).strip()
        m = re.match(r"^([\d、,，\s–\-~～]+)口(\(.+?\)|（.+?）)?$", seg)
        if m:
            suf = (m[2] or "").replace("（", "(").replace("）", ")")
            out += [n + "口" + suf for n in _nums(m[1])]
            continue
        for item in filter(None, (x.strip() for x in re.split(r"[、,，]", seg))):
            r = re.match(r"^(.*?\D)(\d+)\s*–\s*(\d+)$", item)
            if r:
                out += [r[1] + str(i) for i in range(int(r[2]), min(int(r[3]), int(r[2]) + 99) + 1)]
            else:
                out.append(item)
    return list(dict.fromkeys(out))


def use_keys(p) -> list[str]:
    return list(dict.fromkeys(a.lower() for a in port_atoms(p)))


def capacity(d: dict | None) -> int:
    """一个端口能登记几条线：ODF 两条（前面板跳线 + 后面光缆），其他一条。"""
    return 2 if s((d or {}).get("类型")) == "ODF" else 1


# ---------------- 查询 ----------------
def _fold(v) -> str:
    """比较用：小写、去空格和斜杠；OFD / ODF 是同一种东西（现场标签写 OFD）。"""
    # 两个数字中间的斜杠要留个分隔：CC401/1#HUB 不能连成 cc4011#hub
    v = re.sub(r"(?<=\d)[\s/·_]+(?=\d)", "|", s(v).lower())
    return re.sub(r"[\s/·_]+", "", v).replace("ofd", "odf")


class Network:
    def __init__(self, data: dict):
        self.data = data
        self.devices = [d for d in rows(data, "devices") if s(d.get("设备名"))]
        self.links = [x for x in rows(data, "links") if s(x.get("A端设备")) or s(x.get("B端设备"))]
        self.by_name = {s(d["设备名"]).lower(): d for d in reversed(self.devices)}
        self.by_dev: dict[str, list[dict]] = {}
        self.use = Counter()
        self.ids = Counter(i for x in rows(data, "links") if (i := s(x.get("线缆编号")).lower()))
        for x in self.links:
            for name in {s(x.get("A端设备")).lower(), s(x.get("B端设备")).lower()}:
                self.by_dev.setdefault(name, []).append(x)
            for e in "AB":
                name = s(x.get(e + "端设备")).lower()
                port = s(x.get(e + "端端口"))
                if not name or not port:
                    continue
                for a in use_keys(port):
                    self.use[name, a] += 1

    def dev(self, name) -> dict | None:
        return self.by_name.get(s(name).lower())

    def area(self, name) -> str:
        return s((self.dev(name) or {}).get("区域"))

    def problem(self, x: dict) -> str:
        """连接表「检查」列（和网页一致）；没问题 = 空。"""
        a, pa, b, pb = (s(x.get(k)) for k in ("A端设备", "A端端口", "B端设备", "B端端口"))
        if not any((a, pa, b, pb, s(x.get("线缆编号")))):
            return ""
        if not all((a, pa, b, pb)):
            return "两端信息不全"
        for e, n in (("A", a), ("B", b)):
            if self.dev(n) is None:
                return f"{e}端设备不在清单"
        for e, n, p in (("A", a, pa), ("B", b, pb)):
            if any(self.use[n.lower(), a] > capacity(self.dev(n)) for a in use_keys(p)):
                return f"{e}端端口重复"
        i = s(x.get("线缆编号")).lower()
        return "编号重复" if i and self.ids[i] > 1 else ""

    def _tokens(self, text: str) -> list[list[str]]:
        """拆成几个词，每个词可以有几种说法，全部都要对上。「脱水网络柜2#ofd」→ 脱水 / 压滤网络柜 + 2#odf。"""
        out = []
        for t in re.findall(r"\d+#[a-z\-]+|\d+#|[a-z0-9.\-čćžšđ#]+|[一-鿿]+", s(text).lower().replace("ofd", "odf")):
            forms = [t]
            for k, v in TERMS.items():
                if k in t:
                    forms.append(t.replace(k, v))
            out.append(forms)
        return out

    @staticmethod
    def _hit(forms: list[str], hay: str) -> bool:
        for f in forms:
            # 数字开头 / 结尾要整个对上：1#odf 不能对上 11#odf，cc40 不能对上 cc401
            if re.search((r"(?<!\d)" if f[0].isdigit() else "") + re.escape(f) + (r"(?!\d)" if f[-1].isdigit() else ""), hay):
                return True
        return False

    def match(self, text: str, items: list[dict], hay) -> list[dict]:
        toks = self._tokens(text)
        return [r for r in items if toks and all(self._hit(f, hay(r)) for f in toks)]

    def find_devices(self, text: str) -> list[dict]:
        """名字完全一样 → 一台；否则按词找，名字里就能对上的排在前面。"""
        d = self.dev(text) or next((d for d in self.devices if _fold(d["设备名"]) == _fold(text)), None)
        if d:
            return [d]
        by_name = self.match(text, self.devices, lambda d: _fold(d["设备名"]))
        if by_name:
            return by_name
        return self.match(text, self.devices, lambda d: _fold("".join(
            s(d.get(k)) for k in ("设备名", "别名", "类型", "区域", "柜号", "备注"))))

    def find_links(self, text: str) -> list[dict]:
        return self.match(text, self.links, lambda x: _fold("|".join(
            [s(v) for k, v in x.items() if not k.startswith("_")] + [self.area(x.get("A端设备")), self.area(x.get("B端设备"))])))

    def route_device(self, place) -> dict | None:
        """去向端点可带空格和「下块」等说明，优先匹配最长的完整设备名。"""
        name = s(place).lower()
        while name:
            if name in self.by_name:
                return self.by_name[name]
            name = name.rpartition(" ")[0]
        return None

    def find_routes(self, text: str) -> list[dict]:
        def hay(r):
            fields = [s(v) for k, v in r.items() if not k.startswith("_")]
            for k in ("起点", "终点"):
                if d := self.route_device(r.get(k)):
                    fields.append(s(d.get("区域")))
            return _fold("|".join(fields))

        return self.match(text, rows(self.data, "routes"), hay)

    def find_checks(self, text: str) -> list[dict]:
        return self.match(text, rows(self.data, "checks"), lambda r: _fold("|".join(s(v) for k, v in r.items() if k[0] != "_")))

    def find_ips(self, text: str) -> list[dict]:
        """IP 地址表。IP 要整个对上：192.168.1.1 不能对上 192.168.1.10；只写前几段算找网段。"""
        if m := re.fullmatch(r"\s*(\d{1,3}(?:\.\d{1,3}){1,3})(?:\.(?:x|\*))?\.?\s*", s(text).lower()):
            want = m[1].split(".")
            return [r for r in rows(self.data, "ips") if s(r.get("IP 地址")).split(".")[:len(want)] == want]
        return self.match(text, rows(self.data, "ips"), lambda r: _fold("|".join(s(v) for k, v in r.items() if k[0] != "_")))

    def ips_of(self, name: str) -> list[dict]:
        return [r for r in rows(self.data, "ips") if s(r.get("对应设备")).lower() == s(name).lower()]

    def ends(self, name: str, port: str | None = None) -> list[tuple[dict, str, str, str]]:
        """这台设备（的这个端口）上的线：[(线, 本端端口, 对端设备, 对端端口)]。"""
        out = []
        for x in self.by_dev.get(s(name).lower(), []):
            for e, o in ("AB", "BA"):
                if s(x.get(e + "端设备")).lower() == s(name).lower() and (
                        port is None or port in port_atoms(x.get(e + "端端口"))):
                    out.append((x, s(x.get(e + "端端口")), s(x.get(o + "端设备")), s(x.get(o + "端端口"))))
        return out

    def ports(self, d: dict) -> list[str]:
        used = {a for _, p, _, _ in self.ends(d["设备名"]) for a in port_atoms(p)}
        declared = port_config(d.get("端口配置"))
        return declared + sorted(used - set(declared))

    def find_port(self, d: dict, text: str) -> str | None:
        """「1口」「01」「电口 1」都认得。"""
        def key(p):
            return re.sub(r"\d+", lambda m: str(int(m[0])), _fold(p).replace("（", "(").replace("）", ")")).replace("口", "")

        ps = self.ports(d)
        return next((p for p in ps if p == s(text)), None) or next((p for p in ps if key(p) == key(text)), None)

    def trace(self, name: str, port: str, depth: int = 14) -> list[list[dict]]:
        """从一个端口往外追，返回每条路径：[{cable, type, status, device, port}]。"""
        paths, used = [], set()

        def walk(ends, path, left):
            nxt = [e for e in ends if id(e[0]) not in used]
            if not nxt or not left:
                if path:
                    paths.append(path)
                return
            for x, _, to, tp in nxt:
                if id(x) in used:
                    continue
                used.add(id(x))
                d = self.dev(to)
                kind, more = s((d or {}).get("类型")), []
                if kind == "ODF":
                    more = [e for a in port_atoms(tp) for e in self.ends(to, a)]
                elif kind == "光纤收发器":
                    more = self.ends(to)
                elif kind == "视频光端机":
                    for a in port_atoms(tp):
                        m = re.match(r"^(\d+口)\((光|电)\)$", a)
                        more += self.ends(to, f"{m[1]}({'电' if m[2] == '光' else '光'})") if m else []
                step = {"cable": s(x.get("线缆编号")), "type": s(x.get("线缆类型")), "status": s(x.get("状态")),
                        "device": to, "port": tp}
                if previous := previous_cables(x):
                    step["previous_cables"] = previous
                walk(more, path + [step], left - 1)

        walk(self.ends(name, port), [], depth)
        return paths

    def areas(self) -> list[dict]:
        out = {}
        for d in self.devices:
            a = out.setdefault(s(d.get("区域")) or "?", {"cabinets": {}, "types": Counter()})
            a["cabinets"].setdefault(s(d.get("柜号")) or "-", None)
            a["types"][s(d.get("类型"))] += 1
        return [{"area": k, "devices": sum(v["types"].values()), "cabinets": [c for c in v["cabinets"] if c != "-"],
                 "by_type": dict(v["types"])} for k, v in out.items()]
