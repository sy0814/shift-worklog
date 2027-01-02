"""单台、批量共用的匹配规则。全部为虚构设备和测点。"""

from time import process_time
from types import SimpleNamespace

import pytest

from app.db import SessionLocal
from app.equipment_point_groups import build_groups, group_points, parse_name, suggest_points
from app.models import Equipment, EquipmentPoint, PlantSetting, WinccPoint, WinccScreen, WinccSource
from app.wincc import reports
from .test_equipment_point_groups import URL, _device, _grant, _point, demo as demo
from .test_equipment_stats import task

ABBR = [dict(name="渣浆泵", abbr="ZJB"), dict(name="水泵", abbr="SB")]


def _suggest(devices, points, *, eid=1, abbr=ABBR, screens=None):
    links = {p["id"]: p["linked"] for p in points if p["linked"]}
    for p in points:
        p.setdefault("usable", True)
    groups = group_points(points)
    suggest_points(devices, groups, eid, 1, links, abbr, screens)
    return points


@pytest.mark.parametrize("name,area,tag,expected", [
    ("9#渣浆泵", "前脱矿", "QTK-ZJB9_YX", "high"),
    ("浮选9#渣浆泵", "前脱矿", "QTK-ZJB9_YX", "high"),
    ("9#渣浆泵（备用）", "前脱矿", "QTK-ZJB9_YX", "high"),
    ("9#渣浆泵电机", "前脱矿", "QTK-ZJB9_YX", "high"),
    ("渣浆泵(9号)", "前脱矿", "QTK-ZJB9_YX", "high"),
    ("九号渣浆泵", "前脱矿", "QTK-ZJB9_YX", "high"),
    ("1线9#渣浆泵", "前脱矿", "QTK-ZJB9_YX", "maybe"),
    ("1线9#渣浆泵", "前脱矿1线", "QTK-1ZJB9_YX", "high"),
    ("9#渣浆泵A", "前脱矿", "QTK-ZJB9_YX", "maybe"),
    ("渣浆泵9A", "前脱矿", "QTK-ZJB9_YX", "maybe"),
    ("渣浆泵9-2", "前脱矿", "QTK-ZJB9_YX", "maybe"),
    ("9#渣浆泵", "前脱矿车间", "QTK-ZJB09_YX", "high"),
    ("9#渣浆泵", "前脱矿厂房", "QTK-ZJB-09_YX", "high"),
    ("9#渣浆泵", "前脱矿工段", "QTK-ZJB_09_YX", "high"),
    ("9#渣浆泵", "前脱矿区", "QTK-ZJB9_YX", "high"),
    ("9#渣浆泵", "前脱矿系统", "QTK-ZJB9_YX", "high"),
    ("9#渣浆泵", "示范区 QTK", "qtk-zjb9_yx", "high"),
    ("9#渣浆泵", "", "QTK-ZJB9_YX", "maybe"),
    ("9#渣浆泵", "示范区", "QTK-ZJB9_YX", "maybe"),
    ("9#渣浆泵", "前脱矿", "ZJB_09_YX", "maybe"),
    ("9#渣浆泵", "前脱矿", "QTK-ZJB19_YX", None),
    ("十九号渣浆泵", "前脱矿", "QTK-ZJB9_YX", None),
    ("3号水泵", "WTK 88", "WTK-88SB3_dlxs", "high"),
    ("3号水泵", "WTK", "WTK-88SB3_dlxs", "maybe"),
    ("9#渣浆泵", "前脱矿", "FIT-9001-N-AIS", None),
    ("9#渣浆泵", "前脱矿", "DEMO_OTHER", None),
])
def test_name_prefix_and_area(name, area, tag, expected):
    devices = [_device(1, name, area)]
    point, = _suggest(devices, [_point(1, tag)])
    assert point["match"] == expected
    assert point["quick"] == point["suggested"] == (expected == "high")
    assert ("abbr" in point["why"]) == (expected is not None)
    assert "area" not in point["why"] or "abbr" in point["why"]
    group, = build_groups(devices, [_point(1, tag)], ABBR)
    assert bool(group["candidates"]) == (expected is not None)
    if tag != "ZJB_09_YX":  # 批量仍可以预选没有额外前缀、唯一命中的多字母类型
        assert group["best"] == (1 if expected == "high" else None)


