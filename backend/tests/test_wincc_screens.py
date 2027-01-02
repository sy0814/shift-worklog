import json

import pytest
from sqlalchemy import event, select

from app import usage
from app.db import SessionLocal, engine
from app.models import AuditLog, Plant, Role, WinccPoint, WinccScreen, WinccScreenCheck, WinccSource
from app.wincc.receiver import millis
from app.wincc.screens import signature

URL = "/api/wincc/screens"
PAIR = ["Z", "DEMO_SCREEN"]
EMPTY = dict(name_en="DEMO", data={}, tags={})


@pytest.fixture
def api(client, admin_h):
    created = set()

    def request(method="GET", path="", body=None, status=200):
        r = client.request(method, URL + path, json=body, headers=admin_h)
        assert r.status_code == status, r.text[:500]
        if status == 200 and method == "POST":
            if path == "":
                created.add(r.json()["id"])
            elif not body["dry_run"]:
                created.update(row["id"] for row, src in zip(r.json()["results"], body["items"])
                               if src.get("target_id") is None)
        if method == "DELETE":
            created.discard(int(path[1:]))
        return r.json()

    yield request
    for sid in created:
        client.delete(f"{URL}/{sid}", headers=admin_h)


def test_permissions(client, leader_h):
    assert client.get(URL + "/checks", headers=leader_h).status_code == 403
    with SessionLocal() as db:
        role = db.scalar(select(Role).filter_by(code="leader"))
        old = role.permissions
        try:
            role.permissions = old | {"wincc.view": "all"}
            db.commit()
            assert client.get(URL + "/checks", headers=leader_h).status_code == 200
            assert client.put(URL + "/order", json={"ids": []}, headers=leader_h).status_code == 403
            body = dict(item_id="x", version=1, result="ok")
            assert client.put(URL + "/1/checks", json=body, headers=leader_h).status_code == 403
            body = dict(dry_run=True, items=[EMPTY])
            assert client.post(URL + "/import", json=body, headers=leader_h).status_code == 403
            role.permissions = old | {"wincc.edit": "all"}
            db.commit()
            assert client.get(URL + "/checks", headers=leader_h).status_code == 200  # 能改就能看，和整页一致
            assert client.post(URL + "/import", json=body, headers=leader_h).status_code == 403
            role.permissions = old | {"wincc.edit": "all", "wincc.import": "all"}
            db.commit()
            assert client.post(URL + "/import", json=body, headers=leader_h).status_code == 200
        finally:
            role.permissions = old
            db.commit()


def test_validation(api, client, admin_h):
    for key, value in [("runBit", True), ("faultBit", 1.0), ("runBit", 32), ("faultBit", -1),
                       ("back", True), ("back", 1.0), ("back", "1"), ("backBit", False), ("backBit", 0.0),
                       ("backBit", -1), ("backBit", 32), ("backOn", True), ("backOn", "1"), ("backOn", None),
                       ("invB", 1), ("invB", "false"), ("backRun", 0), ("backRun", "true"),
                       ("inv", 1), ("invF", "true"), ("on", True), ("min", "1"), ("max", False), ("mul", None)]:
        api("POST", body=dict(data={"pipes": [{"bind": {key: value}}]}), status=422)
    for wait in [{"bad": PAIR}, {"run": ["a", "X"]}, {"level": ["Z", ""]}, {"fault": ["Z", "x" * 1025]},
                 {"value": ["ZZ", "Y"]}, {"value": ["Z"]}, {"back": ["z", "X"]}, {"back": ["Z", ""]}]:
        api("POST", body=dict(data={"items": [{"wait": wait}]}), status=422)
    headers = admin_h | {"Content-Type": "application/json"}
    for shape in ['{"bind":{"mul":1e999}}', '{"bind":{"backOn":-1e999}}',
                  '{"high":1e999}', '{"vars":[{"id":"m","pos":1e999}]}']:
        invalid = '{"data":{"items":[' + shape + ']}}'
        assert client.post(URL, headers=headers, content=invalid).status_code == 422
    for items in [[], [EMPTY] * 31, [EMPTY | dict(name_en=" ")], [EMPTY | dict(html="a\0")],
                  [EMPTY | dict(target_id=1)] * 2, [EMPTY | dict(tags={"1": ["z", "X"]})]]:
        api("POST", "/import", dict(items=items, dry_run=True), 422)
    api("POST", "/import", dict(items=[EMPTY | dict(html="x" * (3 * 1024**2 + 1))], dry_run=True), 413)
    expanded = EMPTY | dict(data={"items": [{"bind": {"run": 1}}] * 1024}, tags={"1": ["Z", "x" * 1024]})
    api("POST", "/import", dict(items=[expanded], dry_run=True), 422)


