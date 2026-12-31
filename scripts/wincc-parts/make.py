"""画一批选矿厂常用部件，写成部件文件（在「部件库 → 导入部件文件」里导入）。
格式见 docs/WINCC_DESIGN.md「部件」。加新部件：照下面写一个 part(...)，uid 用 12 位小写字母数字，定了就不要改。
用法：python scripts/wincc-parts/make.py  → 同目录 selection.wincc-part.json
"""
import json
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

# 柜式加药机：和上面的加药装置（药罐加泵）是两种设备。15 个灯只跟整机状态变色，不代表 15 路各自的状态
part("dosingcab001", "加药机（柜式）", "Dozirna mašina (orman)", "Dosing machine (cabinet)", 90, 200, RUN, [
    R(6, 190, 78, 10, "steel", 1), R(2, 2, 86, 188, "body", 3), R(8, 8, 74, 176, "shell", 2, fill="none", stroke="#6c7883", sw=1.2), R(17, 18, 56, 38, "steel", 5), R(21, 22, 48, 30, "dark", 2),
    G([L([[25, 42], [33, 42], [38, 31], [45, 46], [51, 36], [65, 36]], "#ffffff", 1.8)], show="run", anim="blink", dur=2), G([L([[25, 40], [65, 40]], "#8b97a3", 1.5)], show=["stop", "fault", "na"]),
    *[C(17 + i * 14, 72 + j * 14, 4, "indicator") for j in range(3) for i in range(5)], R(15, 118, 9, 30, "steel", 2), C(19.5, 133, 3, "hub")])
# 螺旋叶片每次正好走一个节距（16），两头藏在端盖后面，所以看不出接头。不用 spin：反向时叶片不会跟着反
part("screwconvey1", "螺旋输送机", "Pužni transporter", "Screw conveyor", 220, 90, RUN, [
    P("M62 4H142L124 38H80Z", "body"), R(58, 1, 88, 5, "steel", 1), R(46, 38, 162, 26, "plate", 2, stroke="#66727d", sw=1.5), R(46, 49, 162, 4, "steel"),
    G([P(f"M{x} 40C{x + 7} 40 {x + 1} 62 {x + 8} 62H{x + 12}C{x + 5} 62 {x + 11} 40 {x + 4} 40Z", "blade", stroke="#7b8791", sw=1) for x in range(44, 192, 16)], anim="move", dx=16, dy=0, dur=1.2),
    R(40, 34, 20, 34, "body", 2), R(194, 34, 22, 34, "body", 2), R(60, 36, 134, 4, "steel"), R(60, 62, 134, 4, "steel"), P("M172 66H194V80H172Z", "body"), R(169, 79, 28, 5, "steel", 1),
    R(32, 46, 9, 10, "steel"), R(2, 36, 30, 30, "motor", 5), *[L([[8 + i * 6, 40], [8 + i * 6, 62]], "#55687a", 1.5) for i in range(4)], R(4, 66, 26, 4, "steel"), R(48, 68, 6, 20, "steel"), R(202, 68, 6, 20, "steel"), R(43, 86, 16, 4, "steel"), R(197, 86, 16, 4, "steel")])


def cell(x):
    """冷却塔的一格：上面电机和风机，中间塔体，下面进风口落水"""
    return [P(f"M{x + 22} 40L{x + 8} 52H{x + 88}L{x + 74} 40Z", "body"), P(f"M{x + 14} 28V38A34 8 0 0 0 {x + 82} 38V28Z", "body"), dict(t="ellipse", x=x + 48, y=28, rx=34, ry=8, role="dark"),
            G([R(x + 18, 26, 60, 4, "blade", 2)], anim="flip", cx=x + 48, cy=28), R(x + 45, 18, 6, 10, "steel"), R(x + 38, 2, 20, 17, "motor", 3), *[L([[x + 43 + i * 5, 5], [x + 43 + i * 5, 16]], "#55687a", 1.3) for i in range(3)],
            R(x + 2, 52, 92, 66, "body", 2), *[L([[x + 11 + i * 9.25, 57], [x + 11 + i * 9.25, 113]], "#6c7883", 1) for i in range(9)], R(x + 36, 80, 24, 38, "plate", 1, stroke="#6c7883", sw=1), C(x + 55, 100, 1.8, "hub"),
            G([L([[x + 14 + i * 17, 120 + i % 2 * 4], [x + 14 + i * 17, 126 + i % 2 * 4]], "#2f7fd0", 2) for i in range(5)], show="run", anim="move", dx=0, dy=8, dur=0.6)]


part("coolingtower", "冷却水塔", "Rashladni toranj", "Cooling tower", 196, 160, RUN, [
    *cell(0), *cell(100), R(94, 58, 8, 54, "steel"), *[R(x, 118, 6, 24, "steel") for x in (4, 95, 186)], R(0, 138, 196, 12, "body", 2), *[R(x, 150, 10, 10, "steel") for x in (8, 93, 178)]])

out = Path(__file__).with_name("selection.wincc-part.json")
out.write_text(json.dumps(dict(wincc_parts=1, parts=parts), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(len(parts), [len(p["uid"]) for p in parts])
