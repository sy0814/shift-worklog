"""画一批选矿厂常用部件，写成部件文件（在「部件库 → 导入部件文件」里导入）。
格式见 docs/WINCC_DESIGN.md「部件」。加新部件：照下面写一个 part(...)，uid 用 12 位小写字母数字，定了就不要改。
用法：python scripts/wincc-parts/make.py  → 同目录 selection.wincc-part.json
"""
import json
from math import cos, radians, sin
from pathlib import Path

R = lambda x, y, w, h, role="body", r=0, **k: dict(t="rect", x=x, y=y, w=w, h=h, r=r, role=role, **k)
C = lambda x, y, r, role="body", **k: dict(t="circle", x=x, y=y, r=r, role=role, **k)
P = lambda d, role="body", **k: dict(t="path", d=d, role=role, **k)
L = lambda pts, stroke="#39444e", sw=2, **k: dict(t="line", pts=pts, stroke=stroke, sw=sw, **k)
T = lambda x, y, text, size, **k: dict(t="text", x=x, y=y, text=text, size=size, **k)
G = lambda shapes, **k: dict(t="group", shapes=shapes, **k)
parts = []


def part(uid, zh, sr, en, w, h, can, shapes, words="run"):
    parts.append(dict(uid=uid, name_zh=zh, name_sr=sr, name_en=en, **{"def": dict(w=w, h=h, can=can, words=words, kind="shape", shapes=shapes)}))


RUN = ["run", "value"]
part("magnetsep001", "除铁器", "Magnetni izdvajač gvožđa", "Tramp iron magnet", 130, 80, RUN, [
    L([[35, 0], [35, 20]]), L([[95, 0], [95, 20]]), R(15, 18, 100, 34, "body", 17), G([P("M32 18H98A17 17 0 0 1 98 52H32A17 17 0 0 1 32 18Z", "shell", stroke="#39444e", sw=5)], anim="slide"),
    G([C(32, 35, 11, "roller"), R(30.5, 25, 3, 20, "hub")], anim="spin", cx=32, cy=35), G([C(98, 35, 11, "roller"), R(96.5, 25, 3, 20, "hub")], anim="spin", cx=98, cy=35), R(50, 27, 30, 16, "motor", 2),
    G([L([[45, 60], [45, 74]], "#2f7fd0", 2), L([[65, 60], [65, 76]], "#2f7fd0", 2), L([[85, 60], [85, 74]], "#2f7fd0", 2)], show="run", anim="blink", dur=1.2)])
part("metaldetect1", "金属探测器", "Detektor metala", "Metal detector", 110, 90, RUN, [
    R(8, 8, 94, 14, "body", 3), R(8, 8, 14, 74, "body", 3), R(88, 8, 14, 74, "body", 3), R(0, 80, 30, 8, "steel", 2), R(80, 80, 30, 8, "steel", 2), L([[22, 58], [88, 58]], "#39444e", 5), C(55, 15, 5, "indicator"),
    G([L([[30, 32], [80, 32]], "#2f7fd0", 1.5), L([[30, 42], [80, 42]], "#2f7fd0", 1.5)], show="run", anim="blink")])
part("beltscale001", "皮带秤", "Tračna vaga", "Belt scale", 130, 80, RUN, [
    L([[0, 14], [130, 14]], "#39444e", 5), G([C(40, 24, 8, "roller"), R(38.5, 17, 3, 14, "hub")], anim="spin", cx=40, cy=24), G([C(90, 24, 8, "roller"), R(88.5, 17, 3, 14, "hub")], anim="spin", cx=90, cy=24),
    R(26, 34, 78, 7, "steel", 2), P("M57 41H73L78 54H52Z", "body"), R(30, 54, 70, 22, "motor", 4), R(38, 59, 54, 12, "dark", 2), T(65, 65.5, "kg", 11, fill="#ffffff")])
part("dustfilter01", "除尘器", "Otprašivač", "Dust collector", 120, 150, RUN, [
    R(10, 14, 100, 76, "body", 3), *[R(20 + i * 17, 22, 11, 60, "plate", 5) for i in range(5)], P("M10 90H110L70 128H50Z", "body"), R(50, 128, 20, 10, "steel"), G([R(48, 134, 24, 5, "hub", 2)], anim="flip", cx=60, cy=136),
    R(0, 62, 12, 18, "steel"), P("M84 14V4H118V18H98V14Z", "steel"), R(14, 90, 6, 58, "steel"), R(100, 90, 6, 58, "steel"), G([C(4, 71, 2.5, "rock"), C(-6, 67, 2, "rock"), C(-14, 73, 2.5, "rock")], anim="move", dx=14, dy=0, show="run")])