def test_import_order_rollback(api):
    imports = select(AuditLog).filter_by(entity="wincc_screen", action="import")
    with SessionLocal() as db:
        previous = {r.id for r in db.scalars(imports)}
    a = api("POST", body=dict(sort=77, data={}))
    sid = a["id"]
    over = EMPTY | dict(target_id=sid, base_version=1, html=None)
    bind = dict(run=9, runBit=0, on=0, inv=True, fault=2, faultBit=31, invF=True,
                value=3, mul=2, level=4, min=0, max=2)
    layout = dict(items=[dict(bind=bind)], pipes=[dict(bind=dict(run=2))])
    new = EMPTY | dict(html="<p>DEMO_HTML</p>", data=layout, tags={"2": PAIR, "4": ["A", "DEMO_L"]})
    items = [new, over, EMPTY]
    before = api()
    preview = api("POST", "/import", dict(items=items, dry_run=True))["results"]
    assert preview[0] == dict(id=None, version=None, items=1, pipes=1, bound=0, lost=2,
                              waiting=[["A", "DEMO_L"], PAIR])
    assert preview[1]["id"] == sid and preview[1]["version"] == 1
    assert api() == before
    for dry in (True, False):
        api("POST", "/import", dict(items=[new, over | dict(base_version=0)], dry_run=dry), 409)
        api("POST", "/import", dict(items=[over | dict(target_id=999999)], dry_run=dry), 404)
        assert api() == before
    res = api("POST", "/import", dict(items=items, dry_run=False))["results"]
    x, y, z = (r["id"] for r in res)
    rows = {r["id"]: r for r in api()}
    assert y == sid and rows[y]["sort"] == 77 and rows[y]["version"] == 2
    assert rows[z]["sort"] == rows[x]["sort"] + 1 and rows[x]["sort"] > 77
    assert rows[x]["data"]["items"][0] == dict(bind=dict(faultBit=31, invF=True, min=0, max=2),
                                              wait=dict(fault=PAIR, level=["A", "DEMO_L"]))
    assert api(path=f"/{x}/html")["html"] == new["html"]
    order = list(reversed(rows))
    for ids in (order[:-1], order + [1234567], order[:-1] + [order[0]]):
        api("PUT", "/order", dict(ids=ids), 409)
    api("PUT", "/order", dict(ids=order))
    assert [(r["id"], r["sort"], r["version"]) for r in api()] == [
        (i, n, rows[i]["version"]) for n, i in enumerate(order, 1)]
    with SessionLocal() as db:
        logs = [r for r in db.scalars(imports) if r.id not in previous]
        assert len(logs) == 3 and all("DEMO_" not in str(vars(r)) for r in logs)


@pytest.fixture
def hidden_points():
    with SessionLocal() as db:
        src = WinccSource(code="Z", deleted=True, name="DEMO", allowed_ip="192.0.2.77")
        retired = WinccPoint(source="Z", item_id=PAIR[1], kind="bool")
        inactive = WinccPoint(source="Y", item_id=PAIR[1], active=False, kind="bool")
        db.add_all([src, retired, inactive])
        db.commit()
        try:
            yield retired.id, inactive.id
        finally:
            for obj in (src, retired, inactive):
                db.delete(obj)
            db.commit()


def test_hidden_points(api, hidden_points):
    pid, inactive = hidden_points
    data = dict(items=[dict(bind=dict(run=1, fault=2, value=1, level=3))])
    item = EMPTY | dict(data=data, tags={"1": PAIR, "2": ["Y", PAIR[1]], "3": ["Z", PAIR[1].lower()]})
    res = api("POST", "/import", dict(items=[item], dry_run=False))["results"][0]
    assert res["bound"] == 3 and res["waiting"] == [item["tags"]["3"]]
    row = next(r for r in api() if r["id"] == res["id"])
    assert row["data"]["items"][0]["bind"] == dict(run=pid, value=pid, fault=inactive)


