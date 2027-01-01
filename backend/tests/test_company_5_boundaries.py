"""分权后的两个厂。所有密钥、地址、输出选择均为虚构，系统动作由进程内替身记录。"""
from sqlalchemy import select

from app import alerts, audit, restore_service, server_address, storage_service, update_service
from app.db import SessionLocal
from app.models import AuditLog
from .test_account_limits import names, ok, role_id
from .test_company_2b import equipment
from .test_company_3c_wincc import API, pair
from .test_company_5_accounts import change, split
from .test_feishu_bots import BODY, BOTS, HOOK, SCHEDULE, SHARED
from .test_plant_scope import at, factory, person
from .test_wincc_out import CLIENT, CLIENTS, PUSH, PUSHES, isolated


def blocked(client, h, method, path, **kwargs):
    r = client.request(method, path, headers=h, **kwargs)
    assert r.status_code == 403 and r.json() == {"detail": "permission denied"}, (method, path, r.text)


def test_only_ops_can_administer_the_server(client, split, factory, monkeypatch):
    ops, biz = split
    a, _, b, _, _ = factory
    calls = []
    monkeypatch.setattr(server_address, "request", lambda hosts: calls.append(hosts))
    monkeypatch.setattr(server_address, "candidates", lambda: ["192.0.2.89"])
    monkeypatch.setattr(storage_service, "set_backup_dirs", lambda *args: calls.append("dirs"))
    monkeypatch.setattr(storage_service, "run_backup_now", lambda: calls.append("backup"))
    monkeypatch.setattr(restore_service, "request", lambda *args: calls.append("restore") or "demo")
    monkeypatch.setattr(update_service, "busy", lambda: False)
    monkeypatch.setattr(update_service, "sync_history", lambda db: None)
    monkeypatch.setattr(update_service, "request", lambda *args: calls.append("update") or "demo")
    monkeypatch.setattr(update_service, "save_token", lambda *args: calls.append("token"))
    monkeypatch.setattr(update_service, "check", lambda: calls.append("check"))
    monkeypatch.setattr(alerts, "current", lambda now: [dict(code="disk_low", path="DEMO_DISK")])
    actions = [
        ("PUT", "server-address", dict(hosts="192.0.2.89")),
        ("PUT", "storage", {"archive_months": 10}),
        ("POST", "storage/backup-now", None),
        ("POST", "storage/restore", dict(file="demo.zip", password="admin123")),
        ("POST", "system-update", dict(sha="1"*40, password="admin123")),
        ("PUT", "system-update/token", dict(token="demo")),
        ("PUT", "settings/llm/external-qa", dict(allowed=False)),
    ]
    for unit in (a, b):
        oh, bh = at(ops.h, unit), at(biz.h, unit)
        for h in (oh, bh):
            blocked(client, h, "POST", "/api/settings/llm/test", json=dict(provider="deepseek", translate_model="demo"))
        for path in ("storage", "storage/restore", "alerts", "system-update", "system-update/history",
                     "server-address", "settings/llm", "feishu/bots"):
            blocked(client, bh, "GET", "/api/" + path)
            ok(client.get("/api/" + path, headers=oh))
        for method, path, body in actions:
            blocked(client, bh, method, "/api/" + path, json=body)
            ok(client.request(method, "/api/" + path, headers=oh, json=body))
        for method, path in [("POST", "storage/archive-now"), ("POST", "storage/check"),
                             ("POST", "system-update/check"), ("POST", "system-update/history/1/commits"),
                             ("PUT", "settings/llm"), ("DELETE", "settings/llm"),
                             ("POST", "settings/llm/models"), ("POST", "analysis/feishu/test"),
                             ("PUT", "analysis/feishu"), ("POST", "feishu/bots/1/test")]:
            blocked(client, bh, method, "/api/" + path, json={})
    assert calls == ["192.0.2.89", "dirs", "backup", "restore", "update", "token"] * 2