part("dosingunit01", "加药装置", "Dozirni uređaj", "Dosing unit", 130, 130, ["run", "level", "value"], [
    dict(t="liquid", d="M12 24H82V92H12Z", top=28, bottom=92), R(41, 14, 6, 60, "steel"), G([R(28, 72, 32, 5, "hub", 2)], anim="flip", cx=44, cy=74), R(33, 0, 22, 18, "motor", 3),
    L([[82, 84], [100, 84], [100, 96]], "#66727d", 5), R(86, 96, 28, 20, "body", 4), G([C(100, 106, 8, "dark"), R(98.5, 99, 3, 14, "blade")], anim="spin", cx=100, cy=106), L([[114, 106], [130, 106]], "#66727d", 5), R(4, 118, 122, 8, "steel", 2), R(16, 92, 6, 26, "steel"), R(72, 92, 6, 26, "steel")])
part("autosampler1", "取样机", "Uzorkivač", "Sampler", 110, 110, RUN, [
    R(0, 14, 110, 8, "steel", 2), G([R(18, 6, 26, 24, "motor", 3), R(27, 30, 8, 34, "steel"), P("M20 64H42L38 82H24Z", "body")], show=["stop", "fault", "na"]),
    G([R(18, 6, 26, 24, "motor", 3), R(27, 30, 8, 34, "steel"), P("M20 64H42L38 82H24Z", "body")], show="run", anim="move", dx=50, dy=0, dur=2.5), P("M8 92H102L96 108H14Z", "inside", stroke="#66727d", sw=2)])
part("drummagsep01", "磁选机", "Bubnjasti magnetni separator", "Drum magnetic separator", 160, 120, RUN, [
    P("M10 62H150V88Q80 122 10 88Z", "inside", stroke="#66727d", sw=3), G([C(80, 56, 42, "body"), R(78, 18, 4, 12, "steel"), C(108, 72, 3, "hub"), C(52, 72, 3, "hub")], anim="spin", cx=80, cy=56, dur=4),
    P("M54 76A33 33 0 0 0 106 76L98 70A23 23 0 0 1 62 70Z", "dark"), C(80, 56, 8, "steel"), R(0, 40, 22, 12, "steel"), R(138, 52, 22, 10, "steel"), R(14, 96, 8, 24, "steel"), R(138, 96, 8, 24, "steel")])
part("hydrostation", "液压站 / 油站", "Hidraulična stanica", "Hydraulic / lube unit", 150, 110, ["run", "level", "value"], [
    dict(t="liquid", d="M8 56H142V100H8Z", top=60, bottom=100), R(4, 50, 142, 8, "steel", 2), R(18, 20, 44, 28, "motor", 4), *[L([[28 + i * 8, 24], [28 + i * 8, 44]], "#55687a", 1.5) for i in range(4)], R(62, 30, 10, 8, "steel"), C(82, 34, 12, "body"),
    G([R(80.5, 25, 3, 18, "hub")], anim="spin", cx=82, cy=34), L([[94, 34], [122, 34], [122, 8], [150, 8]], "#66727d", 5), C(122, 22, 8, "roller"), L([[122, 22], [126, 18]], "#dc3c3d", 1.5), R(14, 100, 12, 8, "steel"), R(124, 100, 12, 8, "steel")])

# 柜式加药机：和上面的加药装置（药罐加泵）是两种设备。15 个灯不变色：只有一个整机信号，变绿会被看成 15 路都在运行。屏幕上不画曲线，免得被当成实时数据
part("dosingcab001", "加药机（柜式）", "Dozirni uređaj u ormanu", "Cabinet-type dosing machine", 72, 200, RUN, [
    R(6, 190, 60, 9, "steel", 1), R(2, 2, 68, 188, "body", 3), R(7, 7, 58, 178, "shell", 2, stroke="#6c7883", sw=1.2),
    P("M17 18H55L61 24V53L55 59H17L11 53V24Z", "steel"), P("M19 22H53L57 26V51L53 55H19L15 51V26Z", "dark"),
    # 运行时扫描线匀速划过。不用 blink：闪烁在系统里表示故障
    G([L([[19, 28], [19, 49]], "#7ccf8a", 1.8)], show="run", anim="move", dx=34, dy=0, dur=2.4),
    G([L([[19, 40], [53, 40]], "#8b97a3", 1.5)], show=["stop", "fault", "na"]),
    *[C(14 + i * 11, 74 + j * 14, 3.8, "roller", stroke="#46525c", sw=1.2) for j in range(3) for i in range(5)],
    R(12, 120, 9, 30, "steel", 2), C(16.5, 135, 3, "hub")])