def test_back_round_trip(api, hidden_points):
    pid, other = hidden_points
    params = dict(backBit=31, backOn=-0.5, invB=True, backRun=False)
    data = dict(items=[dict(id="motor", bind=dict(back=pid, **params), wait=dict(back=["Y", PAIR[1]]))],
                pipes=[dict(bind=dict(back=other, backBit=0, backOn=0, invB=False, backRun=True))])
    sid = api("POST", body=dict(data=data))["id"]
    exported = next(r["data"] for r in api() if r["id"] == sid)
    del data["items"][0]["wait"]  # 同一键优先用 bind
    assert exported == data
    # 文件编号恰好和本库相反，同名位号也要按来源区分。缺少映射只清掉反转参数。
    exported["items"].append(dict(bind=dict(back=990008, **params, run=pid, inv=True)))
    item = EMPTY | dict(data=exported, tags={str(pid): ["Y", PAIR[1]], str(other): PAIR})
    res = api("POST", "/import", dict(items=[item], dry_run=False))["results"][0]
    assert (res["bound"], res["lost"], res["waiting"]) == (3, 1, [])
    saved = next(r["data"] for r in api() if r["id"] == res["id"])
    assert saved["items"][0]["bind"] == dict(back=other, **params)
    assert saved["items"][1]["bind"] == dict(run=other, inv=True)
    assert saved["pipes"][0]["bind"] == dict(back=pid, backBit=0, backOn=0, invB=False, backRun=True)


def test_back_wait_and_check(api, request):
    params = dict(backBit=0, invB=False, backRun=True, backOn=2)
    data = dict(items=[dict(id="motor", bind=dict(back=7, **params))])
    item = EMPTY | dict(data=data, tags={"7": PAIR})
    res = api("POST", "/import", dict(items=[item], dry_run=False))["results"][0]
    assert res["waiting"] == [PAIR] and res["bound"] == res["lost"] == 0
    sid = res["id"]

    def read():
        return next(r["data"] for r in api() if r["id"] == sid)

    def stale():
        return next(c["stale"] for c in api(path="/checks") if c["screen_id"] == sid)

    waiting = read()
    assert waiting["items"] == [dict(id="motor", bind=params, wait=dict(back=PAIR))]
    api("PUT", f"/{sid}/checks", dict(item_id="motor", version=1, result="ok"))
    pid, _ = request.getfixturevalue("hidden_points")
    resolved = read()
    assert resolved["items"] == [dict(id="motor", bind=dict(back=pid, **params))]
    with SessionLocal() as db:
        assert db.get(WinccScreen, sid).data == waiting
    api("PUT", f"/{sid}", dict(data=resolved, base_version=1))
    assert not stale()
    api("PUT", f"/{sid}/checks", dict(item_id="motor", version=2, result="ok"))
    assert not stale()
    resolved["items"][0]["bind"]["backRun"] = False
    api("PUT", f"/{sid}", dict(data=resolved, base_version=2))
    assert stale()


def test_back_plant_scope(client, admin_h, leader_h, rollback_case):
    def save(shape, status=200, **params):
        response = client.post(URL, headers=admin_h, params=params, json=dict(data=dict(items=[shape])))
        assert response.status_code == status, response.text

    # 单厂兼容旧图中尚未登记的点和来源，仍要求编辑权限。
    unknown = dict(bind=dict(back=990007))
    pending = dict(wait=dict(back=["X", "DEMO_PENDING"]))
    save(unknown)
    save(pending)
    assert client.post(URL, headers=leader_h, json=dict(data=dict(items=[unknown]))).status_code == 403
    with SessionLocal.begin() as db:
        home = db.scalar(select(Plant.id).filter_by(code="concentrator"))
        other = Plant(code="DEMO_PLANT", name_zh="示范厂", name_sr="Demo", name_en="Demo", enabled=True)
        db.add(other)
        db.flush()
        local = WinccPoint(source="Z", item_id=PAIR[1], kind="bool")
        foreign = WinccPoint(source="Y", item_id=PAIR[1], kind="bool")
        db.add_all([WinccSource(code="Z", name="DEMO_Z", allowed_ip="", plant_id=home),
                    WinccSource(code="Y", name="DEMO_Y", allowed_ip="", plant_id=other.id), local, foreign])
    save(dict(bind=dict(back=local.id, backBit=31, backOn=990007)), plant_id=home)
    save(dict(wait=dict(back=PAIR)), plant_id=home)
    for shape in (unknown, pending, dict(bind=dict(back=foreign.id)), dict(wait=dict(back=["Y", PAIR[1]]))):
        save(shape, 404, plant_id=home)
    # 文件编号即使是别厂的本库编号，也只按 tags 对点。
    for source, status in [("Z", 200), ("Y", 404)]:
        item = EMPTY | dict(data=dict(pipes=[dict(bind=dict(back=foreign.id))]),
                            tags={str(foreign.id): [source, PAIR[1]]})
        response = client.post(URL + "/import", params=dict(plant_id=home), headers=admin_h,
                               json=dict(items=[item], dry_run=True))
        assert response.status_code == status, response.text
        if status == 200:
            assert response.json()["results"][0]["bound"] == 1


