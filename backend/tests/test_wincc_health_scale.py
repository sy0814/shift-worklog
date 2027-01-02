"""智能分析的倍率默认跟着画面（虚构数据）。"""

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import HealthCase, HealthSetup, WinccPoint, WinccScreen
from app.wincc import health, screen_scale
from tests import mill_demo
from tests.test_wincc_health import HOUR, detail, mill, run  # noqa: F401

CURRENT = "球磨机 变频器电流"


def raw(name, back, value):
    return value * 10 if name == CURRENT else value  # 采到的是工程值的 10 倍


def screen(mill, *items, plant=None):
    with SessionLocal() as db:
        db.add(WinccScreen(plant_id=plant or db.get(HealthSetup, mill.eid).plant_id, name_zh="演示画面",
                           data={"items": [dict(id=f"i{n}", type="value", **x) for n, x in enumerate(items)]}))
        db.commit()


def value(mill, mul=None, **more):
    bind = {"value": mill.points[CURRENT]} | ({} if mul is None else {"mul": mul})
    return dict(bind=bind, **more)


def slot(mill, **change):
    with SessionLocal() as db:
        s = db.get(HealthSetup, mill.eid)
        slots = dict(s.config["slots"])
        slots["current"] = {k: v for k, v in (slots["current"] | change).items() if v is not None}
        s.config = s.config | {"slots": slots}
        db.commit()


def current(client, mill):
    d = detail(client, mill)
    now = next((x for x in d["now"] if x["series"] == "current"), dict(value=None))
    issues = {i for q in d["quality"] if q["slot"] == "current" for i in q["issues"]}
    return now["value"], issues, d


def test_unset_scale_follows_the_screen(client, mill):
    slot(mill, checked=False)  # 早先存的：倍率 1、没核对
    run(mill, raw)
    got, issues, _ = current(client, mill)
    assert got is None and "range" in issues  # 没有画面说明时照旧
    screen(mill, value(mill, .1, unit="A"))
    got, issues, d = current(client, mill)
    assert got == pytest.approx(800, abs=10) and not issues
    assert d["setup"]["scales"]["current"] == .1 and d["setup"]["slots"]["current"]["auto"]
    assert next(x for x in d["now"] if x["series"] == "current")["median"] == pytest.approx(800, abs=10)
    r = client.get(f"/api/wincc/health/{mill.eid}/series?key=current&days=7", headers=mill.admin)
    assert max(x for x in r.json()["avg"] if x is not None) == pytest.approx(808, abs=5)


def test_equipment_variable_on_the_screen_counts(client, mill):
    slot(mill, checked=False)
    run(mill, raw)
    screen(mill, dict(bind={}, vars=[dict(id="v", point=mill.points[CURRENT], mul=.1, unit=" a ")]))
    assert current(client, mill)[0] == pytest.approx(800, abs=10)


def test_entered_scale_wins_but_difference_is_shown(client, mill):
    run(mill, raw)
    screen(mill, value(mill, .1))
    slot(mill, scale=.2)  # 已核对
    got, issues, _ = current(client, mill)
    assert got == pytest.approx(1600, abs=20) and issues == {"screen"}
    slot(mill, scale=1, auto=False, checked=False)  # 明确填 1
    assert "screen" in current(client, mill)[1]


def test_disagreeing_screens_are_not_guessed(client, mill):
    slot(mill, auto=True)
    run(mill, raw)
    screen(mill, value(mill, .1), value(mill, .01))
    got, issues, _ = current(client, mill)
    assert got is None and "scale" in issues
    slot(mill, auto=False, scale=.1)
    assert not current(client, mill)[1]
    slot(mill, scale=1)
    assert "screen" in current(client, mill)[1]


def test_points_missing_on_the_screen_are_not_guessed(client, mill):
    with SessionLocal() as db:
        s = db.get(HealthSetup, mill.eid)
        s.config = s.config | {"slots": s.config["slots"] | {"feed_temp": s.config["slots"]["feed_temp"] | {"auto": True}}}
        db.commit()
    run(mill)
    screen(mill, dict(bind={"value": mill.points[mill_demo.BEARING], "mul": .1}))
    d = detail(client, mill)
    assert d["setup"]["scales"]["feed_temp"] is None and all(x["value"] is None for x in d["now"] if x["series"] == "feed_temp")
    assert {"scale"} == {i for q in d["quality"] if q["slot"] == "feed_temp" for i in q["issues"]}


def test_screen_point_connected_later_counts(client, mill):
    slot(mill, auto=True)
    run(mill, raw)
    screen(mill, dict(bind={"mul": .1}, wait={"value": ["M", "DEMO_01"]}))
    assert current(client, mill)[0] == pytest.approx(800, abs=10)


