"""厂内计算测点。所有来源、位号和样本均为虚构。"""

import itertools
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import perf_counter
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from app import permissions, translation_service
from app.db import SessionLocal, engine
from app.models import AppSetting, AuditLog, Plant, Role, User, WinccCalc, WinccPoint, WinccSource
from app.routers import equipment_point_hints, wincc
from app.wincc import ai, calc, calcs, reports, screen_scale, screens, store
from .test_equipment_stats import eq

API = "/api/wincc"
NOW = 1800000000  # UTC 整点
WEEK = 7 * store.DAY


def num(*rows, mode="seq", absolute=False):
    return dict(mode=mode, abs=absolute, rows=[dict(op=op, x=x) for op, x in rows])


def ratio(a=1, b=2):
    return dict(kind="number", calc=num(("+", dict(point=a)), ("/", dict(point=b))), when=None, other=None)


def switch(point, bit=None, op="on", invert=False):
    return {"point": point, "bit": bit, "op": op, "not": invert}


def condition(*rows, mode="all"):
    return dict(kind="bool", cond=dict(mode=mode, rows=list(rows)))


def payload(definition, **kw):
    return {"name_en": "Demo", "def": definition, "decimals": 2, "unit": ""} | kw


def test_three_values():
    for mode, a, b in itertools.product(("any", "all"), (False, True, None), (False, True, None)):
        for negate in (True, False):
            cond = condition(switch(1), switch(2), mode=mode)
            program = calc.Program(condition({"group": cond["cond"], "not": negate}))
            decisive = mode == "any"
            want = decisive if decisive in (a, b) else None if None in (a, b) else not decisive
            if negate and want is not None:
                want = not want
            result = program.evaluate({1: a, 2: b})
            assert result["value"] is want and result["why"] == ("na" if want is None else None)
            assert result["steps"]["cond.0.g.0"]["v"] is a
            assert result["steps"]["cond.0"]["v"] is want
            raw = program.sample({1: [a], 2: [b]}, 0, None)
            assert (raw == "na") if want is None else (raw is want)


def test_math_bits_paths_and_conditional():
    program = calc.Program(ratio())
    assert program.evaluate({1: 4, 2: 0})["why"] == "div0"
    assert program.evaluate({1: 1e308, 2: 1e-300})["why"] == "range"
    assert program.evaluate({1: 0})["why"] == "na"
    for bit, value, want in [(31, -1, True), (0, 2.0, False), (1, 2, True), (1, 2.5, None)]:
        got = calc.Program(condition(switch(1, bit))).evaluate({1: value})
        assert got["value"] is want and got["why"] == ("bit" if want is None else None)
    inner = num(("+", dict(point=1)), ("+", dict(num=6)), mode="min")
    outer = num(("+", dict(group=inner)), ("-", dict(num=10)), ("*", dict(num=3)), absolute=True)
    definition = dict(kind="number", calc=outer, when=condition(switch(2, op="off"))["cond"], other=32)
    prog = calc.Program(definition)
    got = prog.evaluate({1: 8, 2: 0}, {1: 14, 2: 20})
    assert got["value"] == 12 and got["at"] == 14
    assert got["steps"]["calc.0.g.1"] == dict(v=6, why=None, run=6)
    assert got["steps"]["calc.2"]["run"] == -12
    assert got["steps"]["calc"]["v"] == 12
    assert prog.evaluate({1: 8})["why"] == "na"
    got = prog.evaluate({2: 1}, {1: 1, 2: 20})
    assert got["value"] == 32 and got["why"] is None and got["at"] == 20
    assert calc.Program(definition | dict(other=None)).evaluate({2: 1})["value"] is None
    comparison = {"l": {"group": inner | dict(mode="max")}, "r": {"num": 7}, "op": "<", "not": True}
    got = calc.Program(condition(comparison)).evaluate({1: 8})
    assert got["steps"]["cond.0.l.1"]["run"] == 8
    assert got["steps"]["cond.0"] == dict(l=8, r=7, v=True, why=None)
    with pytest.raises(ValueError):  # 组里不能再嵌套计算组
        calc.Program(condition({"group": condition(comparison)["cond"], "not": False}))