def test_back_signature():
    # 加入 back 之前的固定摘要，含四路信号、待接位号、未知点编号和整数值浮点参数。
    bind = dict(run=1, runBit=0, inv=False, on=1.5, fault=2, faultBit=31, invF=True, mul=2.0, level=3, min=0, max=7)
    shape = dict(bind=bind, wait=dict(value=["Z", "DEMO_VALUE"]))
    points = {1: PAIR, 2: ["Y", "DEMO_FAULT"]}
    old = "a3064d833142a43a95b6f335261866529a751c7c0e780674fc7d9dd5e242baf5"
    assert signature(shape, points) == old
    assert signature(shape | dict(bind=bind | dict(backBit=0, invB=False, backRun=False, backOn=0)), points) == old
    bind["back"] = 1
    assert signature(shape, points) != old
    bind.update(backBit=0, invB=False, backOn=2, backRun=True)
    sig = signature(shape, points)
    for key, value in dict(back=2, backBit=31, invB=True, backOn=2.1, backRun=False).items():
        assert signature(shape | dict(bind=bind | {key: value}), points) != sig
    del bind["back"]
    shape["wait"]["back"] = PAIR
    assert signature(shape, points) == sig
    shape["wait"]["back"] = ["Y", PAIR[1]]
    assert signature(shape, points) != sig


def test_orebin_validation(api):
    meter = dict(id="m", show=True)
    shape = dict(type="orebin", vars=[meter])
    body = dict(data=dict(items=[shape]))
    for key, low, high in [("pos", 0, 100), ("high", 0.1, 10000), ("drop", 5, 95),
                           ("span", 0.5, 1000), ("angle", 10, 60)]:
        target = meter if key == "pos" else shape
        for value in (low - 0.01, high + 0.01, str(low), True):
            target[key] = value
            api("POST", body=body, status=422)
        target[key] = None
    api("POST", body=body)


def test_orebin_round_trip(api, hidden_points):
    pid, _ = hidden_points
    data = dict(items=[
        dict(type="orebin", high=h, drop=d, span=s, angle=a,
             vars=[dict(id="m", show=True, point=pid, pos=p)])
        for h, d, s, a, p in [(0.1, 5, 0.5, 10, 0), (10000, 95, 1000, 60, 100), (9, 25, 12, 35, 42.5)]
    ])
    sid = api("POST", body=dict(data=data))["id"]
    exported = next(r["data"] for r in api() if r["id"] == sid)
    assert exported == data
    item = EMPTY | dict(data=exported, tags={str(pid): PAIR})
    res = api("POST", "/import", dict(items=[item], dry_run=False))["results"][0]
    assert res["bound"] == 3
    assert next(r["data"] for r in api() if r["id"] == res["id"]) == data


def test_orebin_legacy_signature():
    meter = dict(show=True, point=1)
    shape = dict(type="orebin", vars=[meter])
    old = "56707afdabf36d1ffb16d6b29992e901b4bb2cb54095d033a9c7cd2b2862dd45"
    assert signature(shape, {1: PAIR}) == old
    meter["pos"] = None
    assert signature(shape, {1: PAIR}) == old
    meter["pos"] = 0
    left = signature(shape, {1: PAIR})
    assert left != old
    meter["pos"] = 0.0
    assert signature(shape, {1: PAIR}) == left
    meter["pos"] = 50
    assert signature(shape, {1: PAIR}) != left