@pytest.mark.parametrize("name", ["9#渣浆泵", "9号渣浆泵", "渣浆泵9", "渣浆泵(09号)", "九号渣浆泵"])
@pytest.mark.parametrize("abbr", [(), ABBR])
def test_type_with_and_without_dictionary(name, abbr):
    p, = _suggest([_device(1, name)], [_point(1)], abbr=abbr)
    assert (p["match"], p["why"]) == ("high", ["abbr", "area"])


def test_dictionary_takes_priority_over_pinyin_and_spaces_in_area():
    abbr = [dict(name="示范泵", abbr="ZJB"), dict(name="泵", abbr="B")]
    name = "浮选渣浆 ０９号 示范泵（备用）"
    assert parse_name(name, abbr) == ({"ZJB"}, "9")
    p, = _suggest([_device(1, name, "前 脱 矿 车 间")], [_point(1)], abbr=abbr)
    assert p["quick"]


@pytest.mark.parametrize("area,ok", [
    ("", False), ("WTK", False), ("WTK 188", False), ("WTK 8", False),
    ("88", False), ("WTK88", True), ("示范工段 WTK 088", True),
])
def test_location_is_not_a_code_or_name(area, ok):
    devices = [_device(1, "3号水泵", area, code="DEMO-88")]
    p, = _suggest(devices, [_point(1, "WTK-88SB3_DLXS")])
    assert p["match"] == ("high" if ok else "maybe")
    assert ("area" in p["why"]) == ok
    group, = build_groups(devices, [p], ABBR)
    assert group["best"] == (1 if ok else None)


@pytest.mark.parametrize("suffix", ["9A", "9-A", "9_A", "9-2", "9_2", "9.2", "09_02", "9__2", "9_2A"])
def test_variant_is_separate_from_parent(suffix):
    devices = [_device(1, code="QTK-ZJB9")]
    good = _point(1, linked=[1])
    branch = _point(2, f"QTK-ZJB{suffix}_GZ")
    _suggest(devices, [good, branch])
    assert good["match"] == "high"
    assert branch["match"] in ("maybe", None) and not branch["quick"] and not branch["suggested"]
    assert "linked" not in branch["why"] and "code" not in branch["why"]
    a, b = build_groups(devices, [good, branch], ABBR)
    assert a["best"] == 1 and b["best"] is None


@pytest.mark.parametrize("name", ["前脱矿车间9#渣浆泵", "浮选9#渣浆泵（备用）", "1线9#渣浆泵电机"])
@pytest.mark.parametrize("kind", ["DP19", "DP109", "DP1_09", "DP1-09"])
def test_explicit_abbreviation_with_digits(name, kind):
    devices = [_device(1, name, area="前脱矿车间 1线")]
    abbr = [dict(name="前脱矿车间", abbr="QTK"), dict(name="浮选", abbr="FX"),
            dict(name="渣浆泵", abbr="DP1"), dict(name="泵", abbr="B")]
    p, = _suggest(devices, [_point(1, f"QTK-1{kind}_YX")], abbr=abbr)
    assert p["quick"] and p["why"] == ["abbr", "area"]
    group, = build_groups(devices, [p], abbr)
    assert group["best"] == 1


def test_equivalent_prefixes_share_links_only_within_source():
    devices = [_device(1, area="")]
    points = [_point(i, f"QTK-{part}_YX", linked=[1] if i == 1 else [])
              for i, part in enumerate(("ZJB9", "ZJB09", "ZJB-09", "ZJB_09"), 1)]
    points.extend([_point(5, "QTK-ZJB9_2_GZ"), _point(6, source="Z")])
    _suggest(devices, points)
    assert [p["why"] for p in points] == [["linked", "abbr"]] * 4 + [["abbr"], ["abbr"]]
    assert [len(g["points"]) for g in build_groups(devices, points, ABBR)] == [4, 1, 1]