def test_company_administration_and_business_data(client, split, factory):
    ops, biz = split
    a, _, b, _, _ = factory
    for unit in (a, b):
        oh, bh = at(ops.h, unit), at(biz.h, unit)
        pid = unit.plant
        for path in ["users", "roles", "roles/wide-review", "workers", "workers/fields", "area-roster",
                     "users/default-password", "glossary", "translation/status", "feedback", "audit", "audit/users",
                     "exams/settings", "experience-cards/settings", "collaborations/settings", "settings",
                     "shifts/config", f"area-admins?plant_id={pid}", f"plants/{pid}/checklist",
                     f"analysis/schedule?plant_id={pid}", "assistant/history?all_users=true"]:
            blocked(client, oh, "GET", "/api/" + path)
            ok(client.get("/api/" + path, headers=bh))
        for path in ("glossary/export", "workers/export.xlsx", "equipment", "tasks", "projects", "spares",
                     "equipment/1/docs/search?q=demo", "equipment/docs/1/file", "tasks/1", "audit/detail?ids=1",
                     "spares/issues?q=demo", "analysis", "translations", "branding/menu", "exams/export"):
            blocked(client, oh, "GET", "/api/" + path)
        for method, path in [("PUT", "nav-fixed"), ("PUT", "users/default-password"), ("POST", "workers"),
                             ("POST", "workers/fields"), ("POST", "departments"), ("POST", "plants"),
                             ("POST", "workshops"), ("POST", "teams"), ("PUT", "shifts/config"),
                             ("PUT", "holidays/2027-01-01"), ("POST", "translation/retry-failed"),
                             ("PUT", "collaborations/settings"), ("POST", "area-admins"), ("PATCH", "feedback/1"),
                             ("PATCH", "roles/1"), ("POST", "roles/1/wide-review"), ("POST", "tasks"),
                             ("POST", "equipment"), ("POST", "equipment/docs/1/preview"), ("POST", "transfers"),
                             ("POST", "analysis/1/feishu"), ("POST", "spares/self-check")]:
            blocked(client, oh, method, "/api/" + path, json={})
        blocked(client, oh, "POST", "/api/assistant/ask", json={"company": True, "question": "示例"})
        blocked(client, oh, "POST", "/api/assistant/ask", json={"plant_id": pid, "question": "示例"})
        for method, path, data in [
                ("POST", "roles", names("示例" + str(pid), plant_id=pid, permissions={"task.view": "plant"})),
                ("POST", "glossary", dict(zh=f"示例{pid}", en="Example", sr="Primer")),
                ("PUT", "branding", dict(zh="示例", en="Example", sr="Primer")),
                ("PUT", "experience-cards/settings", dict(enabled=False)),
                ("PUT", "exams/settings", dict(ai_comments=False)),
                ("PUT", f"settings?plant_id={pid}", dict(overdue_hours=20 + pid, overdue_handovers=3)),
                ("PUT", "analysis/schedule", dict(plant_id=pid, daily={}, weekly={}, monthly={}))]:
            blocked(client, oh, method, "/api/" + path, json=data)
            ok(client.request(method, "/api/" + path, headers=bh, json=data))
        staff = person(unit.team, role_id(client, bh, "leader"))
        assert client.post("/api/area-admins", headers=bh, json=dict(plant_id=pid, user_id=ops.id)).status_code == 400
        item = ok(client.post("/api/area-admins", headers=bh, json=dict(plant_id=pid, user_id=staff.uid)))
        blocked(client, oh, "DELETE", f"/api/area-admins/{item['id']}")
        ok(client.delete(f"/api/area-admins/{item['id']}", headers=bh))
    assert ok(client.get("/api/settings", headers=at(biz.h, a)))["overdue_hours"] == 20 + a.plant
    assert client.put(SCHEDULE, json=dict(daily={}, weekly={}, monthly={}), headers=biz.h).status_code == 409