@pytest.fixture
def site(client, admin_h, monkeypatch, _db_snapshot):
    _db_snapshot()
    monkeypatch.setattr(calcs, "_present", set())
    monkeypatch.setattr(wincc, "millis", lambda: NOW * 1000)
    monkeypatch.setattr(translation_service, "enqueue_translations", lambda: None)
    with SessionLocal.begin() as db:
        pid = db.scalar(select(Plant.id).filter_by(code="concentrator"))
        db.add_all([WinccSource(code=c, plant_id=pid, name="Demo " + c, enabled=True,
                                allowed_ip="192.0.2.1", key_enc="demo") for c in "AB"])
        points = [WinccPoint(source=src, item_id=f"Demo_{i}", kind=kind) for i, (src, kind) in
                  enumerate([("A", "number"), ("A", "number"), ("A", "bool"), ("B", "number")])]
        db.add_all(points)
        db.flush()
        a, b, flag, other = [p.id for p in points]
    now = NOW * 1000
    values = {str(a): [8, 192, now - 5000], str(b): [2, 192, now - 1000], str(flag): [1, 192, now]}
    raw = dict(last_at=now, sample_at=now, period_ms=1000, values=values, alarms={str(a): "hi"})
    monkeypatch.setattr(store.history(), "live", lambda: {"A": raw})

    def api(method, path, body=None, status=200, headers=admin_h, **params):
        r = client.request(method, API + path, headers=headers, json=body, params=params)
        assert r.status_code == status, (path, r.text[:800])
        return r.json() if r.content else None

    return SimpleNamespace(api=api, pid=pid, a=a, b=b, flag=flag, other=other, raw=raw,
                           values=values, body=payload(ratio(a, b)), now=now)


def test_validation(site):
    s, call = site, site.api
    bad = dict(point=s.a)
    group = num(("+", bad))
    for definition in [
        {}, ratio(-1, s.b), ratio(True, s.b), ratio(s.a, s.flag), ratio(s.a, 2147483648),
        ratio() | dict(other=1), ratio() | dict(foo=1), ratio() | dict(calc=group | dict(abs=1)),
        ratio() | dict(calc=num()), ratio() | dict(calc=num(("-", bad))),
        ratio() | dict(calc=num(("+", bad), ("/", bad), mode="max")),
        ratio() | dict(calc=num(*[("+", bad)] * 13)),
        ratio() | dict(calc=num(("+", bad), ("+", dict(num=True)))),
        ratio() | dict(calc=num(("+", bad), ("+", dict(num=10**350)))),
        ratio() | dict(calc=num(("+", dict(num=42)))),
        ratio() | dict(calc=num(("+", dict(group=num(("+", dict(group=group))))))),
        condition(switch(s.a)), condition(switch(s.flag, 0)), condition(switch(s.a, True)),
        condition(switch(s.a, 32)), condition(switch(s.flag) | dict(extra=True)),
        condition({"not": 1, "group": {"mode": "any", "rows": []}}),
        condition({"op": "=", "not": False, "l": dict(point=s.a, num=1), "r": dict(num=0)}),
        condition({"not": False, "group": condition({"not": False, "group": condition(switch(s.flag))["cond"]})["cond"]}),
    ]:
        assert call("POST", "/calcs/preview", {"def": definition}, 422)["detail"] == "invalid wincc calc"
    many = num(*[("+", dict(group=num(*[("+", dict(point=k)) for k in range(j, j + 9)]))) for j in (1, 10)])
    with pytest.raises(ValueError):
        calc.Program(dict(kind="number", calc=many))
    for change in [dict(name_en=" "), dict(name_zh="a" * 81), dict(unit="1" * 21), dict(decimals=7),
                   dict(decimals=True), dict(bogus=True), {"def": condition(switch(s.flag)), "unit": "m"}]:
        assert call("POST", "/calcs", s.body | change, 422)["detail"] == "invalid wincc calc"
    assert call("POST", "/calcs", payload(ratio(s.a, s.other)), 422)["detail"] == "wincc calc points must share one source"
    assert call("GET", "/calcs") == dict(enabled=True, can_edit=True, items=[])