@pytest.mark.parametrize("field,reason", [("alias", "comment"), ("name", "comment"), ("screen", "screen")])
@pytest.mark.parametrize("text,ok", [
    (" ０９ 号 渣 浆 泵 运 行", True), ("09＃渣浆泵", True), ("九号渣浆泵", True),
    ("渣浆泵（０９号）", True), ("１９号渣浆泵", False), ("渣浆泵90", False),
])
def test_normalize_labels_and_numeric_boundaries(field, reason, text, ok):
    p = _point(1, "FIT-9001-N-AIS")
    if field == "alias":
        p["alias"] = text
    if field == "name":
        p["name"]["en"] = text
    screens = {1: [text]} if field == "screen" else {}
    devices = [_device(1)]
    _suggest(devices, [p], screens=screens)
    assert (p["match"], p["why"]) == (("maybe", [reason]) if ok else (None, []))
    assert not p["quick"] and not p["suggested"]
    group, = build_groups(devices, [p], ABBR, screens)
    assert group["candidates"] == ([dict(equipment_id=1, why=[reason])] if ok else [])


@pytest.mark.parametrize("source", ["comment", "screen"])
@pytest.mark.parametrize("wrong", ["19#渣浆泵", "渣浆泵（19号）", "19号", "9#渣浆泵A", "9-2号渣浆泵",
                                    "9#水泵", "DEMO-777", "9号渣浆泵和渣浆泵19", "QTK-ZJB19"])
def test_only_conflicting_point_is_downgraded(source, wrong):
    # 台账里没有 19 号。9 号水泵的序号相同、类型不同。
    devices = [_device(1), _device(2, "9#水泵", code="DEMO-777")]
    good = _point(1, text="09号渣浆泵运行")
    bad = _point(2, "QTK-ZJB9_GZ", wrong if source == "comment" else "")
    screens = {2: [wrong]} if source == "screen" else {}
    _suggest(devices, [good, bad], screens=screens)
    assert (good["match"], good["quick"], good["conflict"]) == ("high", True, False)
    assert (bad["match"], bad["quick"], bad["conflict"]) == ("maybe", False, True)
    group, = build_groups(devices, [good, bad], ABBR, screens)
    assert group["best"] is None


@pytest.mark.parametrize("label,conflict", [
    ("9号水泵", True), ("水泵（9号）", True), ("9号渣浆泵 9号水泵", True), ("19号渣浆泵", True),
    ("渣浆泵(9号)A", True), ("渣浆泵(9号)运行", False),
    ("电流 19A", False), ("渣浆泵 9 号", False), ("QTK-ZJB09_I", False),
])
def test_explicit_other_type_without_competitor_in_catalogue(label, conflict):
    p, = _suggest([_device(1)], [_point(1, text=label)])
    assert p["conflict"] is conflict and p["quick"] is not conflict


@pytest.mark.parametrize("source", ["comment", "screen"])
def test_production_line_in_label_must_agree_with_the_name(source):
    devices = [_device(1, "1线9#渣浆泵", "前脱矿1线")]
    labels = ["一线9号渣浆泵", "２线９号渣浆泵"]
    screens = {1: [labels[0]], 2: [labels[1]]} if source == "screen" else {}
    pts = [_point(i, f"QTK-1ZJB9_{signal}", "" if screens else labels[i - 1])
           for i, signal in enumerate(("YX", "GZ"), 1)]
    good, bad = _suggest(devices, pts, screens=screens)
    assert good["quick"] and not good["conflict"]
    assert bad["match"] == "maybe" and bad["conflict"] and not bad["quick"]
    group, = build_groups(devices, pts, ABBR, screens)
    assert group["best"] is None


@pytest.mark.parametrize("source", ["comment", "screen"])
def test_identical_candidates_do_not_hide_an_unknown_serial_or_a_total(source):
    devices = [_device(1)]
    points = [_point(1), _point(2, "QTK-ZJB9_GZ"), _point(3, "QTK-ZJB9_ACC", kind="number")]
    labels = ["9号渣浆泵运行", "9号渣浆泵与19号渣浆泵", "9号渣浆泵累计运行时间"]
    screens = {}
    for p, label in zip(points, labels):
        if source == "comment":
            p["alias"] = label
        else:
            screens[p["id"]] = [label]
    _suggest(devices, points, screens=screens)
    assert all(p["why"] == points[0]["why"] for p in points)
    assert [(p["match"], p["conflict"], p["quick"]) for p in points] == [
        ("high", False, True), ("maybe", True, False), ("high", False, False)]
    assert points[2]["quantity"] == "total" and not points[2]["suggested"]