def test_document_preview_rechecks_business_access(client, admin_h, factory, split, monkeypatch):
    a, _, b, _, _ = factory
    ops, _ = split
    monkeypatch.setattr(client, "cookies", {})
    for unit in (a, b):
        root = f"/api/equipment/{equipment(client, unit)['id']}/docs"
        h = at(ops.h, unit)
        ok(change(client, admin_h, ops.id, company_admin=True))
        doc = ok(client.post(root, headers=h, files={"file": ("demo.dwg", b"demo")}))
        path = f"/api/equipment/docs/{doc['id']}/preview"
        assert ok(client.post(path, headers=h))["url"] == path
        assert client.get(path).content == b"demo"  # 阅读器只带原 Cookie
        ok(change(client, admin_h, ops.id, company_admin=False))
        blocked(client, h, "POST", path)
        blocked(client, h, "GET", path.replace("preview", "file"))
        blocked(client, h, "POST", root, files={"file": ("other.dwg", b"other")})
        assert client.get(path).status_code == client.head(path).status_code == 403


def test_wincc_reception_output_and_monitoring(client, pair, split, isolated):
    a, b, limited = pair
    ops, biz = split
    for u, other in ((a, b), (b, a)):
        oh, bh = at(ops.h, u), at(biz.h, u)
        view = ok(client.get(API + "/meta", headers=bh, params=u.q))
        assert not view["is_admin"] and view["can_edit"] and "output_points" not in view
        meta = ok(client.get(API + "/meta", headers=oh, params=u.q))
        assert meta["is_admin"] and meta["ops_only"] and not any(meta[k] for k in ("can_edit", "can_export", "can_import"))
        tag, = meta["output_points"]
        assert tag["id"] == u.pid and "lo" not in tag and "unit" not in tag
        for part in ["/live", "/points", "/screens", "/faults/history", "/events", "/reports", "/view", "/trend-groups"]:
            blocked(client, oh, "GET", API + part, params=u.q)
            ok(client.get(API + part, headers=bh, params=u.q))
        edit = [dict(id=u.pid, unit="W")]
        blocked(client, oh, "PUT", API + "/points", params=u.q, json=edit)
        ok(client.put(API + "/points", headers=bh, params=u.q, json=edit))
        for path in [API + "/settings", API + "/bots", API + "/sources/diagnostics", CLIENTS, PUSHES]:
            for h in (bh, limited):
                blocked(client, h, "GET", path, params=u.q)
            ok(client.get(path, headers=oh, params=u.q))
            assert client.get(path, headers=oh, params=other.q).status_code == 409
            assert client.get(path, headers=ops.h).status_code == 409
        rows = ok(client.get(API + "/settings", headers=oh, params=u.q))
        assert [s["code"] for s in rows["sources"]] == [u.code]
        settings = dict(rev=rows["rev"], sources=rows["sources"])
        blocked(client, bh, "PUT", API + "/settings", params=u.q, json=settings)
        assert client.put(API + "/settings", headers=oh, json=settings).status_code == 409
        ok(client.put(API + "/settings", headers=oh, params=u.q, json=settings))
        key = API + f"/sources/{u.code}/key"
        blocked(client, bh, "POST", key, params=u.q)
        assert client.post(key, headers=ops.h, params=other.q).status_code == 404
        assert "key" in ok(client.post(key, headers=oh, params=u.q))
        for path, body in [(CLIENTS, CLIENT), (PUSHES, PUSH)]:
            data = body | dict(sources=[u.code], all_points=False, point_ids=[u.pid], enabled=False)
            blocked(client, bh, "POST", path, params=u.q, json=data)
            assert client.post(path, headers=oh, json=data).status_code == 409
            assert client.post(path, headers=oh, params=u.q, json=data | dict(point_ids=[other.pid])).status_code == 404
            row = ok(client.post(path, headers=oh, params=u.q, json=data))
            url = f"{path}/{row['id']}"
            assert client.put(url, headers=ops.h, params=other.q, json=data).status_code == 404
            blocked(client, bh, "DELETE", url, params=u.q)
            ok(client.delete(url, headers=oh, params=u.q))
        blocked(client, bh, "PUT", API + "/bots", params=u.q, json=dict(rev=0, items=[]))
        blocked(client, bh, "POST", API + "/bots/1/test", params=u.q)
        rev = ok(client.get(BOTS, headers=oh))["rev"]
        bot = BODY | dict(rev=rev, name="Demo " + u.code, plant_id=u.plant, url=HOOK, sources=[u.code], enabled=False)
        blocked(client, bh, "POST", BOTS, json=bot)
        assert client.post(BOTS, headers=oh, json=bot | dict(sources=[other.code])).status_code == 422
        ok(client.post(BOTS, headers=oh, json=bot))
        cfg = ok(client.get(SCHEDULE, headers=bh, params=u.q))
        assert [r["name"] for r in cfg["bots"]] == ["Demo " + u.code]
        assert "url_hint" not in cfg["bots"][0]
    assert client.put(SHARED, headers=ops.h, json=dict(url=HOOK)).status_code == 409