# 螺旋每次走一个节距，首尾多出的一片分别藏在两端盖后。move 不支持反向，减速机不用 spin。
pitch = 16
part("screwconvey1", "螺旋输送机", "Pužni transporter", "Screw conveyor", 280, 70, RUN, [
    P("M65 4H169L148 33H86Z", "body"), R(61, 1, 112, 4, "steel", 1),
    R(222, 51, 26, 15), R(218, 65, 34, 4, "steel", 1),
    *[R(x, 52, 5, 14, "steel") for x in (62, 265)], *[R(x, 66, 15, 3, "steel") for x in (57, 260)],
    R(65, 33, 201, 18, "plate"), R(65, 40, 201, 4, "steel"),
    G([P(f"M{x} 34c5 0 4 16 9 16h4c-5 0 -4 -16 -9 -16Z", "blade", stroke="#66727d", sw=1)
       for x in range(56, 257, pitch)], anim="move", dx=pitch, dur=1.2),
    R(65, 32, 201, 3, "steel"), R(65, 49, 201, 3, "steel"),
    R(25, 38, 34, 8, "steel"), R(55, 30, 18, 24, "body", 2), R(257, 30, 21, 24, "body", 2),
    R(32, 33, 19, 18, "steel", 3), C(41.5, 42, 6, "roller"), C(41.5, 42, 2.5, "hub"),
    R(4, 53, 22, 4, "steel"), R(2, 30, 26, 24, "motor", 4), *[L([[7 + i * 5, 34], [7 + i * 5, 50]], "#55687a", 1.5) for i in range(4)]])


def petal(cx, cy, r, deg):
    """一片风叶，形状和系统自带的（draw.js 的 blades）一样"""
    c, n = cos(radians(deg)), sin(radians(deg))
    q = [f"{cx + r * (x * c - y * n):.1f} {cy + r * (x * n + y * c):.1f}" for x, y in ((.55, -.25), (.9, -.15), (1, .12), (.7, .25), (.3, .2), (0, 0))]
    return f"M{cx} {cy}C{q[0]} {q[1]} {q[2]}C{q[3]} {q[4]} {q[5]}Z"


def cell(x):
    """冷却塔的一格，百叶在双塔外侧。不画落水：运行信号只说明风机在转，不说明有循环水"""
    cx = x + 48
    vent, panel = (6, 32) if x == 0 else (71, 10)
    return [
        P(f"M{x + 24} 43L{x + 8} 59H{x + 88}L{x + 72} 43Z", "body"),
        P(f"M{cx - 29} 35V42A29 16 0 0 0 {cx + 29} 42V35Z", "body"),
        dict(t="ellipse", x=cx, y=35, rx=29, ry=18, role="dark"),
        # 旋转半径小于风筒口的短半轴，转到哪里都不出界
        G([P(petal(cx, 35, 16, a), "blade") for a in range(18, 378, 72)], anim="spin", cx=cx, cy=35, dur=1.2),
        R(cx - 2, 16, 4, 18, "steel"), C(cx, 35, 3.5, "roller"), R(cx - 10, 2, 20, 15, "motor", 3),
        *[L([[cx + i, 5], [cx + i, 14]], "#55687a", 1.3) for i in (-5, 0, 5)],
        R(x + 2, 59, 92, 59, "body", 2),
        *[L([[x + i, 64], [x + i, 113]], "#6c7883", 1) for i in range(panel, panel + 55, 9)],
        R(x + vent, 67, 19, 44, "dark", 1),
        *[L([[x + vent + 2, y], [x + vent + 17, y]], "#aab4bd", 1.5) for y in range(72, 110, 6)],
        R(cx - 11, 87, 22, 31, "plate", 1, stroke="#6c7883"), C(cx + 6, 103, 2, "hub"),
        R(cx - 6, 148, 12, 9, "steel"), R(cx - 9, 156, 18, 3, "plate")]


part("coolingtower", "冷却水塔（双格）", "Rashladni toranj (dve ćelije)", "Cooling tower (two cells)", 196, 160, RUN, [
    R(94, 64, 8, 50, "steel"), *[R(x, 116, 6, 24, "steel") for x in (4, 95, 186)],
    *cell(0), *cell(100), *[R(x, 149, 10, 10, "steel") for x in (8, 93, 178)], R(1, 136, 194, 14, "body", 2)])
# 两台风机分开启停的，用单格的放两个，各绑各的信号
part("coolingcell1", "冷却水塔（单格）", "Rashladni toranj (jedna ćelija)", "Cooling tower (single cell)", 96, 160, RUN, [
    *[R(x, 116, 6, 24, "steel") for x in (4, 86)], *cell(0), *[R(x, 149, 10, 10, "steel") for x in (8, 78)], R(1, 136, 94, 14, "body", 2)])


def bolts(cx, cy, r, n, size):
    """法兰上的一圈螺栓"""
    return [C(round(cx + r * cos(radians(i * 360 / n)), 1), round(cy + r * sin(radians(i * 360 / n)), 1), size, "hub") for i in range(n)]