def test_other_units_and_other_plants_are_ignored(client, mill):
    slot(mill, auto=True)
    run(mill, raw)
    screen(mill, value(mill, .0001, unit="kA"))
    assert "unit" in current(client, mill)[1]
    screen(mill, value(mill, .1, unit="A"))
    assert current(client, mill)[0] == pytest.approx(800, abs=10)
    with SessionLocal() as db:
        other = next(p for p in db.scalars(select(health.Plant.id)) if p != db.get(HealthSetup, mill.eid).plant_id)
    screen(mill, value(mill, .01), plant=other)
    assert current(client, mill)[0] == pytest.approx(800, abs=10)


def test_bad_screen_data_is_skipped(mill):
    screen(mill, value(mill, 0), value(mill, -1), dict(bind={"value": True, "mul": 2}), dict(vars=[dict(point="x")]))
    with SessionLocal() as db:
        setup = db.get(HealthSetup, mill.eid)
        assert mill.points[CURRENT] not in screen_scale.shown(db, setup.plant_id)


def test_changed_screen_scale_redoes_only_affected_cards(mill):
    first, = run(mill, mill_demo.rising)
    with SessionLocal() as db:
        setup = db.get(HealthSetup, mill.eid)
        slots = {k: v | dict(auto=True) for k, v in setup.config["slots"].items()}
        setup.config = setup.config | {"slots": slots}
        db.commit()
    screen(mill, value(mill, .5))  # 和轴承温度无关，卡留着
    health.run_due(mill.now + HOUR)
    with SessionLocal() as db:
        assert db.scalars(select(HealthCase.id)).all() == [first.id]
        assert db.get(HealthSetup, mill.eid).config["screen_scale"] == {"current": .5}
    screen(mill, *(dict(bind={"value": mill.points[n], "mul": .5}) for n, _, _, _ in mill_demo.POINTS
                   if "固定端轴承" in n))
    health.run_due(mill.now + 2 * HOUR)
    with SessionLocal() as db:
        case, = db.scalars(select(HealthCase)).all()
        assert case.evidence["signals"][0]["median"] == pytest.approx(29, abs=.1)


def test_saving_keeps_auto_and_unchanged_setup_keeps_cards(client, mill):
    case, = run(mill, mill_demo.rising)
    d = detail(client, mill)
    body = {k: d["setup"][k] for k in ("rev", "enabled", "paused", "slots", "params", "baseline_until")}
    r = client.put(f"/api/wincc/health/{mill.eid}", json=body, headers=mill.admin)
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.get(HealthCase, case.id) is not None
    body["rev"] = r.json()["rev"]
    body["slots"]["current"] |= dict(auto=True, scale=3)
    assert client.put(f"/api/wincc/health/{mill.eid}", json=body, headers=mill.admin).status_code == 200
    got = detail(client, mill)["setup"]["slots"]["current"]
    assert got["auto"] and got["scale"] == 1


def test_old_page_does_not_change_the_choice(client, mill):
    slot(mill, auto=False, scale=1, checked=False)
    case, = run(mill, mill_demo.rising)
    d = detail(client, mill)
    body = {k: d["setup"][k] for k in ("enabled", "slots", "params", "baseline_until")} | dict(
        rev=d["setup"]["rev"], paused=True)
    for s in body["slots"].values():
        del s["auto"]
    r = client.put(f"/api/wincc/health/{mill.eid}", json=body, headers=mill.admin)
    assert r.status_code == 200, r.text
    assert detail(client, mill)["setup"]["slots"]["current"]["auto"] is False
    with SessionLocal() as db:
        assert db.get(HealthCase, case.id) is not None


def test_changed_working_condition_redoes_every_card_but_not_reviewed(client, mill):
    first, = run(mill, mill_demo.rising)
    with SessionLocal() as db:
        db.get(HealthCase, first.id).verdict = "real"
        db.add(HealthCase(equipment_id=mill.eid, plant_id=first.plant_id, rule="lub", grp="lub", level=1, score=1,
                          start=mill.hour - 90 * 24 * HOUR, end=mill.hour - 90 * 24 * HOUR,
                          last_seen=mill.hour - 90 * 24 * HOUR, rule_version=1, evidence={"signals": []}))
        s = db.get(HealthSetup, mill.eid)
        s.config = s.config | {"slots": s.config["slots"] | {"power": s.config["slots"]["power"] | {"auto": True}}}
        db.commit()
    screen(mill, dict(bind={"value": mill.points["球磨机 功率"], "mul": .5}))
    r = client.post(f"/api/wincc/health/{mill.eid}/recompute", headers=mill.admin)
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.scalars(select(HealthCase.id).where(HealthCase.rule == "lub")).all() == []
        assert db.get(HealthCase, first.id).verdict == "real"
        assert db.get(HealthSetup, mill.eid).config["screen_scale"] == {"power": .5}


