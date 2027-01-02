"""WinCC 地址表只在本厂监控页使用。工作簿、变量、地址均为虚构。"""

from io import BytesIO
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from alembic import command
from openpyxl import Workbook
from sqlalchemy import inspect, select, text

from app import assistant, migrate, permissions, translation_service, translations
from app.db import SessionLocal
from app.models import (
    AuditLog,
    Equipment,
    EquipmentPoint,
    Role,
    User,
    WinccPoint,
    WinccSource,
)
from app.wincc import ai, point_excel

from .test_account_limits import ok
from .test_company_3c_wincc import pair  # noqa: F401
from .test_migrations import engine  # noqa: F401
from .test_plant_scope import factory  # noqa: F401
from .test_repeat_submit import race

API = "/api/wincc"
POINTS = API + "/points"
PLC = POINTS + "/plc"
IMPORT = POINTS + "/import"
TABLE = POINTS + "/table"
FIELDS = ("plc_conn", "plc_group", "plc_address")
BLANK = ["", "", ""]
VALUES = ["DEMO_PLC_X", "DEMO_GROUP_42", "DB99,DBW10"]
DATA = dict(zip(FIELDS, VALUES))
ROW = ["DEMO_WORD", "演示", "无符号的 16 位值", "2", "WordToUnsignedWord", *VALUES]


def workbook(*sheets):
    book = Workbook()
    for i, rows in enumerate(sheets):
        sheet = book.create_sheet() if i else book.active
        sheet.title = f"Demo{i}"
        for row in rows:
            sheet.append(row)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def replace_xml(content, old, new, name="xl/worksheets/sheet1.xml"):
    out = BytesIO()
    with ZipFile(BytesIO(content)) as src, ZipFile(out, "w", ZIP_DEFLATED) as dst:
        for key in src.namelist():
            data = src.read(key)
            if key == name:
                assert old in data
                data = data.replace(old, new, 1)
            dst.writestr(key, data)
    return out.getvalue()


def upload(client, headers, data, filename="DEMO_PRIVATE.xlsx", **params):
    return client.post(TABLE, headers=headers, params=params, files={"file": (filename, data)})


def error(response, status, detail):
    assert response.status_code == status, response.text
    assert response.json() == {"detail": detail}


@pytest.fixture
def points(rollback_case):
    with SessionLocal.begin() as db:
        for code in ("J", "K"):
            db.add(WinccSource(code=code, name="Demo", allowed_ip="192.0.2.1", enabled=True, deleted=code == "K"))
        rows = [WinccPoint(source=c, item_id=f"DEMO_{i}", kind="number", active=i != 1,
                           name_zh="演示", name_checked=True) for i, c in enumerate("JJJK")]
        db.add_all(rows)
        db.flush()
        return [p.id for p in rows]


def test_permissions(client, admin_h, leader_h, points):
    patch = dict(id=points[0], base_plc=BLANK, **DATA)
    content = workbook([ROW])
    assert client.get(PLC).status_code == 401
    for view, edit, allow_import in [(False, False, False), (True, False, True), (False, True, False)]:
        with SessionLocal.begin() as db:
            role = db.scalar(select(Role).filter_by(code="leader"))
            role.permissions = role.permissions | {
                "wincc.view": "all" if view else "none", "wincc.edit": "all" if edit else "none",
                "wincc.import": "all" if allow_import else "none",
            }
        assert client.get(PLC, headers=leader_h).status_code == (200 if view or edit else 403)
        assert upload(client, leader_h, content).status_code == 403
        assert client.post(IMPORT, headers=leader_h, json={"items": [patch]}).status_code == 403
        assert client.put(POINTS, headers=leader_h, json=[patch]).status_code == (200 if edit else 403)
    assert ok(client.get(PLC, headers=admin_h)) == [dict(id=points[0], **DATA)]