def test_live_quality_stale_disable_and_preview(site):
    s, call = site, site.api
    row = call("POST", "/calcs", s.body)
    cid = str(row["id"])
    assert re.fullmatch("[a-z0-9]{12}", row["uid"])
    assert row["item_id"] == "calc:" + row["uid"] and row["source"] == "A"
    assert row["points"] == [s.a, s.b] and row["updated_at"] > 0 and row["def"] == s.body["def"]
    assert call("GET", "/calcs")["items"] == [row]
    assert all(p["id"] > 0 for p in call("GET", "/points"))
    preview = lambda: call("POST", "/calcs/preview", {"def": row["def"]})
    current = lambda: call("GET", "/live")["values"][cid]
    assert preview()["steps"]["calc.1"] == dict(v=2, run=4, why=None)
    assert current() == [4, 192, s.now - 5000, 1]
    assert call("GET", "/live")["alarms"] == {str(s.a): "hi"}
    flag = call("POST", "/calcs", payload(condition(switch(s.a, 3), switch(s.flag), mode="any")))
    a = s.values[str(s.a)]
    a[2] -= 1
    assert current()[:2] == [None, 0] and preview()["why"] == "na"
    assert call("GET", "/live")["values"][str(flag["id"])] == [1, 192, s.now, 1]
    s.raw["period_ms"] = 2000
    assert current() == [4, 192, s.now - 5001, 1]
    a[1] = 64
    assert current()[:2] == [None, 0]
    a[1] = 192
    s.raw["last_at"] -= 60000
    assert current()[:2] == [None, 0]
    s.raw["last_at"] = s.now
    with SessionLocal.begin() as db:
        db.get(WinccPoint, s.a).active = False
    assert current()[:2] == [None, 0]
    with SessionLocal.begin() as db:
        db.get(WinccPoint, s.a).active = True
        db.get(WinccSource, "A").enabled = False
    assert current()[:2] == [None, 0]
    with SessionLocal.begin() as db:
        db.get(WinccSource, "A").enabled = True
    assert call("PUT", "/calcs/enabled", dict(enabled=False)) == dict(enabled=False)
    assert current()[:2] == [None, 0] and preview()["why"] == "na"
    assert not call("GET", "/calcs")["enabled"]
    call("PUT", "/calcs/enabled", dict(enabled=True))
    assert current()[0] == 4


def test_condition_and_changed_point_kind(site):
    s, call = site, site.api
    definition = ratio(s.a, s.b) | dict(when=condition(switch(s.flag))["cond"], other=-5)
    n = call("POST", "/calcs", payload(definition))["id"]
    t = NOW - 60
    store.history().merge({t: {s.a: {0: 4, 1: 3, 2: 3}, s.b: {0: 2, 1: 1, 2: 2}, s.flag: {0: 1, 1: 0, 3: 0}}})
    assert trend(s, [n], t, t + 4)["series"][0]["avg"] == [2, -5, None, -5]
    with SessionLocal.begin() as db:
        db.get(WinccPoint, s.a).kind = "bool"
    # 新定义接受新类型。即使两个定义在同一条查询里读同一个点，也不能给旧定义喂错类型。
    f = call("POST", "/calcs", payload(condition(switch(s.a))))["id"]
    first, second = trend(s, [n, f], t, t + 4)["series"]
    assert first["avg"] == [None, -5, None, -5] and second["avg"] == [1, 1, 1, None]
    assert call("GET", "/live")["values"][str(n)][:2] == [None, 0]
    s.values[str(s.flag)][0] = 0
    assert call("GET", "/live")["values"][str(n)][:3] == [-5, 192, s.now]