def test_orebin_signature():
    points = {1: PAIR, 2: ["Y", PAIR[1]]}
    meters = [dict(show=True, point=i) for i in range(1, 14)]
    hidden = dict(show=False, point=14, pos=20)
    shape = dict(type="orebin", vars=meters)
    sig = signature(shape, points)
    assert signature(dict(type="orebin", vars=[hidden, *meters[:12]]), points) == sig
    assert signature(dict(type="orebin", vars=meters[:11]), points) != sig
    assert signature(shape | dict(high=10), points) != sig
    assert signature(shape | dict(vars=[meters[1], meters[0], *meters[2:]]), points) != sig
    for change in (dict(point=2), dict(show=False), dict(mul=0), dict(mul=1.5)):
        assert signature(shape | dict(vars=[meters[0] | change, *meters[1:]]), points) != sig
    meters[0] = dict(show=True, wait=PAIR, mul=1.0, label_zh="DEMO", unit="m", dec=2)
    assert signature(shape | dict(high=9.0, drop=50, span=12, angle=35, x=1, label_zh="DEMO"), points) == sig


def test_other_shape_keeps_original_signature():
    shape = dict(type="pump", bind=dict(run=1, runBit=0.0), high=10, vars=[dict(show=True, point=2)])
    assert signature(shape, {1: PAIR}) == "71d617dbf14ca9e0693926e2fe392896d29b1a3ba1138f449a0f31442a6e0e91"


def test_cyclonering_signature():
    signals = [dict(id=f"v{i}", point=i, show=True) for i in range(1, 14)]
    points = {i: ["Z", f"demo{i}"] for i in range(1, 14)}
    sig = signature(dict(type="cyclonering", vars=signals), points)
    hidden = dict(id="x", point=99)
    assert signature(dict(type="cyclonering", vars=[hidden, *signals[:12]]), points) == sig
    assert signature(dict(type="cyclonering", vars=[dict(signals[0], label_zh="改名"), *signals[1:]]), points) == sig
    assert signature(dict(type="cyclonering", vars=signals[:11]), points) != sig
    assert signature(dict(type="cyclonering", vars=[signals[1], signals[0], *signals[2:]]), points) != sig
    assert signature(dict(type="cyclonering", vars=[dict(signals[0], mul=-1), *signals[1:]]), points) != sig
    bits = [signature(dict(type="cyclonering", vars=[dict(signals[0], bit=b), *signals[1:]]), points) for b in (None, 0, 1)]
    assert bits[0] == sig and len(set(bits)) == 3
    limits = [signature(dict(type="cyclonering", vars=[dict(signals[0], bit=1, **x), *signals[1:]]), points)
              for x in ({}, dict(inv=False), dict(inv=True), dict(shut=2), dict(shut=2, shutInv=True))]
    assert limits[0] == limits[1] == bits[2] and len(set(limits)) == 4


def test_orebin_check(api, hidden_points):
    pid, other = hidden_points
    var = dict(id="meter", show=True, point=pid)
    data = dict(items=[dict(id="bin", type="orebin", vars=[var])])
    sid = api("POST", body=dict(data=data))["id"]
    api("PUT", f"/{sid}/checks", dict(item_id="bin", version=1, result="ok"))

    def stale():
        return next(c["stale"] for c in api(path="/checks") if c["screen_id"] == sid)

    assert not stale()
    var["point"] = other
    api("PUT", f"/{sid}", dict(data=data, base_version=1))
    assert stale()