def test_repeated_labels_do_not_share_quick_selection():
    points = [_point(i, f"QTK-ZJB9_{suffix}", "9号渣浆泵", kind="number", usable=i != 4)
              for i, suffix in enumerate(("DLXS", "ACC", "STATUS", "SPEED"), 1)]
    screens = {p["id"]: ["９号渣浆泵", "DEMO"] for p in points}
    _suggest([_device(1)], points, screens=screens)
    assert all(p["match"] == "high" and p["why"] == ["screen", "abbr", "comment", "area"] for p in points)
    for field in ("quick", "suggested"):
        assert [p[field] for p in points] == [True, False, False, False]


@pytest.mark.parametrize("eid", [1, 2])
def test_full_code_and_verified_type_belong_to_different_devices(eid):
    devices = [_device(1), _device(2, "示范泵", code="QTK-ZJB9")]
    p, = _suggest(devices, [_point(1)], eid=eid)
    assert p["match"] == "maybe" and p["conflict"] and not p["quick"]
    assert p["suggested"] == (eid == 2)
    group, = build_groups(devices, [p], ABBR)
    assert group["best"] is None


def test_unnumbered_comment_can_identify_a_loop_or_veto_another_pump():
    devices = [_device(1), _device(2, "示范泵")]
    p, = _suggest(devices, [_point(1, text="示范泵运行")])
    assert p["match"] == "maybe" and p["conflict"] and not p["quick"]
    loop, = _suggest(devices, [_point(2, "FIT-9001-N-AIS", "示 范 泵流量")], eid=2)
    assert loop["match"] == "maybe" and loop["why"] == ["comment"]


def test_loop_is_not_an_equipment_serial_and_link_stays_in_source():
    devices = [_device(1), _device(2, "9001号示范仪表")]
    abbr = ABBR + [dict(name="示范仪表", abbr="FIT")]
    points = [_point(1, "FIT-9001-N-AIS", linked=[1]), _point(2, "FIT-9001-N-ACC_1"),
              _point(3, "FIT-9001-N-AIS", source="Z")]
    _suggest(devices, points, abbr=abbr)
    assert [p["match"] for p in points] == ["maybe", "maybe", None]
    assert [p["why"] for p in points] == [["linked"], ["linked"], []]
    a, b = build_groups(devices, points, abbr)
    assert a["candidates"] == [dict(equipment_id=1, why=["linked"])] and not b["candidates"]
    devices[0]["code"] = "FIT-9001"
    _suggest(devices, points, abbr=abbr)
    assert all(p["match"] == "high" and "code" in p["why"] for p in points)
    assert [p["quick"] for p in points] == [True, False, True]
    assert [p["suggested"] for p in points] == [True, False, True]
    branch, = _suggest(devices, [_point(4, "FIT-9001_2_RUN")], abbr=abbr)
    assert not branch["suggested"] and not branch["quick"] and "code" not in branch["why"]


@pytest.mark.parametrize("tag,text,linked,usable,grade,quick,suggested", [
    ("DEMO_009_RUN", "", [], True, "high", True, True),
    ("DEMO_09_RUN", "", [2], True, "maybe", False, True),
    ("DEMO_09_RUN", "19号渣浆泵", [], True, "maybe", False, True),
    ("DEMO_09_ACC", "", [], True, "high", False, False),
    ("DEMO_09_RUN", "累计运行时间", [], True, "high", False, False),
    ("DEMO_09_ACC", "运行时间", [], True, "high", False, False),
    ("DEMO_09-ACC", "", [], True, "high", False, False),
    ("DEMO_09-STATUS", "", [], True, "high", False, False),
    ("DEMO_09_STATUS_word", "", [], True, "high", False, False),
    ("DEMO_09_RUN", "", [1], False, "high", False, True),
    ("DEMO_OTHER", "ＤＥＭＯ－０９ 运行", [], True, "maybe", False, True),
    ("DEMO_90_RUN", "", [], True, None, False, False),
    ("DEMO_9A_RUN", "", [], True, None, False, False),
    ("DEMO_9_2_RUN", "", [], True, None, False, False),
])
def test_legacy_complete_code_and_quick(tag, text, linked, usable, grade, quick, suggested):
    device = _device(1, area="", code="DEMO-9")
    point = _point(1, tag, text, linked=linked, usable=usable, kind="number")
    _suggest([device], [point])
    assert (point["match"], point["quick"], point["suggested"]) == (grade, quick, suggested)