def trend(site, points, start, end, limit=1500, status=200, **other):
    return site.api("GET", "/trend", points=",".join(map(str, points)), start=start * 1000,
                    end=end * 1000, max=limit, status=status, **other)


def test_history_seconds_periods_missing_and_switch(site):
    s, call = site, site.api
    n = call("POST", "/calcs", s.body)["id"]
    f = call("POST", "/calcs", payload(condition(switch(s.flag))))["id"]
    t = NOW - 180
    h = store.history()
    h.merge({t: {s.a: {0: 8, 1: 6, 2: 12, 3: None}, s.b: {0: 2, 1: 6, 2: 0, 3: 1}, s.flag: {0: 0, 1: 1}},
             t + 60: {s.a: {0: 12, 1: 99, 5: 4}, s.b: {0: 4, 1: 1, 5: 4}},
             t + 120: {s.a: {0: 3}, s.b: {1: 3}}})
    result = trend(s, [n, s.a, f], t, t + 4)
    assert result["step"] == 1
    assert [r["id"] for r in result["series"]] == [n, s.a, f]
    assert [r["avg"] for r in result["series"]] == [[4, 1, None, None], [8, 6, 12, None], [0, 1, None, None]]
    assert result["series"][0]["t"] == result["series"][1]["t"]
    h.save_period("A", t, 1)
    h.save_period("A", t + 95, 5)
    h.save_period("A", t + 120, 1)
    series = trend(s, [n, f], t, t + 180, 3)["series"]
    assert series[0]["avg"] == [2.5, 2, None]  # (8 / 2 + 6 / 6) / 2，而非 (8 + 6) / (2 + 6)
    assert series[0]["max"] == [4, 3, None] and series[0]["min"] == [1, 1, None]
    assert series[1]["avg"] == [0.5, None, None]
    assert trend(s, [n], t + 60, t + 70)["series"][0]["avg"] == [3, 1]
    with calcs.history_slot(), calcs.history_slot():
        assert trend(s, [n], t, t + 60, status=503)["detail"] == "wincc calc is busy"
        assert trend(s, [s.a], t, t + 1)["series"][0]["avg"] == [8]
    call("PUT", "/calcs/enabled", {"enabled": False})
    assert trend(s, [n, s.a], t, t + 2)["series"][0]["avg"] == [None, None]
    call("PUT", "/calcs/enabled", {"enabled": True})
    with SessionLocal.begin() as db:
        db.get(WinccPoint, s.b).active = False
    assert trend(s, [n], t, t + 2)["series"][0]["avg"] == [None, None]


def test_history_cutoff(site):
    s = site
    n = s.api("POST", "/calcs", s.body)["id"]
    cutoff = NOW - WEEK
    h = store.history()
    h.merge({t: {s.a: {0: 12}, s.b: {0: 2}} for t in (cutoff - 60, cutoff, NOW - store.DAY)})
    assert trend(s, [n], cutoff - 60, cutoff + 60)["series"][0]["avg"] == [None, 6]
    with SessionLocal.begin() as db:
        db.merge(AppSetting(key="wincc", value=dict(sec_days=1)))
    assert trend(s, [n], cutoff, cutoff + 60)["series"][0]["avg"] == [None]
    assert trend(s, [n], NOW - store.DAY, NOW - store.DAY + 1)["series"][0]["avg"] == [6]
    # 没有秒数据，即使分钟均值仍在也不近似。
    with h.engine.begin() as conn:
        conn.exec_driver_sql(f"DELETE FROM {h.prefix}sec WHERE t={NOW - store.DAY}")
    assert trend(s, [n], NOW - store.DAY, NOW - store.DAY + 60, 1)["series"][0]["avg"] == [None]