def test_plant_scope(client, admin_h, pair):  # noqa: F811
    a, b, h = pair
    content = workbook([ROW])
    error(upload(client, h, content), 409, "choose a plant and reload the page")
    assert upload(client, h, content, **b.q).status_code == 403
    assert client.get(PLC, headers=h, params=b.q).status_code == 403
    assert ok(upload(client, h, content, **a.q))["sheets"][0]["rows"] == [ROW]
    batch = [dict(id=u.pid, base_plc=BLANK, **DATA) for u in (a, b)]
    assert client.put(POINTS, headers=h, params=a.q, json=batch).status_code == 404
    assert client.post(IMPORT, headers=h, params=a.q, json={"items": batch}).status_code == 404
    assert ok(client.get(PLC, headers=h, params=a.q)) == []
    ok(client.put(POINTS, headers=admin_h, params=b.q, json=[batch[1]]))
    assert ok(client.get(PLC, headers=h, params=a.q)) == []
    assert ok(client.get(PLC, headers=admin_h, params=b.q)) == [dict(id=b.pid, **DATA)]
    assert ok(client.post(IMPORT, headers=h, params=a.q, json={"items": [batch[0]]})) == {"updated": 1}


def test_import_edit_clear_and_audit(client, admin_h, points, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("只改地址不应触发翻译")

    monkeypatch.setattr(translations, "register_wincc", unexpected)
    monkeypatch.setattr(translation_service, "fill_names", unexpected)
    monkeypatch.setattr(translation_service, "enqueue_translations", unexpected)
    one, off, _, retired = points
    with SessionLocal.begin() as db:
        db.get(WinccPoint, retired).plc_address = VALUES[2]
    assert ok(client.get(PLC, headers=admin_h)) == []
    body = [dict(id=one, base_plc=BLANK, **{k: f"  {v} " for k, v in DATA.items()}),
            {"id": off, "base_plc": BLANK, "plc_conn": VALUES[0]}]
    assert ok(client.post(IMPORT, headers=admin_h, json={"items": body})) == {"updated": 2}
    result = client.get(PLC, headers=admin_h)
    assert result.headers["cache-control"] == "no-store"
    assert ok(result) == [dict(id=one, **DATA), {"id": off, "plc_conn": VALUES[0], "plc_group": "", "plc_address": ""}]
    empty = [{"id": one, "plc_address": "  "}, {"id": off, "plc_conn": VALUES[0], "base_plc": [VALUES[0], "", ""]}]
    assert ok(client.post(IMPORT, headers=admin_h, json={"items": empty})) == {"updated": 0}
    assert ok(client.get(PLC, headers=admin_h)) == result.json()
    error(client.put(POINTS, headers=admin_h, json=[{"id": retired, "base_plc": VALUES, "plc_conn": "X"}]),
          409, "wincc point source is retired")
    edit = {"id": one, "base_plc": VALUES, "plc_group": " ", "plc_conn": " DEMO_NEW "}
    saved = ok(client.put(POINTS, headers=admin_h, json=[edit]))[0]
    assert saved["name_checked"] and saved["name_zh"] == "演示" and not set(saved).intersection(FIELDS)
    assert ok(client.get(PLC, headers=admin_h))[0] == dict(id=one, **(DATA | {"plc_conn": "DEMO_NEW", "plc_group": ""}))
    clear = {"id": one, "base_plc": ["DEMO_NEW", "", VALUES[2]], "plc_conn": "", "plc_address": ""}
    ok(client.put(POINTS, headers=admin_h, json=[clear]))
    assert ok(client.get(PLC, headers=admin_h)) == result.json()[1:]
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.entity == "wincc_point")).all()
        assert len(logs) == 8 and {r.field for r in logs} == set(FIELDS)
        assert all(r.old_value is None and r.extra.keys() == {"plant_id"} for r in logs)
        assert sorted(r.new_value for r in logs) == ["changed"] * 5 + ["cleared"] * 3
        summary = db.scalars(select(AuditLog).filter_by(entity="wincc", entity_id="wincc_points")
                             .order_by(AuditLog.id)).all()
        assert [(r.extra["count"], r.extra["updated"]) for r in summary] == [(2, 2), (2, 0)]
        ids = ",".join(str(r.id) for r in logs)
    for path in ("/api/audit?entity=wincc_point", "/api/audit/detail?ids=" + ids):
        page = ok(client.get(path, headers=admin_h))
        assert all(x not in str(page) for x in [*VALUES, "DEMO_NEW"])