@pytest.mark.parametrize("code,other,text,hit", [
    ("DEMO-9", "DEMO-2", "电流 XDEMO-09", False),
    ("DEMO-9", "DEMO-2", "电流 XDEMO-09、DEMO_09 运行", True),
    ("DEMO-9", "DEMO-2", "电流 DEMO_09_2", False),
    ("09-DEMO", "9-DEMO2", "电流 0009-DEMO 运行", True),
    ("09-DEMO", "9-DEMO2", "电流 19-DEMO 运行", False),
    ("DEMO-9", "QTK-ZJB9", "电流 ＤＥＭＯ ０９", True),
])
def test_common_code_prefix_preserves_boundaries(code, other, text, hit):
    devices = [_device(1, code=code), _device(2, code=other)]
    p, = _suggest(devices, [_point(1, "FIT-9001-N-AIS", text)])
    assert p["suggested"] == hit and p["why"] == (["comment"] if hit else [])
    group, = build_groups(devices, [p], ABBR)
    assert bool(group["candidates"]) == hit


def test_index_includes_every_competitor_before_bulk_limit():
    devices = [_device(i) for i in range(1, 13)]
    p, = _suggest(devices, [_point(1)], eid=12)
    assert p["match"] == "maybe" and p["conflict"] and not p["quick"]
    assert p["why"] == ["abbr", "area"]
    group, = build_groups(devices, [p])
    assert [c["equipment_id"] for c in group["candidates"]] == list(range(1, 9))
    group, = build_groups(devices, [p], allowed={12})
    assert group["candidates"] == [dict(equipment_id=12, why=["abbr"])] and group["best"] is None


def test_single_performance():
    devices = [_device(i, f"{i}#渣浆泵", "前脱矿车间") for i in range(1, 501)]
    points = [_point(i * 10 + n, f"QTK-ZJB{i}_DLXS_{n}", f"{i:02d}号渣浆泵电流", kind="number")
              for i in range(1, 501) for n in range(10)]
    # 并行跑时不计等待 CPU 的时间。每次都建完整索引、分组、识别量类并逐点分级。
    times = []
    for _ in range(3):
        start = process_time()
        _suggest(devices, points, eid=499)
        times.append(process_time() - start)
    assert sorted(times)[1] < 0.2
    assert [p["id"] for p in points if p["quick"]] == list(range(4990, 5000))


def _url(eid):
    return f"/api/equipment/{eid}/wincc-points"


def _read(client, headers, eid):
    response = client.get(_url(eid), headers=headers)
    assert response.status_code == 200, response.text
    return {p["id"]: p for p in response.json()["items"]}


@pytest.mark.parametrize("lang,head,variable", [
    ("zh", "9号渣浆泵 电流", "9号渣浆泵 转速"),
    ("sr", "DEMO Struja", "DEMO 转速"),
    ("en", "DEMO Pump 电流", "DEMO Pump Speed"),
])
def test_reports_keep_language_fallback_and_variable_precedence(lang, head, variable):
    labels = dict(label_zh="9号渣浆泵", label_sr="DEMO", label_en="DEMO Pump")
    data = dict(items=[
        dict(type="text", g=1, col=0, row=1, **labels),
        dict(type="text", g=1, col=1, row=0, label_zh="电流", label_sr="Struja"),
        dict(type="value", g=1, col=1, row=1, bind=dict(value=1)),
        dict(type="value", g=1, col=2, row=1, bind=dict(value=2), label_zh="电流"),
        dict(type="value", g=1, col=2, row=2, bind=dict(value=3), label_zh="电流"),
    ], pipes=[
        dict(**labels, vars=[dict(point=2, label_zh="转速", label_en="Speed")]),
        dict(type="value", g=[], row={}, col=1, label_zh="电流", bind=dict(value=4)),
    ])
    db = SimpleNamespace(scalars=lambda query: [SimpleNamespace(data=data)])
    assert reports.screen_names(db, None, lang) == ({1: head, 2: variable, 3: "电流", 4: "电流"}, {})