def test_seven_day_timing(site):
    """只输出实测耗时。使用两点每秒都有值的真实秒表，计时含 HTTP、读库、计算、序列化。"""
    s = site
    ident = s.api("POST", "/calcs", s.body)["id"]
    h = store.history()
    start = NOW - WEEK
    with h.engine.begin() as conn:
        for t in range(start, NOW, 3600):
            h._partition(conn, t)
            rows = []
            for point, value in [(s.a, 15.0), (s.b, 3.0)]:
                vals = [value] * 60
                rows.extend(dict(t=m, pid=point, mask=(1 << 60) - 1, got=60, bad=0,
                                 vals=vals if h.pg else store.DOUBLE.pack(*vals)) for m in range(t, t + 3600, 60))
            h._upsert(conn, "sec", "vals,mask,got,bad", rows)
    before = perf_counter()
    result = trend(s, [ident], start, NOW)
    elapsed = perf_counter() - before
    print(f"{h.engine.dialect.name} 7 days x 2 points @ 1s /trend: {elapsed:.3f}s")
    series = result["series"][0]
    assert len(series["t"]) == 1440
    assert series["avg"] == pytest.approx([5] * 1440)
    assert series["min"] == series["max"] == [5] * 1440


def test_permissions_and_plants(site, leader_h):
    s, call = site, site.api
    call("GET", "/calcs", headers=leader_h, status=403)
    with SessionLocal.begin() as db:
        role = db.scalar(select(Role).filter_by(code="leader"))
        role.permissions = role.permissions | {"wincc.view": "plant"}
    row = call("POST", "/calcs", s.body)
    ident = row["id"]
    assert call("GET", "/calcs", headers=leader_h) == dict(items=[row], enabled=True, can_edit=False)
    for method, path, body in [("POST", "/calcs", s.body), ("POST", "/calcs/preview", {"def": row["def"]}),
                               ("PUT", "/calcs/enabled", dict(enabled=False)),
                               ("PUT", f"/calcs/{ident}", s.body | dict(rev=1))]:
        call(method, path, body, 403, headers=leader_h)
    call("DELETE", f"/calcs/{ident}", rev=1, status=403, headers=leader_h)
    with SessionLocal.begin() as db:
        role = db.scalar(select(Role).filter_by(code="leader"))
        role.permissions = role.permissions | {"wincc.edit": "plant"}
        other = Plant(code="calc_demo", name_zh="示例", name_sr="Demo", name_en="Demo", enabled=True)
        db.add(other)
        db.flush()
        db.get(WinccSource, "B").plant_id = other.id
    local, abroad = dict(plant_id=s.pid), dict(plant_id=other.id)
    call("GET", "/calcs", status=403, headers=leader_h, **abroad)
    call("POST", "/calcs", s.body, 409)
    call("POST", "/calcs", s.body | abroad, 409, **local)
    call("POST", "/calcs", s.body, 422, **abroad)
    call("POST", "/calcs/preview", {"def": ratio(s.a, s.other)}, 422, **local)
    assert call("GET", "/calcs", **abroad)["items"] == []
    assert call("GET", "/calcs", **local, headers=leader_h)["can_edit"]
    assert str(ident) not in call("GET", "/live", **abroad)["values"]
    assert call("GET", "/live", **local)["values"][str(ident)][0] == 4
    call("PUT", f"/calcs/{ident}", s.body | dict(rev=1), 404, **abroad)
    call("DELETE", f"/calcs/{ident}", rev=1, status=404, **abroad)
    trend(s, [ident], NOW - 1, NOW, status=404, **abroad)
    group = dict(span=3600, point_ids=[s.a, ident])
    for method, path, body in [("POST", "/trend-groups", group | dict(name="Mixed")),
                               ("PUT", "/trend-groups/last", group),
                               ("POST", "/screens", dict(data=dict(pipes=[dict(bind=dict(value=ident))])))]:
        call(method, path, body, 404, **abroad)
        call(method, path, body, **local)
    assert call("GET", "/trend-groups", **local)["last"] == group
    call("PUT", "/calcs/enabled", dict(enabled=False), **abroad)
    assert call("GET", "/calcs", **local)["enabled"]