def test_wait_checks(api, request):
    def reads():
        queries = []

        def listen(conn, cursor, stmt, params, context, many):
            if "FROM wincc_points" in stmt:
                queries.append(stmt)

        event.listen(engine, "before_cursor_execute", listen)
        try:
            rows = api()
        finally:
            event.remove(engine, "before_cursor_execute", listen)
        return len(queries), {r["id"]: r["data"] for r in rows}

    assert reads()[0] == 0
    data = dict(items=[dict(id="one", bind=dict(runBit=0, fault=990007), wait=dict(run=PAIR, fault=PAIR))],
                pipes=[dict(id="pipe", wait=dict(run=PAIR))])
    row = api("POST", body=dict(data=data))
    sid = row["id"]
    path = f"/{sid}"
    assert row["data"]["items"][0]["wait"] == dict(run=PAIR)
    api("POST", body=dict(data=data))
    check = dict(item_id="one", version=1, result="ok", note="DEMO_NOTE")
    api("PUT", path + "/checks", check | dict(version=0), 409)
    api("PUT", path + "/checks", check | dict(item_id="missing"), 404)
    for bad in [dict(result="no"), dict(note="a" * 301), dict(item_id="a" * 81)]:
        api("PUT", path + "/checks", check | bad, 422)
    start = millis()
    api("PUT", path + "/checks", check)

    def current():
        return [c for c in api(path="/checks") if c["screen_id"] == sid]

    c, = current()
    assert c["by"] and start <= c["at"] <= millis() and not c["stale"] and c["note"] == "DEMO_NOTE"
    pid, _ = request.getfixturevalue("hidden_points")
    n, rows = reads()
    assert n == 1
    layout = rows[sid]
    shape = layout["items"][0]
    assert "wait" not in shape and shape["bind"] == dict(run=pid, runBit=0, fault=990007)
    assert layout["pipes"][0] == dict(id="pipe", bind=dict(run=pid))
    assert not current()[0]["stale"]
    api("PUT", path + "/checks", check)
    assert not current()[0]["stale"]
    with SessionLocal() as db:
        assert db.get(WinccScreen, sid).data == row["data"]
        uid = db.get(WinccScreenCheck, (sid, "one")).user_id
        assert usage.user_refs(db, uid)["wincc_screen_checks"] == 1
    shape.update(x=3, label_zh="DEMO_LABEL")
    api("PUT", path, dict(data=layout, base_version=1))
    assert not current()[0]["stale"]
    shape["bind"]["runBit"] = 1
    api("PUT", path, dict(data=layout, base_version=2))
    assert current()[0]["stale"]
    check.update(version=3, result="bad")
    api("PUT", path + "/checks", check)
    assert not current()[0]["stale"] and current()[0]["result"] == "bad"
    api("PUT", path + "/checks", check | dict(result=None))
    assert not current()
    api("PUT", path + "/checks", check)
    api("PUT", path, dict(data={}, base_version=3))
    with SessionLocal() as db:
        assert db.get(WinccScreenCheck, (sid, "one")) is None
    api("PUT", path, dict(data=data, base_version=4))
    api("PUT", path + "/checks", check | dict(version=5))
    api("POST", "/import", dict(items=[EMPTY | dict(target_id=sid, base_version=5)], dry_run=False))
    with SessionLocal() as db:
        assert db.get(WinccScreenCheck, (sid, "one")) is None
    api("PUT", path, dict(data=data, base_version=6))
    api("PUT", path + "/checks", check | dict(version=7))
    api("DELETE", path)
    with SessionLocal() as db:
        assert db.get(WinccScreenCheck, (sid, "one")) is None
        assert all("DEMO_SCREEN" not in str(vars(log)) for log in db.scalars(
            # 删除时照旧留下整张画面，删错了能找回
            select(AuditLog).where(AuditLog.entity.like("wincc_screen%"), AuditLog.action != "delete")))


def test_direction_and_layout_flags(api):
    """neat / rev 是开关：原样存回，只收真假；没有这两项的旧画面照常保存"""
    item = dict(id="c1", type="conveyor", x=0, y=0, w=220, h=60, rot=-15, bind={})
    for extra in ({}, {"neat": True, "rev": True}):
        row = api("POST", body=dict(name_en="DEMO", data={"items": [item | extra], "pipes": []}))
        assert row["data"]["items"][0] == item | extra
    for bad in ({"rev": "yes"}, {"neat": 1}):
        api("POST", body=dict(name_en="DEMO", data={"items": [item | bad]}), status=422)


def test_hidden_panel_is_kept_and_audited(api):
    data = dict(items=[], pipes=[], panel="mill")
    row = api("POST", body=dict(name_en="DEMO", data=data))
    path = f"/{row['id']}"

    def last():
        with SessionLocal() as db:
            log = db.scalar(select(AuditLog).filter_by(entity="wincc_screen", entity_id=str(row["id"]), action="update")
                            .order_by(AuditLog.id.desc()))
            return json.loads(log.old_value or "{}"), json.loads(log.new_value or "{}")

    row = api("PUT", path, dict(base_version=1, name_en="DEMO", data=data | {"hidden": True}))
    assert row["data"]["hidden"] is True
    assert next(s for s in api() if s["id"] == row["id"])["data"]["hidden"] is True
    old, new = last()
    assert old["panel_hidden"] is False and new["panel_hidden"] is True
    api("PUT", path, dict(base_version=2, name_en="DEMO", data=data | {"hidden": True}))
    assert "panel_hidden" not in last()[1]
    api("PUT", path, dict(base_version=3, name_en="DEMO", data=data))
    assert last()[1]["panel_hidden"] is False