@pytest.mark.parametrize("origin", ["shape", "back", "var", "panel"])
def test_labels_are_point_specific_and_require_visible_screen(client, leader_h, admin_h, demo, origin):
    eid, pid, other = demo["pump"], demo["run"], demo["amps"]
    text = "０９ 号 渣浆泵 仅画面"
    items = {
        "shape": [dict(name_zh=text, bind=dict(run=pid, mul=other))],
        "back": [dict(name_zh=text, bind=dict(back=pid, backOn=other, backRun=True))],
        "var": [dict(vars=[dict(point=pid, label_sr=text), dict(point=other, label_en="DEMO")],
                     bind=dict(level=other))],
        "panel": [
            dict(type="text", g="DEMO_A", row=2, col=0, label_en=text),
            dict(type="text", g="DEMO_A", row=0, col=1, label_zh="电流"),
            dict(type="value", g="DEMO_A", row=2, col=1, label_zh="电流", bind=dict(value=pid)),
            dict(type="value", g="DEMO_A", row=3, col=1, bind=dict(value=other)),
            dict(type="value", g="DEMO_B", row=2, col=1, bind=dict(value=other)),
        ],
    }[origin]
    with SessionLocal.begin() as db:
        plant = db.get(WinccSource, "Y").plant_id
        db.get(WinccPoint, pid).item_id = "FIT-9001-N-AIS"
        db.get(WinccPoint, other).item_id = "FIT-9002-N-AIS"
        screen = WinccScreen(name_zh="DEMO", data=dict(pipes=items))
        db.add(screen)
        db.flush()
        sid = screen.id

    def check(headers, visible):
        response = client.get(_url(eid), headers=headers)
        assert response.status_code == 200 and "仅画面" not in response.text
        by_id = {p["id"]: p for p in response.json()["items"]}
        assert (by_id[pid]["match"], by_id[pid]["why"]) == (("maybe", ["screen"]) if visible else (None, []))
        assert not by_id[pid]["quick"] and not by_id[pid]["suggested"]
        assert by_id[other]["match"] is None and by_id[other]["why"] == []
        batch = client.get(URL + "/groups", headers=headers)
        assert batch.status_code == 200 and "仅画面" not in batch.text
        groups = {g["points"][0]["id"]: g for g in batch.json()["groups"]}
        assert not groups[other]["candidates"]
        assert any(c == dict(equipment_id=eid, why=["screen"]) for c in groups[pid]["candidates"]) is visible

    _grant()
    check(leader_h, False)
    _grant(**{"wincc.view": "all"})
    with SessionLocal.begin() as db:
        db.merge(PlantSetting(plant_id=plant, key="wincc_view", value={"default": {"screens": []}}))
    check(leader_h, False)
    check(admin_h, True)
    with SessionLocal.begin() as db:
        db.get(PlantSetting, (plant, "wincc_view")).value = {"default": {"screens": [sid]}}
    check(leader_h, True)


@pytest.mark.parametrize("rival,competes", [
    ("other", True), ("shared", True), ("foreign", False), ("retired", False),
])
def test_rivals_include_local_and_shared_active_devices_only(client, leader_h, demo, rival, competes):
    with SessionLocal.begin() as db:
        e = db.get(Equipment, demo[rival])
        e.name_zh, e.area_zh = "09号渣浆泵", "前脱矿系统"
    _grant()
    p = _read(client, leader_h, demo["pump"])[demo["run"]]
    assert p["why"] == ["abbr", "area"]
    assert (p["match"], p["conflict"], p["quick"]) == (("maybe", True, False) if competes else ("high", False, True))
    batch = client.get(URL + "/groups", headers=leader_h).json()
    group, = batch["groups"]
    assert group["best"] == (None if competes else demo["pump"])
    assert group["candidates"] == [dict(equipment_id=demo["pump"], why=["abbr"])]
    assert [e["id"] for e in batch["equipment"]] == [demo["pump"]]