def test_rev_groups_audit_and_ids(site, client, admin_h):
    s, call = site, site.api
    ident = call("POST", "/calcs", s.body)["id"]
    path = f"/calcs/{ident}"
    assert ident < 0
    call("PUT", path, payload(condition(switch(s.flag)), rev=1), 422)
    call("DELETE", f"/calcs/{-ident}", status=404, rev=1)
    gate = Barrier(2)

    def edit(n):
        gate.wait(timeout=10)
        return client.put(API + path, headers=admin_h, json=s.body | dict(name_en=f"Demo {n}", rev=1))

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = sorted(pool.map(edit, [1, 2]), key=lambda r: r.status_code)
    assert [r.status_code for r in result] == [200, 409]
    assert result[0].json()["rev"] == 2 and result[0].json()["content_rev"] == 1
    assert result[1].json()["detail"] == "wincc calc was changed by someone else"
    call("DELETE", path, status=409, rev=1)
    call("POST", "/trend-groups", dict(name="Demo", point_ids=[ident, s.a], span=3600))
    call("PUT", "/trend-groups/last", dict(point_ids=[ident], span=3600))
    call("DELETE", path, status=204, rev=2)
    groups = call("GET", "/trend-groups")
    assert groups["groups"][0]["point_ids"] == [s.a] and groups["last"]["point_ids"] == []
    call("POST", "/screens", dict(data=dict(items=[dict(bind=dict(run=ident))])), 404)
    assert call("POST", "/calcs", s.body)["id"] < ident
    call("PUT", "/calcs/enabled", dict(enabled=False))
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).filter_by(entity="wincc_calc").order_by(AuditLog.id)).all()
        assert [r.action for r in logs] == ["create", "update", "delete", "create", "update"]
        assert all(r.extra["plant_id"] == s.pid and r.user_id for r in logs)
        assert logs[-1].field == "enabled"