@pytest.mark.parametrize("method", ["put", "post"])
def test_validation_and_atomic_conflicts(client, admin_h, points, method):
    def save(*rows):
        if method == "put":
            return client.put(POINTS, headers=admin_h, json=list(rows))
        return client.post(IMPORT, headers=admin_h, json={"items": list(rows)})

    a, b = points[:2]
    for fields in [DATA, {"plc_group": None, "base_plc": BLANK}, {"plc_conn": 123, "base_plc": BLANK},
                   {"plc_address": "demo\0test", "base_plc": BLANK}, {"plc_address": "A" * 1025, "base_plc": BLANK},
                   *({"plc_conn": "demo", "base_plc": base} for base in [None, "abc", ["", ""], ["", 1, ""]])]:
        error(save(dict(id=a, **fields)), 422, "invalid wincc plc fields")
    if method == "put":
        error(save({"id": a, "plc_group": ""}), 422, "invalid wincc plc fields")
    # 普通校验失败也不能通过 FastAPI 的 input 回显整行或整批。
    invalid = save(dict(base_plc=BLANK, **DATA))
    assert invalid.status_code == 422 and all(v not in invalid.text for v in VALUES)
    if method == "post":
        patch = dict(id=a, base_plc=BLANK, **DATA)
        duplicate = save(patch, patch)
        assert duplicate.status_code == 422 and all(v not in duplicate.text for v in VALUES)
    ok(save({"id": b, "base_plc": BLANK, "plc_group": "G" * 1024}))
    # 预览后别人只改了组，也不能把旧预览里的地址写进去。第一行和审计一起回滚。
    error(save(dict(id=a, base_plc=BLANK, **DATA), {"id": b, "base_plc": BLANK, "plc_address": VALUES[2]}),
          409, "wincc point was changed by someone else")
    assert ok(client.get(PLC, headers=admin_h)) == [{"id": b, "plc_conn": "", "plc_group": "G" * 1024, "plc_address": ""}]
    with SessionLocal() as db:
        assert not db.scalar(select(AuditLog).filter_by(entity="wincc_point", entity_id=str(a)))


def test_concurrent_import_and_put(client, admin_h, _db_snapshot):
    # 两个独立会话，不能用共用连接的 rollback_case。
    with SessionLocal.begin() as db:
        p = WinccPoint(source="R", item_id="DEMO_RACE", kind="bool")
        db.add(p)
        db.flush()
        pid = p.id
    try:
        a, b = race(
            lambda: client.post(IMPORT, headers=admin_h, json={"items": [{"id": pid, "base_plc": BLANK, "plc_conn": "A"}]}),
            lambda: client.put(POINTS, headers=admin_h, json=[{"id": pid, "base_plc": BLANK, "plc_group": "B"}]),
        )
        assert sorted([a.status_code, b.status_code]) == [200, 409]
        error(b if a.is_success else a, 409, "wincc point was changed by someone else")
        result = next(row for row in ok(client.get(PLC, headers=admin_h)) if row["id"] == pid)
        assert (result["plc_conn"], result["plc_group"]) == (("A", "") if a.is_success else ("", "B"))
    finally:
        _db_snapshot()