def test_invisible_rival_and_link_cannot_leak(client, leader_h, demo):
    # 查看权限仅来自自己班组的一条在办任务。另一个单位的设备仍参与竞争。
    eid, other, pid = demo["pump"], demo["other"], demo["run"]
    task(client, leader_h, eid, "fault")
    _grant(**{"equipment.view": "none", "equipment.manage": "all", "wincc.view": "all"})
    assert client.get(_url(other), headers=leader_h).status_code == 403
    with SessionLocal.begin() as db:
        rival = db.get(Equipment, other)
        rival.code, rival.name_zh, rival.area_zh = "DEMO_HIDDEN", "9#渣浆泵", "前脱矿车间"
    for linked in (False, True):
        if linked:
            with SessionLocal.begin() as db:
                db.get(Equipment, other).name_zh = "示范隐藏设备"
                db.add(EquipmentPoint(equipment_id=other, point_id=pid))
                db.add(WinccScreen(name_zh="DEMO", data=dict(items=[dict(
                    vars=[dict(point=pid, label_zh="示范隐藏设备 DEMO_HIDDEN")])])))
        single = client.get(_url(eid), headers=leader_h)
        batch = client.get(URL + "/groups", headers=leader_h)
        assert single.status_code == batch.status_code == 200
        for response in (single, batch):
            assert "DEMO_HIDDEN" not in response.text and "示范隐藏设备" not in response.text
        p = next(p for p in single.json()["items"] if p["id"] == pid)
        assert p["others"] == [] and p["why"] == ["abbr", "area"]
        assert p["shared"] is linked
        assert p["match"] == "maybe" and p["conflict"] and not p["quick"] and not p["suggested"]
        group, = batch.json()["groups"]
        assert group["best"] is None and group["candidates"] == [dict(equipment_id=eid, why=["abbr"])]
        run = next(row for row in group["points"] if row["id"] == pid)
        assert run["linked"] == [] and run["linked_roles"] == {} and run["linked_bits"] == {}
        assert run["hidden_links"] == int(linked)


def test_ninth_candidate_still_shown_in_single_api(client, admin_h, demo):
    with SessionLocal.begin() as db:
        original = db.get(Equipment, demo["pump"])
        rows = [Equipment(code=f"DEMO_EXTRA_{i}", name_zh="9号渣浆泵", area_zh="前脱矿车间",
                          source_lang="zh", created_by=original.created_by, updated_by=original.updated_by,
                          department_id=original.department_id) for i in range(10)]
        db.add_all(rows)
        db.flush()
        eid = rows[-1].id
    group, = client.get(URL + "/groups", headers=admin_h).json()["groups"]
    assert len(group["candidates"]) == 8 and eid not in {c["equipment_id"] for c in group["candidates"]}
    p = _read(client, admin_h, eid)[demo["amps"]]
    assert (p["match"], p["why"], p["conflict"], p["quick"]) == ("maybe", ["abbr", "area"], True, False)


def test_get_put_order_status_word_and_legacy_links(client, admin_h, demo):
    eid = demo["pump"]
    with SessionLocal.begin() as db:
        db.get(Equipment, eid).code = "QTK-ZJB9"
        db.add_all([
            WinccPoint(source="Y", item_id="DEMO_FIRST", kind="number"),
            WinccPoint(source="Y", item_id="FIT-9001-N-AIS", alias="９ 号 渣浆泵", kind="number"),
            WinccPoint(source="Y", item_id="QTK-ZJB9_ACC", kind="number"),
        ])
        db.add(WinccScreen(name_zh="DEMO", data={"items": [dict(bind=dict(run=demo["amps"], runBit=0))]}))
        db.add(EquipmentPoint(equipment_id=eid, point_id=demo["off"], run_bit=3))
        db.get(WinccPoint, demo["off"]).kind = "number"
    url = _url(eid)
    got = client.get(url, headers=admin_h).json()
    old = next(i for i in got["items"] if i["linked"])
    assert old["id"] == demo["off"] and not old["usable"] and not old["quick"]
    assert old["quantity"] == "status" and old["run_bit"] == 3
    assert [p["item_id"] for p in got["items"]] == [
        "DEMO_8_OFF", "QTK-ZJB9_ACC", "QTK-ZJB9_YX", "QTK-ZJB9_dlxs", "FIT-9001-N-AIS", "DEMO_FIRST"]
    for p in got["items"][1:4]:
        assert p["match"] == "high" and "code" in p["why"]
        assert p["quick"] == p["suggested"] == (p["id"] == demo["run"])
    assert got["items"][3]["quantity"] == "status" and got["items"][3]["bits"]["run"] == 0
    body = dict(rev=got["rev"], items=[dict(point_id=demo["off"]), dict(point_id=demo["run"], role="run")])
    saved = client.put(url, headers=admin_h, json=body)
    assert saved.status_code == 200 and saved.json()["rev"] != got["rev"]
    assert client.put(url, headers=admin_h, json=body).status_code == 409
    assert saved.json() == client.get(url, headers=admin_h).json()
    assert saved.json()["items"][0]["run_bit"] == 3
    assert [p["id"] for p in saved.json()["items"] if p["linked"]] == [demo["off"], demo["run"]]
    assert "linked" in next(p for p in saved.json()["items"] if p["id"] == demo["amps"])["why"]