def test_concurrent_limit(site, client, admin_h):
    with SessionLocal.begin() as db:
        uid = db.scalar(select(User.id).filter_by(username="admin"))
        db.add_all(WinccCalc(plant_id=site.pid, uid=f"demo{i:08}", source="A", name_en="Demo", kind="number",
                             definition=site.body["def"], updated_by=uid) for i in range(99))
    gate = Barrier(2)

    def create(i):
        gate.wait(timeout=10)
        return client.post(API + "/calcs", headers=admin_h, json=site.body | dict(name_en=f"Last {i}"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(create, (1, 2)), key=lambda r: r.status_code)
    assert results[0].status_code == 200 and results[1].status_code == 409
    assert results[1].json()["detail"] == "too many wincc calcs"
    assert len(site.api("GET", "/calcs")["items"]) == 100


def test_screen_import_wait_signature_and_in_use(site):
    s, call = site, site.api
    row = call("POST", "/calcs", s.body)
    ident = row["id"]
    path = f"/calcs/{ident}"
    tag = ["A", row["item_id"]]
    layout = dict(items=[dict(id="v", type="value", bind=dict(value=1)),
                         dict(id="e", type="pump", vars=[dict(id="var", point=1)])],
                  pipes=[dict(id="p", bind=dict(back=1))])
    with SessionLocal() as db:
        assert list(screens.point_tags(db, s.pid, [ident])[ident]) == tag
    item = dict(name_zh="示例", data=layout, tags={"1": tag})
    preview = call("POST", "/screens/import", dict(dry_run=True, items=[item]))
    assert preview["results"][0]["bound"] == 3 and call("GET", "/screens") == []
    saved = call("POST", "/screens/import", dict(dry_run=False, items=[item]))["results"][0]
    sid = saved["id"]
    check = f"/screens/{sid}/checks"
    got = call("GET", "/screens")[0]["data"]
    assert got["items"][1]["vars"][0]["point"] == got["items"][0]["bind"]["value"] == ident
    assert got["pipes"][0]["bind"]["back"] == ident
    for key in ("v", "e", "p"):
        call("PUT", check, dict(item_id=key, version=1, result="ok"))
    assert call("DELETE", path, rev=1, status=409)["detail"] == "wincc calc is in use"
    changed = call("PUT", path, s.body | dict(name_en="New", unit="m", decimals=1, rev=1))
    assert changed["content_rev"] == 1 and changed["uid"] == row["uid"]
    assert not any(x["stale"] for x in call("GET", "/screens/checks"))
    changed = call("PUT", path, payload(ratio(s.b, s.a), rev=2))
    assert changed["content_rev"] == 2 and all(x["stale"] for x in call("GET", "/screens/checks"))
    # 页面还在显示旧算法的数值时，不能把核对记到新算法上；不带版本的旧网页照常。
    seen = dict(item_id="v", version=1, result="ok")
    assert call("PUT", check, seen | dict(calcs={str(ident): 1}), status=409)["detail"] == "wincc calc was changed by someone else"
    call("PUT", check, seen | dict(calcs={str(ident): 2}))
    call("PUT", check, seen)
    call("DELETE", f"/screens/{sid}")
    # 已接回但没有重存的 wait、变量中的 wait 都属于在用。
    wait = dict(items=[dict(id="w", wait=dict(run=tag), vars=[dict(id="var", wait=tag)])])
    sid = call("POST", "/screens", dict(data=wait))["id"]
    shape = call("GET", "/screens")[0]["data"]["items"][0]
    assert shape["bind"]["run"] == shape["vars"][0]["point"] == ident
    call("PUT", f"/screens/{sid}/checks", dict(item_id="w", version=1, result="ok"))
    call("DELETE", path, rev=3, status=409)
    call("PUT", f"/screens/{sid}", dict(base_version=1, data=dict(items=[shape])))
    assert not call("GET", "/screens/checks")[0]["stale"]
    call("DELETE", f"/screens/{sid}")
    call("DELETE", path, rev=3, status=204)
    # 另一个库没有这个 uid。编号一样也不能错接，保留 wait。
    saved = call("POST", "/screens/import", dict(dry_run=False, items=[item]))["results"][0]
    assert saved["bound"] == 0 and saved["waiting"] == [tag]
    assert call("GET", "/screens")[0]["data"]["items"][1]["vars"][0]["wait"] == tag


def test_racing_screen_save_and_delete(site, client, admin_h):
    s, call = site, site.api
    for mode in ("create", "update", "import"):
        row = call("POST", "/calcs", s.body)
        ident = row["id"]
        url = API + f"/calcs/{ident}"
        target = API + "/screens"
        body = dict(data=dict(items=[dict(id="d", vars=[dict(id="var", point=ident)])]))
        method = "POST"
        if mode == "update":
            blank = call("POST", "/screens", dict(data={}))
            target += f"/{blank['id']}"
            method, body["base_version"] = "PUT", 1
        if mode == "import":
            target += "/import"
            body = dict(dry_run=False, items=[dict(name_en="Demo", data=dict(items=[dict(bind=dict(run=1))]),
                                                    tags={"1": ["A", row["item_id"]]})])
        gate = Barrier(2)

        def race(delete):
            gate.wait(timeout=10)
            if delete:
                return client.delete(url, headers=admin_h, params=dict(rev=1))
            return client.request(method, target, headers=admin_h, json=body)

        with ThreadPoolExecutor(max_workers=2) as pool:
            saved, removed = pool.map(race, [False, True])
        if removed.status_code == 204:
            assert saved.status_code == 404 or (mode == "import" and saved.json()["results"][0]["bound"] == 0)
        else:
            assert removed.status_code == 409 and saved.status_code == 200
            assert removed.json()["detail"] == "wincc calc is in use"


def test_real_only_consumers_and_no_export(site, client, admin_h):
    s, call = site, site.api
    n = call("POST", "/calcs", s.body)["id"]
    panel = dict(panel="demo", items=[
        dict(type="text", label_zh="7-8时", g=1, row=1, col=0),
        dict(type="value", label_zh="示例", g=1, row=1, col=1, bind=dict(value=n)),
        dict(type="value", g=1, row=1, col=2, bind=dict(value=s.a)),
        dict(type="pump", label_zh="示例", bind=dict(run=n, back=n, fault=n, runBit=1, faultBit=2),
             vars=[dict(id="v", label_zh="示例", point=n, bit=3)])])
    call("POST", "/screens", dict(data=panel))
    with SessionLocal() as db:
        who = permissions.who(db, db.scalar(select(User).filter_by(username="admin")))
        assert all(n not in group for group in reports.screen_names(db, s.pid, "zh"))
        assert not reports.plant_belts(db, s.pid)
        assert all(n not in group for group in equipment_point_hints.screen_hints(db, who, s.pid))
        assert n not in screen_scale.shown(db, s.pid)
        assert n not in ai._shapes(db, s.pid)
    call("GET", "/export.csv", status=422, points=f"{s.a},{n}", start=s.now - 1000, end=s.now, step=1)
    call("PUT", "/reports", dict(rev=0, items=[dict(name="Demo", kind="daily", point_ids=[n])]), 422)
    call("POST", "/out/clients", dict(name="Demo", scopes=["history"], point_ids=[n]), 422)
    call("POST", "/library", dict(kind="trend", names=dict(en="Demo"), data=dict(point_ids=[n], span=3600)), 422)
    call("PUT", "/process", dict(name="Demo", vars=dict(power=dict(points=[n]))), 422)
    call("POST", "/screens/import", dict(dry_run=False, items=[dict(name_en="Demo", data=panel, tags={})]), 422)
    call("PUT", "/points", [dict(id=n, alarm=True, hi=99)], 404)
    eid = eq(client, admin_h, "DEMO-7", "示例")
    url = f"/api/equipment/{eid}/wincc-points"
    rev = client.get(url, headers=admin_h).json()["rev"]
    assert client.put(url, headers=admin_h, json=dict(rev=rev, items=[dict(point_id=n)])).status_code == 400
    bulk = dict(items=[dict(equipment_id=eid, points=[dict(point_id=n)])])
    assert client.post("/api/equipment-points/bulk", headers=admin_h, json=bulk).status_code == 400


def test_no_calc_preserves_output_and_queries(site):
    s = site
    statements = []

    def capture(conn, cursor, stmt, *args):
        statements.append(stmt)

    def snapshot():
        statements.clear()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            live = s.api("GET", "/live")
            result = trend(s, [s.a], NOW - 2, NOW)
            assert live["values"] == s.values
            assert set(live) == {"sources", "values", "faults", "now", "alarms"}
            assert result == dict(step=1, series=[dict(id=s.a, avg=[None, None], min=[None, None],
                                                       max=[None, None], t=[s.now - 2000, s.now - 1000])])
            assert not any("wincc_calcs" in stmt for stmt in statements)
            return live, result, list(statements)
        finally:
            event.remove(engine, "before_cursor_execute", capture)

    before = snapshot()
    row = s.api("POST", "/calcs", s.body)
    with SessionLocal() as db:
        calcs.prime(db)
    assert str(row["id"]) in s.api("GET", "/live")["values"]
    s.api("DELETE", f"/calcs/{row['id']}", rev=1, status=204)
    assert snapshot() == before