def test_no_plc_in_regular_points_output_or_ai(client, admin_h, points):
    pid = points[0]
    response = client.put(POINTS, headers=admin_h, json=[dict(id=pid, base_plc=BLANK, **DATA)])
    saved, = ok(response)
    assert saved["id"] == pid and not set(saved).intersection(FIELDS)
    assert saved in ok(client.get(POINTS, headers=admin_h))
    issued = ok(client.post(API + "/out/clients", headers=admin_h, json={
        "name": "Demo", "scopes": ["points", "latest"], "sources": ["J"], "all_points": True,
    }))
    headers = {"Authorization": "Bearer " + issued["token"]}
    assert client.get(PLC, headers=headers).status_code == 401
    for path in ("points", "points?format=csv", "latest", "latest?format=csv"):
        r = client.get("/api/wincc-out/v1/" + path, headers=headers)
        assert r.is_success and saved["item_id"] in r.text
        assert all(x not in r.text for x in (*FIELDS, *VALUES))
    with SessionLocal() as db:
        point = db.get(WinccPoint, pid)
        assert set(FIELDS) <= inspect(point).unloaded
        report = SimpleNamespace(point_ids=[pid], lang="zh", kind="daily")
        sample = {"point_id": pid, "name": "Demo", "kind": "number", "avg": 1, "min": 0, "max": 2, "last": 2,
                  "analysis_allowed": True, "arrival_rate": 1, "valid_rate": 1}
        payload, _ = ai.payload(db, report, {"start": 0, "end": 1000, "rows": [sample]}, {"rows": []})
        assert payload["points"] and all(x not in str(payload) for x in (*FIELDS, *VALUES))
        user = db.scalar(select(User).filter_by(username="admin"))
        device = Equipment(code="DEMO-PLC-TEST", name_zh="演示水泵", department_id=1, source_lang="zh",
                           created_by=user.id, updated_by=user.id)
        db.add(device)
        db.flush()
        db.add(EquipmentPoint(equipment_id=device.id, point_id=pid))
        db.flush()
        ctx = assistant.Ctx(db=db, user=user, who=permissions.who(db, user), dept=1, lang="zh")
        sent = assistant.tool_monitoring_data(ctx, device.code)
        assert sent["equipment"][0]["points"] and all(x not in str(sent) for x in (*FIELDS, *VALUES))


def test_table_cached_formulas_dimensions_and_audit(client, admin_h, points):
    # 缓存的整数是 2.0，另一个公式没有缓存。第二张表包括第 30、31 列。
    content = workbook([[*ROW[:3], "=1+1", "=2+2", *VALUES], [], ["   "], ["DEMO_NEXT", None, 2.5]],
                       [["DEMO_MORE", *([None] * 28), "END", "IGNORE"], [None] * 30 + ["IGNORE"]],
                       [["DEMO_LAST", "=2+2"]])
    content = replace_xml(content, b"<f>1+1</f><v></v>", b"<f>1+1</f><v>2.0</v>")
    content = replace_xml(content, b'A1:H4', b'A1:A1')
    content = replace_xml(content, b'A1:AE2', b'A1:XFD1048576', "xl/worksheets/sheet2.xml")
    response = upload(client, admin_h, content)
    assert response.headers["cache-control"] == "no-store"
    assert ok(response) == {"sheets": [
        {"name": "Demo0", "rows": [[*ROW[:4], "", *VALUES], ["DEMO_NEXT", "", "2.5", "", "", "", "", ""]]},
        {"name": "Demo1", "rows": [["DEMO_MORE", *([""] * 28), "END"]]},
        {"name": "Demo2", "rows": [["DEMO_LAST", ""]]},
    ]}
    assert ok(client.get(PLC, headers=admin_h)) == []
    pid = ok(client.get(API + "/meta", headers=admin_h))["plant_id"]
    with SessionLocal() as db:
        log = db.scalars(select(AuditLog).filter_by(action="import", entity="wincc")).one()
        assert log.extra == {"plant_id": pid, "count": 4}
        assert log.old_value is log.new_value is log.field is None
        assert all(s not in str(vars(log)) for s in [*VALUES, "DEMO_PRIVATE", "DEMO_WORD"])