def chamber(cx):
    """隔膜泵的一个隔膜室：下面进料阀，上面出料阀，正面是带一圈螺栓的圆盖"""
    return [R(cx - 11, 56, 22, 98, "body", 3), *[R(cx - 15, y, 30, 5, "steel", 1) for y in (60, 84, 150)],
            C(cx, 120, 25, "body"), C(cx, 120, 21, "steel"), *bolts(cx, 120, 21, 16, 1.7), C(cx, 120, 15, "plate"), C(cx, 120, 6, "roller")]


# 隔膜泵：左边进料缓冲罐，两个隔膜室，上面出料管和空气包，右边齿轮箱和主电机
part("diaphragmpmp", "隔膜泵", "Membranska pumpa", "Diaphragm pump", 260, 180, RUN, [
    R(30, 168, 222, 8, "steel", 1), R(6, 96, 20, 72, "body", 9), R(3, 160, 26, 8, "steel", 1), L([[22, 158], [122, 158]], "#66727d", 9), L([[22, 158], [122, 158]], "#c3ccd5", 5),
    R(132, 88, 62, 80, "body", 3), R(140, 98, 26, 20, "plate", 2), L([[132, 126], [194, 126]], "#6c7883", 1.2),
    *chamber(58), *chamber(110),
    L([[50, 52], [150, 52], [150, 30], [260, 30]], "#66727d", 10), L([[50, 52], [150, 52], [150, 30], [260, 30]], "#c3ccd5", 6), *[R(x, 46, 5, 12, "steel", 1) for x in (44, 82, 128)],
    R(79, 32, 10, 18, "steel"), P("M77 34C64 22 70 2 84 2S104 22 91 34Z", "body"),
    C(190, 100, 37, "body"), C(190, 100, 29, "dark"), G([C(190, 100, 24, "blade"), R(188, 78, 4, 44, "steel"), R(168, 98, 44, 4, "steel"), C(190, 100, 6, "hub"), C(190, 84, 3.5, "hub")], anim="spin", cx=190, cy=100, dur=3),
    R(196, 142, 16, 18, "steel", 2), R(210, 136, 46, 30, "motor", 5), *[L([[219 + i * 8, 140], [219 + i * 8, 162]], "#55687a", 1.5) for i in range(4)], R(222, 130, 16, 7, "motor", 2)])

# 压滤机（带管路）：左端止推板接进料、洗水、吹风的阀组，中间一排滤板，右端油缸座，下面卸料斗。
# 运行信号说明不了现在是进料、压紧还是卸饼，所以滤板、管路都不动，只变颜色
part("filterpress2", "压滤机（带管路）", "Filter presa sa cevovodom", "Filter press with piping", 320, 180, RUN, [
    P("M84 124H268L250 158H102Z", "inside", stroke="#66727d", sw=2), R(98, 156, 156, 6, "steel", 1), *[R(x, 122, 10, 54, "steel") for x in (64, 276)], *[R(x, 172, 26, 5, "steel", 1) for x in (56, 268)],
    R(76, 28, 204, 7, "body", 2), *[R(x, 34, 5, 12, "steel") for x in (90, 176, 262)],
    *[R(84 + i * 7.5, 44, 6, 78, "plate", 1, **({"fill": "#aebccb"} if i % 2 else {})) for i in range(21)], R(243, 42, 9, 82, "steel", 1),
    *[R(76, y, 204, 7, "steel", 2) for y in (54, 104)], R(252, 78, 26, 10, "roller"),
    R(62, 36, 18, 90, "body", 2), R(276, 36, 18, 90, "body", 2), R(294, 70, 24, 26, "motor", 3), C(285, 46, 4, "indicator"),
    # 阀组：两根竖的总管，三路横管各带一个阀
    *[L(pts, c, w) for c, w in (("#66727d", 8), ("#c3ccd5", 4)) for pts in ([[12, 2], [12, 112], [62, 112]], [[12, 48], [62, 48]], [[30, 178], [30, 80], [62, 80]])],
    *[P(f"M{x - 7} {y - 6}L{x + 7} {y + 6}V{y - 6}L{x - 7} {y + 6}Z", "steel", fill="#3fa9b5", stroke="#23727c", sw=1.2) for x, y in ((46, 48), (46, 80), (46, 112))],
    *[R(x - 4, y - 15, 8, 7, "steel", 1, fill="#3fa9b5", stroke="#23727c", sw=1.2) for x, y in ((46, 48), (46, 80), (46, 112))], *[L([[x, y - 8], [x, y]], "#23727c", 1.5) for x, y in ((46, 48), (46, 80), (46, 112))]])

out = Path(__file__).with_name("selection.wincc-part.json")
out.write_text(json.dumps(dict(wincc_parts=1, parts=parts), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(len(parts), [len(p["uid"]) for p in parts])