def test_single_plant_legacy_requests_and_audit(client, admin_h, split):
    ops, biz = split
    stale = ops.h | {"X-Department": "999999"}
    meta = ok(client.get(API + "/meta", headers=stale))
    ok(client.put(API + "/settings", headers=stale, json=dict(rev=0, sources=[dict(code="Q", name="Demo")])))
    assert [s["code"] for s in ok(client.get(API + "/settings", headers=stale))["sources"]] == ["Q"]
    assert ok(client.put(SHARED, headers=stale, json=dict(url=HOOK))) == {"plant_id": meta["plant_id"]}
    assert ok(client.get(SCHEDULE, headers=biz.h))["feishu"]["hint"] is None
    assert ok(client.get(SCHEDULE, headers=admin_h))["feishu"]["hint"]
    with SessionLocal.begin() as db:
        for ent, key in [("setting", "storage"), ("setting", "server_address"), ("setting", "llm"),
                         ("setting", "update"), ("setting", "backup"), ("wincc_out_push", "21"),
                         ("spare_issue", "99999")]:  # 旧快照的原异常已找不到
            audit.log(db, user_id=ops.id, action="update", entity=ent, entity_id=key,
                      new={"name": "DEMO_PRIVATE"}, old="DEMO_PRIVATE", extra=dict(reason="DEMO_PRIVATE"))
        db.flush()
        ids = db.scalars(select(AuditLog.id).where(AuditLog.old_value == "DEMO_PRIVATE")).all()
    for url in ["/api/audit", "/api/audit/detail?ids=" + ",".join(map(str, ids))]:
        blocked(client, ops.h, "GET", url)
        page = ok(client.get(url, headers=biz.h))
        assert "DEMO_PRIVATE" not in str(page)
        assert {r["id"] for r in page["items"]} >= set(ids)
        assert "DEMO_PRIVATE" in str(ok(client.get(url, headers=admin_h)))


def test_admin_diagnostics_not_returned_via_spares_or_audit(client, split, factory, monkeypatch):
    _, biz = split
    a, _, b, _, _ = factory
    monkeypatch.setattr(alerts, "current", lambda now: [dict(code="disk_low", path="DEMO_PRIVATE")])
    for u in (a, b):
        bh = at(biz.h, u)
        check = "/api/spares/self-check"
        issues = "/api/spares/issues"
        assert "storage" in ok(client.post(check, headers=u.h))["modules_checked"]
        search = {"q": "磁盘剩余空间不足"}
        result = ok(client.get(issues, headers=u.h, params=search))
        row, = result["items"]
        assert row["raw"]["module"] == "storage" and row["raw"]["path"] == "DEMO_PRIVATE"
        assert not ok(client.get(issues, headers=bh, params=search))["items"]
        assert client.patch(issues + "/" + str(row["id"]), headers=bh, json=dict(note="Demo")).status_code == 404
        assert ok(client.post(issues + "/batch", headers=bh, json=dict(action="resolve", ids=[row["id"]])))["changed"] == 0
        modules = ok(client.post(check, headers=bh))["modules_checked"]
        assert {"accounts", "roles"} <= set(modules) and not {"storage", "configuration"} & set(modules)
        assert "DEMO_PRIVATE" not in str(ok(client.get("/api/audit", headers=bh)))
        assert ok(client.get(issues, headers=u.h, params=search))["total"] == 1