def test_first_follow_of_an_old_setup_redoes_cards(mill):
    first, = run(mill, mill_demo.rising)
    with SessionLocal() as db:
        s = db.get(HealthSetup, mill.eid)
        s.config = s.config | {"slots": {k: v | dict(checked=False) for k, v in s.config["slots"].items()}}  # 没有 auto
        db.commit()
    screen(mill, *(dict(bind={"value": mill.points[n], "mul": .5}) for n, _, _, _ in mill_demo.POINTS
                   if "固定端轴承" in n))
    health.run_due(mill.now + HOUR)
    with SessionLocal() as db:
        case, = db.scalars(select(HealthCase)).all()
        assert case.evidence["signals"][0]["median"] == pytest.approx(29, abs=.1)
        assert set(db.get(HealthSetup, mill.eid).config["screen_scale"]) == {"feed_temp"}


def test_unclear_working_condition_stops_judging(client, mill):
    slot_name = "球磨机 功率"
    with SessionLocal() as db:
        s = db.get(HealthSetup, mill.eid)
        s.config = s.config | {"slots": s.config["slots"] | {"power": s.config["slots"]["power"] | {"auto": True}}}
        db.commit()
    screen(mill, *(dict(bind={"value": mill.points[slot_name], "mul": m}) for m in (1, .5)))
    assert run(mill, mill_demo.rising) == []
    d = detail(client, mill)
    assert d["setup"]["scales"]["power"] is None and d["groups"]["bearing"] == "nodata"


def test_choose():
    def pick(*shown, own="", spec="A"):
        return screen_scale.choose(dict(enumerate(shown)), dict.fromkeys(range(len(shown)), own), spec)
    assert pick({(.1, "a")}, {(.1, "")}) == (.1, None)
    assert pick({(.1, "a")}, ()) == (None, "scale")
    assert pick({(1., "a")}, ()) == (1, None)
    assert pick({(.1, "a"), (.2, "a")}, {(1., "ka")}) == (None, "scale")
    assert pick({(.1, "a")}, {(1., "ka")}) == (None, "scale")
    assert pick({(1., "ka")}) == (None, "unit")
    assert pick({(.001, "")}, own="W", spec="kW") == (None, "unit")


def test_custom_template_follows_too(mill):
    """不是球磨机模板的设备：单位、工况量、规则名都从它自己的模板里取。"""
    def item(key, **more):
        return dict(key=key, kind="num", unit="A", low=0, high=5000, multi=False, group="g", judge=None, tol=None,
                    limit=None, min_delta=None, words=[], names={}) | more
    with SessionLocal() as db:
        s = db.get(HealthSetup, mill.eid)
        data = dict(items=[item("amp", judge="rise", limit=5), item("load", unit="kW", tol=8, judge="rise", limit=5)], diffs=[])
        s.config = dict(template=dict(ref="t:1", data=data), params={}, slots=dict(
            amp=dict(points=[mill.points[CURRENT]], auto=True), load=dict(points=[mill.points["球磨机 功率"]], auto=True)))
        for rule, ref in (("i:amp", "t:1"), ("i:load", "t:1"), ("lub", ""), ("i:gone", "t:1")):
            db.add(HealthCase(equipment_id=mill.eid, plant_id=s.plant_id, rule=rule, grp="g", level=1, score=1, start=0,
                              end=HOUR, last_seen=HOUR, rule_version=1, template=ref, evidence={"signals": []}))
        db.commit()
    mill_demo.fill(mill.h, mill.points, mill.hour, raw)
    screen(mill, value(mill, .1))

    def left():
        return set(db.scalars(select(HealthCase.rule)))
    with SessionLocal() as db:
        s = db.get(HealthSetup, mill.eid)
        assert health.follow_screen(db, s) and s.config["screen_scale"] == {"amp": .1}
        assert left() == {"i:load", "lub", "i:gone"}
        data = health.load(db, s, mill.hour - 5 * HOUR, mill.hour + HOUR)[0]
        assert data.series["amp"][mill.hour] == pytest.approx(800, abs=10)
    screen(mill, dict(bind={"value": mill.points["球磨机 功率"], "mul": .5}))  # 工况量变了，本模板的全部作废
    with SessionLocal() as db:
        assert health.follow_screen(db, db.get(HealthSetup, mill.eid)) and left() == {"lub", "i:gone"}