def test_table_invalid_and_limits(client, admin_h, rollback_case, monkeypatch):
    data = workbook([ROW], [ROW])
    invalid = "invalid wincc excel file"
    large = "wincc excel file too large"
    rows = "wincc excel too many rows"
    error(upload(client, admin_h, b"not a workbook"), 400, invalid)
    error(upload(client, admin_h, data[:-100]), 400, invalid)
    error(upload(client, admin_h, data, "demo.xls"), 400, invalid)
    encrypted = bytearray(data)
    encrypted[encrypted.index(b"PK\x01\x02") + 8] |= 1  # ZIP 条目声明加密
    error(upload(client, admin_h, bytes(encrypted)), 400, invalid)
    renamed = replace_xml(data, b"spreadsheetml.sheet.main+xml", b"spreadsheetml.template.main+xml",
                          "[Content_Types].xml")
    error(upload(client, admin_h, renamed), 400, invalid)
    missing = replace_xml(data, b"sheet2.xml", b"missing.xml", "xl/_rels/workbook.xml.rels")
    error(upload(client, admin_h, missing), 400, invalid)
    error(upload(client, admin_h, replace_xml(data, b"<worksheet", b"<!DOCTYPE x><worksheet")), 400, invalid)
    error(upload(client, admin_h, replace_xml(data, b'<row r="1"', b'<row r="1048576"')), 422, rows)
    error(upload(client, admin_h, workbook(*([[ROW]] * 21))), 413, large)
    for key, limit, status, detail in (("MAX_ROWS", 1, 422, rows), ("MAX_UNPACKED", 100, 413, large),
                                       ("MAX_FILE", len(data) - 1, 413, large), ("MAX_TEXT", 10, 413, large)):
        with monkeypatch.context() as patch:
            patch.setattr(point_excel, key, limit)
            error(upload(client, admin_h, data), status, detail)
    with SessionLocal() as db:
        assert not db.scalar(select(AuditLog).filter_by(entity="wincc", action="import"))


def test_display_keeps_old_columns(client, admin_h, rollback_case):
    url = API + "/views"
    old = ["name", "tag", "value", "quality", "time", "source"]
    for columns in (old, [*old, *FIELDS], old):
        rev = ok(client.get(url, headers=admin_h))["rev"]
        body = {"rev": rev, "items": {"default": {"columns": columns}}}
        assert ok(client.put(url, headers=admin_h, json=body))["items"] == body["items"]
        assert ok(client.get(API + "/view", headers=admin_h))["settings"]["columns"] == columns


def test_0111_preserves_points(engine):  # noqa: F811
    cfg = migrate.alembic_config()
    with engine.begin() as c:
        cfg.attributes["connection"] = c
        command.upgrade(cfg, "0110")
        insert = text("INSERT INTO wincc_points (id, source, item_id, kind, alias, name_zh, name_sr, name_en, unit, name_checked) "
                      "VALUES (:id, 'J', :tag, 'number', '', '演示', '', '', 'kW', true)")
        c.execute(insert, {"id": 1, "tag": "DEMO_OLD"})
        command.upgrade(cfg, "0111")
        c.execute(insert, {"id": 2, "tag": "DEMO_NEW"})
        assert c.execute(text("SELECT plc_conn, plc_group, plc_address FROM wincc_points")).all() == [("", "", "")] * 2
        columns = {col["name"]: col for col in inspect(c).get_columns("wincc_points")}
        assert all(not columns[k]["nullable"] for k in FIELDS)
        command.downgrade(cfg, "0110")
        assert not set(FIELDS).intersection(col["name"] for col in inspect(c).get_columns("wincc_points"))
        assert c.execute(text("SELECT item_id, name_zh, name_checked FROM wincc_points ORDER BY id")).all() == [
            ("DEMO_OLD", "演示", True), ("DEMO_NEW", "演示", True)]