def test_visible_link_other_blocks_quick_but_keeps_legacy_code(client, admin_h, demo):
    with SessionLocal.begin() as db:
        db.get(Equipment, demo["pump"]).code = "QTK-ZJB9"
        db.add(EquipmentPoint(equipment_id=demo["other"], point_id=demo["run"]))
    p = _read(client, admin_h, demo["pump"])[demo["run"]]
    assert p["others"] == ["DEMO-8"]
    assert p["match"] == "maybe" and p["conflict"] and not p["quick"] and p["suggested"]
    assert p["why"] == ["code", "abbr", "area"]


@pytest.mark.parametrize("name", ["9A渣浆泵", "9-2渣浆泵", "9#渣浆泵A", "渣浆泵9A", "渣浆泵9-2"])
def test_no_dictionary_does_not_drop_a_qualifier(name):
    devices = [_device(1, name, code="QTK-ZJB9")]
    p, = _suggest(devices, [_point(1)], abbr=[])
    assert p["match"] == "maybe" and not p["quick"]
    group, = build_groups(devices, [p])
    assert group["best"] is None


@pytest.mark.parametrize("field", ["alias", "screen"])
def test_multiple_codes_in_one_label_are_conflicting(field):
    devices = [_device(1), _device(2, "示范泵")]
    p = _point(1)
    text = "DEMO-1 / DEMO-2"
    screens = {1: [text]} if field == "screen" else {}
    if field == "alias":
        p["alias"] = text
    _suggest(devices, [p], screens=screens)
    assert p["match"] == "maybe" and p["conflict"] and not p["quick"]
    group, = build_groups(devices, [p], ABBR, screens)
    assert group["best"] is None


def test_other_status_word_never_suggested_even_for_complete_code(client, admin_h, demo):
    with SessionLocal.begin() as db:
        db.get(Equipment, demo["pump"]).code = "QTK-ZJB9"
        db.add(EquipmentPoint(equipment_id=demo["other"], point_id=demo["amps"], run_bit=12))
    p = _read(client, admin_h, demo["pump"])[demo["amps"]]
    assert p["others"] == ["DEMO-8"] and "code" in p["why"]
    assert p["conflict"] and not p["suggested"] and not p["quick"]
    assert p["run_bit"] is None and p["fault_bit"] is None and p["bits"] is None


def test_dictionary_is_read_by_both_apis_and_items_sorted_by_tag(client, admin_h, demo):
    eid = demo["pump"]
    with SessionLocal.begin() as db:
        db.get(Equipment, eid).name_zh = "浮选9号示范泵电机"
        db.add(WinccSource(code="X", name="DEMO_X", allowed_ip=""))
        db.add(WinccPoint(source="X", item_id="QTK-ZJB9_speed", kind="number"))
        db.add(WinccPoint(source="Y", item_id="QTK-ZJB9_amps", kind="number"))
        db.add(WinccPoint(source="Y", item_id="DEMO_OTHER", kind="number"))
    assert all(p["match"] is None for p in _read(client, admin_h, eid).values())
    body = dict(rev=0, items=[dict(name="示范泵", abbr="ZJB")])
    assert client.put(URL + "/abbr", headers=admin_h, json=body).status_code == 200
    items = list(_read(client, admin_h, eid).values())
    assert [p["match"] for p in items] == ["high"] * 4 + [None]
    assert [p["item_id"] for p in items[:-1]] == sorted(p["item_id"] for p in items[:-1])
    batch = client.get(URL + "/groups", headers=admin_h).json()
    groups = [g for g in batch["groups"] if g["prefix"] == "QTK-ZJB9"]
    assert {g["source"] for g in groups} == {"X", "Y"}
    assert all(g["best"] == eid for g in groups)
