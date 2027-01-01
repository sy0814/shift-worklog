"""跨厂协作。两个厂独立的业务账号，系统管理员只开关功能。"""

from datetime import date, timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Attendance, AuditLog, Collaboration, Task, TaskHandover, User, Worker
from app.schedule_service import local_now
from app.task_service import aware
from .test_account_limits import ok, role_id
from .test_company_2b import equipment
from .test_plant_scope import at, blocked, denied, factory, person, task

BASE = "/api/collaborations"
SETTINGS = BASE + "/settings"


def switch(client, h, enabled):
    return client.put(SETTINGS, headers=h, json={"enabled": enabled})


@pytest.fixture
def pair(client, factory, admin_h):
    a, b, c, manager, role = factory
    a.user, c.user = manager, person(c.team, role)
    for u in (a, c):
        u.access = at(u.user.h, u)
    ok(switch(client, admin_h, True))
    return a, c


def call(client, u, path="", *, headers=None, **body):
    method = client.post if path else client.get
    return method(BASE + path, params={"plant_id": u.plant}, headers=headers or u.access,
                  **({"json": body} if path else {}))


def handover(c, tid):
    return dict(client_id=str(uuid4()), task_ids=[tid], to_team_id=c.team, to_plant_id=c.plant, note="更换完毕后复查")


def loan(c, a, day=None, count=1, kind="day"):
    return dict(client_id=str(uuid4()), from_team_id=a.team, to_department_id=c.dept, to_plant_id=c.plant,
                count=count, day=str(day or (local_now().date() + timedelta(days=2))),
                shift_kind=kind, note="需要检修资格")


def approve(client, c, cid, ids=None):
    preview = ok(call(client, c, f"/{cid}/preview", worker_ids=ids or []))
    return ok(call(client, c, f"/{cid}/decide", action="approve", status="pending", revision=preview["revision"],
                   worker_ids=ids or [], confirmed=True))


def new_task(client, a, **kw):
    return ok(client.post("/api/tasks", headers=a.access, json=task(a.team, **kw)))["id"]


def test_switch(client, admin_h, factory):
    a, b, c, manager, _ = factory
    assert ok(client.get(SETTINGS, headers=admin_h)) == {"enabled": False, "blockers": []}
    denied(client.get(SETTINGS, headers=manager.h))
    denied(switch(client, manager.h, True))
    a.access = at(manager.h, a)
    tid = new_task(client, a)
    data = handover(c, tid)
    assert call(client, a, "/handover", **data).status_code == 409
    assert call(client, a, "/loan", **loan(c, a)).status_code == 409
    assert "collaboration" not in ok(client.get("/api/duty", headers=a.access))
    url = f"/api/handover/default?team_id={a.team}&task_ids={tid}"
    assert "cross_teams" not in ok(client.get(url, headers=a.access))
    for enabled in [False, True]:
        ok(switch(client, admin_h, enabled))
        blocked(client.post("/api/handover", headers=a.access, json=data))
        blocked(client.put("/api/attendance", headers=a.h, json=dict(worker_id=manager.id, day=loan(c, a)["day"],
                           status="present", team_id=c.team, shift_kind="day")))
    assert c.team in [t["id"] for t in ok(client.get(url, headers=a.access))["cross_teams"]]
    assert client.post(BASE + "/handover", headers=a.access, json=data).status_code == 409
    assert call(client, a, "/handover", **(data | {"to_plant_id": a.plant})).status_code == 409
    assert call(client, c, "/handover", headers=at(manager.h, a), **data).status_code == 409
    row, = ok(call(client, a, "/handover", **data))
    assert ok(call(client, a, "/handover", **data)) == [row]
    assert call(client, a, "/handover", **handover(c, tid)).status_code == 409
    cid = row["id"]
    blocked_off = switch(client, admin_h, False)
    assert blocked_off.status_code == 409 and f"#{cid}" in blocked_off.json()["detail"]
    assert ok(client.get(SETTINGS, headers=admin_h))["blockers"][0]["id"] == cid
    ok(call(client, a, f"/{cid}/decide", action="withdraw", status="pending"))
    assert not ok(switch(client, admin_h, False))["enabled"]


def test_handover(client, pair, admin_h):
    a, c = pair
    with SessionLocal.begin() as db:
        db.get(User, a.user.uid).full_name = "示例发起人"
        db.get(User, c.user.uid).full_name = "示例处理人"
    tid = new_task(client, a)
    row, = ok(call(client, a, "/handover", **handover(c, tid)))
    cid = row["id"]
    preview, decide = f"/{cid}/preview", f"/{cid}/decide"
    attempt = dict(action="approve", status="pending")
    assert [x["id"] for x in ok(call(client, a))["sent"]] == [cid]
    received, = ok(call(client, c))["received"]
    assert received["id"] == cid and received["created_by_name"] == "示例发起人"
    assert received["handled_by_name"] is None and received["handled_at"] is None
    assert ok(client.get("/api/duty", headers=c.access))["collaboration"]["pending"] == 1
    assert ok(client.get("/api/duty", headers=a.access))["collaboration"]["pending"] == 0
    leader = at(person(c.team, role_id(client, admin_h, "leader")).h, c)
    assert not ok(call(client, c, headers=leader))["received"]
    denied(call(client, c, preview, headers=leader))
    denied(call(client, c, decide, headers=leader, **attempt))
    denied(call(client, a, decide, **attempt))
    denied(call(client, c, decide, action="withdraw", status="pending"))
    denied(client.get(f"/api/tasks/{tid}", headers=c.access))
    first = ok(call(client, c, preview))
    assert first["changed"] is False and first["content"]["zh"] == "检修"
    changed = ok(client.patch(f"/api/tasks/{tid}", headers=a.access, json=dict(content="复查轴承", lang="zh")))
    assert changed["status"] == "not_started" and changed["team_id"] == a.team
    assert call(client, c, decide, revision=first["revision"], confirmed=True, **attempt).status_code == 409
    latest = ok(call(client, c, preview))
    assert latest["changed"] and latest["content"]["zh"] == "复查轴承"
    attempt["revision"] = latest["revision"]
    assert call(client, c, decide, **attempt).status_code == 409
    assert ok(call(client, c, decide, confirmed=True, **attempt))["status"] == "approved"
    for unit, side in ((a, "sent"), (c, "received")):
        item, = ok(call(client, unit))[side]
        assert item["content"]["zh"] == "复查轴承"
        assert (item["created_by_name"], item["handled_by_name"]) == ("示例发起人", "示例处理人")
        assert item["created_at"] and item["handled_at"]
        assert not any(key.endswith(("username", "employee_no", "avatar_url", "avatar_path")) for key in item)
    hidden = call(client, c, headers=leader)
    assert not ok(hidden)["received"] and "示例发起人" not in hidden.text and "示例处理人" not in hidden.text
    assert call(client, c, decide, confirmed=True, **attempt).status_code == 409
    with SessionLocal() as db:
        assert db.get(Task, tid).status == "handed_over"
        new = db.scalars(select(Task).where(Task.source_task_id == tid)).one()
        assert (new.collaboration_id, new.team_id, new.plant_id, new.content_zh) == (cid, c.team, c.plant, "复查轴承")
        assert new.leftover_zh == "更换完毕后复查"
        assert db.scalars(select(TaskHandover).where(TaskHandover.from_task_id == tid)).one().to_task_id == new.id
        assert list(db.scalars(select(AuditLog.new_value).where(AuditLog.entity == "collaboration",
                    AuditLog.entity_id == str(cid), AuditLog.field == "status").order_by(AuditLog.id))) == [
                        "pending", "approved"]
    assert ok(client.get("/api/duty", headers=c.access))["collaboration"]["pending"] == 0
    denied(client.get(f"/api/tasks/{new.id}", headers=a.access))
    ok(client.get(f"/api/tasks/{new.id}", headers=c.access))
    ok(switch(client, admin_h, False))


def test_no_self_approval_or_extra_unit(client, pair):
    a, c = pair
    # 同一个系统管理员换到接收单位，仍不能同意自己的单。
    request = handover(c, new_task(client, a))
    row, = ok(call(client, a, "/handover", headers=a.h, **request))
    other = ok(call(client, a, "/loan", headers=a.h, **loan(c, a)))
    assert not ok(call(client, c, headers=c.h))["received"]
    assert ok(client.get("/api/duty", headers=c.h))["collaboration"]["pending"] == 0
    for cid in (row["id"], other["id"]):
        denied(call(client, c, f"/{cid}/preview", headers=c.h))
        denied(call(client, c, f"/{cid}/decide", headers=c.h, action="approve", status="pending"))
    assert ok(client.get("/api/duty", headers=c.access))["collaboration"]["pending"] == 2
    assert "collaboration" not in ok(client.get("/api/duty?which=next", headers=c.access))
    assert not ok(call(client, c))["sent"]
    blocked_off = switch(client, a.h, False)
    assert all(f"#{r['id']}" in blocked_off.json()["detail"] for r in (row, other))


def test_batch_and_changed_receiver(client, pair):
    a, c = pair
    first, second, foreign = new_task(client, a), new_task(client, a), new_task(client, c)
    req = handover(c, first) | dict(lang="sr", note="Проверити")
    denied(call(client, a, "/handover", **(req | {"task_ids": [first, second, foreign]})))
    assert not ok(call(client, c))["received"]
    req.update(task_ids=[first, first, second])
    rows = ok(call(client, a, "/handover", **req))
    assert [r["task_id"] for r in rows] == [first, second]
    assert rows[0]["note"] == "Proveriti"
    assert ok(call(client, a, "/handover", **req)) == rows
    cid = rows[0]["id"]
    view = ok(call(client, c, f"/{cid}/preview"))
    with SessionLocal.begin() as db:
        db.get(Worker, c.user.id).role_id = None
    denied(call(client, c, f"/{cid}/decide", action="approve", status="pending", revision=view["revision"]))
    assert not ok(call(client, c))["received"]
    with SessionLocal() as db:
        assert db.get(Task, first).status == "not_started"
        assert db.get(Collaboration, cid).status == "pending"
        assert db.scalar(select(AuditLog.id).where(AuditLog.entity == "collaboration",
                         AuditLog.entity_id == str(cid), AuditLog.new_value == "approved")) is None


def test_project_handover_and_return(client, pair):
    a, c = pair
    title = "原厂内部计划"
    p = ok(client.post("/api/projects", headers=a.access, json=dict(name=title, lang="zh", team_id=a.team,
           subs=[dict(content="跨厂处理", team_id=a.team), dict(content="另一项工作", team_id=a.team)])))
    url = f"/api/projects/{p['id']}"

    def send(src, dst, task_id):
        cid = ok(call(client, src, "/handover", **handover(dst, task_id)))[0]["id"]
        approve(client, dst, cid)
        with SessionLocal() as db:
            return db.get(Collaboration, cid).outcome["task_id"]

    original = p["subs"][0]["id"]
    middle = send(a, c, original)
    denied(client.get(url, headers=c.access))
    denied(client.post(f"{url}/subs/{original}/assign", headers=c.access, json=dict(team_id=c.team)))
    assert title not in client.get("/api/projects", headers=c.access).text
    assert not ok(client.get(f"/api/tasks/{middle}", headers=c.access))["project"]
    for u in (a, c):
        denied(client.post(f"{url}/subs/{middle}/assign", headers=u.access, json=dict(team_id=u.team)))
    ok(client.post(f"/api/tasks/{middle}/logs", headers=c.access, json=dict(content="对方内部记录", lang="zh")))
    home = ok(client.get(url, headers=a.access))
    assert home["total"] == 2 and [x["id"] for x in home["subs"]] == [p["subs"][1]["id"]]
    back = send(c, a, middle)
    returned = ok(client.get(f"/api/tasks/{back}", headers=a.access))
    assert returned["project"]["id"] == p["id"] and returned["log_count"] == 0
    assert not ok(client.get(f"/api/tasks/{back}/logs", headers=a.access))
    assert [x["id"] for x in ok(client.get(f"/api/tasks/{back}/segments", headers=a.access))["segments"]] == [back]
    denied(client.get(f"/api/tasks/{back}/history", headers=c.access))


@pytest.mark.parametrize("end", ["done", "discarded", "handed_over", "disabled", "lost_permission"])
def test_expiry(client, pair, end):
    a, c = pair
    tid = new_task(client, a)
    row, = ok(call(client, a, "/handover", **handover(c, tid)))
    cid = row["id"]
    first = ok(call(client, c, f"/{cid}/preview"))
    with SessionLocal.begin() as db:
        if end == "disabled":
            db.get(User, a.user.uid).is_active = False
        elif end == "lost_permission":
            db.get(Worker, a.user.id).role_id = None
        else:
            db.get(Task, tid).status = end
    response = call(client, c, f"/{cid}/decide", action="approve", status="pending", revision=first["revision"])
    assert response.status_code == 409 and response.json()["detail"] == "collaboration expired"
    assert ok(call(client, c))["received"][0]["status"] == "expired"
    with SessionLocal() as db:
        assert not db.scalar(select(Task.id).where(Task.source_task_id == tid))


def att(db, wid, day):
    return db.scalar(select(Attendance).where(Attendance.worker_id == wid, Attendance.day == day))


def test_loan(client, pair, admin_h):
    a, c = pair
    w, other = person(c.team), person(c.team)
    req = loan(c, a, count=2)
    d = date.fromisoformat(req["day"])
    body = dict(worker_id=w.id, day=str(d), status="leave", note="原备注")
    ok(client.put("/api/attendance", headers=c.access, json=body))
    with SessionLocal() as db:
        old = att(db, w.id, d)
        name = db.get(Worker, w.id).name
    row = ok(call(client, a, "/loan", **req))
    cid = row["id"]
    assert ok(call(client, a, "/loan", **req))["id"] == cid
    assert name not in call(client, a).text
    preview, decide = f"/{cid}/preview", f"/{cid}/decide"
    denied(call(client, a, preview))
    assert call(client, c, preview, worker_ids=[a.user.id]).status_code == 400
    assert call(client, c, preview, worker_ids=[w.id, w.id]).status_code == 400
    people = [w.id, other.id]
    first = ok(call(client, c, preview, worker_ids=people))
    assert {x["id"] for x in first["workers"]} >= set(people)
    assert a.user.id not in [x["id"] for x in first["workers"]]
    assert any(r["status"] == "leave" for r in first["conflicts"])
    attempt = dict(action="approve", status="pending", worker_ids=people, revision=first["revision"])
    assert call(client, c, decide, **attempt).status_code == 409
    assert ok(call(client, c, decide, confirmed=True, **attempt))["status"] == "approved"
    assert call(client, c, decide, confirmed=True, **attempt).status_code == 409
    assert call(client, a, decide, action="withdraw", status="pending").status_code == 409
    assert switch(client, admin_h, False).status_code == 409
    with SessionLocal() as db:
        for wid in people:
            x = att(db, wid, d)
            assert (x.team_id, x.collaboration_id, x.shift_kind, x.status, x.hours) == (a.team, cid, "day", "present", None)
    for status in ("default", "present", "sick"):
        assert client.put("/api/attendance", headers=c.access, json=body | {"status": status}).status_code == 409
        assert client.put("/api/attendance/batch", headers=c.access, json=dict(
            worker_ids=people, start=str(d), end=str(d), status=status)).status_code == 409
    for left, right in ((w.id, c.user.id), (c.user.id, w.id), (w.id, other.id)):
        swap = client.post("/api/attendance/swap", headers=c.access, json=dict(worker_a=left, worker_b=right, day=str(d)))
        assert swap.status_code == 409 and swap.json()["detail"] == "withdraw the loan before changing attendance"
    wb = Workbook()
    wb.active.append(["day", "no", "name", "status"])
    wb.active.append([str(d), name, name, "leave"])
    data = BytesIO()
    wb.save(data)
    assert client.post("/api/attendance/import", headers=c.access, files={"file": ("a.xlsx", data.getvalue())}).status_code == 409
    assert "原备注" not in call(client, a).text
    assert ok(call(client, c, decide, action="withdraw", status="approved"))["status"] == "withdrawn"
    with SessionLocal() as db:
        restored = att(db, w.id, d)
        assert (restored.id, restored.status, restored.note, restored.updated_by, aware(restored.updated_at),
                restored.collaboration_id) == (old.id, "leave", "原备注", old.updated_by, aware(old.updated_at), None)
        assert att(db, other.id, d) is None
    ok(switch(client, admin_h, False))


def test_project_other_team_photo(client, admin_h, rollback_case, monkeypatch):
    """本班组可从项目详情看同厂另一班组的子项目照片，不能单独查那条任务。"""
    from .test_tasks import jpeg, upload

    teams = {t["code"]: t["id"] for t in ok(client.get("/api/teams", headers=admin_h))}
    viewer = person(teams["T1"]).h
    project = ok(client.post("/api/projects", headers=admin_h, json=dict(
        name="示例项目", lang="zh", team_id=teams["T1"], transferable=False,
        subs=[dict(content="另一班组的工作", team_id=teams["T2"])])))
    tid = project["subs"][0]["id"]
    ok(upload(client, admin_h, tid, jpeg(size=(40, 40))))
    denied(client.get(f"/api/tasks/{tid}", headers=viewer))
    detail = ok(client.get(f"/api/projects/{project['id']}", headers=viewer))
    photo, = detail["subs"][0]["attachments"]
    monkeypatch.setattr("app.permissions.who", lambda *a, **kw: pytest.fail("取图不应重算权限和排班"))
    for variant in ("thumb", "view", "original"):
        assert client.get(photo["url_" + variant]).status_code == 200


def test_only_requested_devices_and_local_history(client, pair, admin_h):
    from app import assistant, fault_snapshots, permissions, translation_service
    from .test_tasks import jpeg, upload
    a, c = pair
    first, second, private = [equipment(client, a) for _ in range(3)]
    eid = first["id"]
    root = f"/api/equipment/{eid}"
    part, = ok(client.post(root + "/parts", headers=a.h, json=dict(name={"zh": "示例部件"})))
    ok(client.post(f"{root}/parts/{part['id']}/photo", headers=a.h,
                   files={"file": ("part.jpg", jpeg(size=(40, 40)), "image/jpeg")}))
    doc = ok(client.post(root + "/docs", headers=a.h, files={"file": ("sample.dwg", b"demo data")}))
    file = f"/api/equipment/docs/{doc['id']}"
    ok(client.put(file + "/cad-text", headers=a.h, json={"items": [["DemoMark", ""]]}))
    tid = new_task(client, a, equipment_id=eid)
    path = f"/api/tasks/{tid}"
    ok(client.post(path + "/logs", headers=a.access, json={"content": "内部日志", "lang": "zh"}))
    photo = ok(upload(client, a.access, tid, jpeg(size=(40, 40))))
    cid = ok(call(client, a, "/handover", **handover(c, tid)))[0]["id"]
    denied(client.get(root + "/docs", headers=c.access))
    view = ok(call(client, c, f"/{cid}/preview"))
    assert view["attachments"] == 1 and [d["id"] for d in view["devices"]] == [eid]
    assert not ok(client.get(root, headers=c.access))["can_manage"]
    assert not ok(client.get(root + "/docs", headers=c.access))["can_upload"]
    assert ok(client.get(root + "/docs/search?q=DemoMark", headers=c.access))["items"]
    assert not ok(client.get("/api/equipment?all_departments=true", headers=c.access))
    denied(client.get(f"/api/equipment/{private['id']}", headers=c.access))
    denied(client.get(root, headers=person(c.team).h))
    denied(client.get(path + "/history", headers=c.access))
    # 查任务和部件时验权限，已签发的图片链接在有效期内可直接打开。
    part_url = ok(client.get(root + "/parts", headers=c.access))[0]["photo_url"]
    assert client.get(photo["url_thumb"], headers=c.access).status_code == 200
    denied(client.get(file + "/file", headers=c.access))
    denied(client.put(file + "/cad-text", headers=c.access, json={"items": []}))
    denied(client.post(file + "/texts", headers=c.access, json=dict(lang="en", items=[])))
    denied(client.post(file + "/translation", headers=c.access, json=dict(lang="en")))
    denied(client.post(root + "/parts", headers=c.access, json=dict(name={"zh": "部件"})))
    denied(client.patch(root, headers=c.access, json={"model": "V"}))
    denied(client.delete(file, headers=c.access))
    denied(client.get("/api/audit?entity=collaboration", headers=c.access))
    assert client.post("/api/tasks", headers=c.access, json=task(c.team, equipment_id=eid)).status_code == 400
    with SessionLocal() as db:
        u = db.get(User, c.user.uid)
        ctx = assistant.Ctx(db, u, permissions.who(db, u), c.dept, "zh")
        assert not assistant.tool_search_documents(ctx, "DemoMark")["results"]
    url = ok(client.post(file + "/preview", headers=c.access))["url"]
    assert client.get(url).content == b"demo data"
    denied(client.get(url, headers=a.access))
    ok(client.patch(path, headers=a.access, json=dict(equipment_ids=[second["id"]])))
    denied(client.get(url))
    denied(client.get(root, headers=c.access))
    denied(client.get(root + "/parts", headers=c.access))
    assert client.get(part_url).status_code == 200
    approve(client, c, cid)
    with SessionLocal() as db:
        new = db.get(Collaboration, cid).outcome["task_id"]
        assert not translation_service.pending_fields(db.get(Task, new))
        assert not translation_service.needs_classify(db, db.get(Task, new))
        assert fault_snapshots.endpoints(db, [tid]) == {tid: tid}
        assert fault_snapshots.endpoints(db, [new], backwards=True) == {new: new}
    target = f"/api/tasks/{new}"
    data = ok(client.get(target, headers=c.access))
    assert data["log_count"] == 0 and data["devices"][0]["equipment"]["id"] == second["id"]
    assert data["devices"][0]["read_only_docs"]
    params = dict(task_id=new, equipment_id=second["id"])
    ok(client.get("/api/dispatch/recommend", headers=c.access, params=params))
    denied(client.get("/api/dispatch/recommend", headers=c.access, params=params | {"equipment_id": private["id"]}))
    saved = ok(client.put(target + "/devices", headers=c.access,
                          json=dict(devices=[dict(equipment_id=second["id"], result="normal")])))
    assert saved["devices"][0]["result"] == "normal"
    assert not ok(client.get(path, headers=a.access))["devices"][0]["result"]
    assert ok(client.get(target + "/logs", headers=c.access)) == []
    assert "内部日志" not in client.get(target + "/history", headers=c.access).text
    assert client.get(data["attachments"][0]["url_thumb"]).status_code == 200
    assert client.get(data["attachments"][0]["url_thumb"], headers=a.access).status_code == 200
    for u, k in ((a, tid), (c, new)):
        segments = ok(client.get(f"/api/tasks/{k}/segments", headers=u.access))["segments"]
        assert [x["id"] for x in segments] == [k]
    # 后来管理员补上的外厂设备不随原授权开放。
    ok(client.patch(target, headers=c.h, json=dict(equipment_ids=[second["id"], private["id"]])))
    denied(client.get(f"/api/equipment/{private['id']}/docs", headers=c.access))
    assert [x["equipment"]["id"] for x in ok(client.get(target, headers=c.access))["devices"]] == [second["id"]]
    ok(switch(client, admin_h, False))
    ok(client.get(f"/api/equipment/{second['id']}/docs", headers=c.access))
    denied(client.get(url))


def test_reject_and_lose_access(client, pair):
    a, c = pair
    eq = equipment(client, a)
    cid = ok(call(client, a, "/handover", **handover(c, new_task(client, a, equipment_id=eq["id"]))))[0]["id"]
    ok(call(client, c, f"/{cid}/preview"))
    url = f"/api/equipment/{eq['id']}/docs"
    ok(client.get(url, headers=c.access))
    action = dict(status="pending", action="reject", reply="本班无法接收")
    ok(call(client, c, f"/{cid}/decide", **action))
    denied(client.get(url, headers=c.access))
    assert call(client, c, f"/{cid}/decide", **action).status_code == 409
    row, = ok(call(client, a))["sent"]
    assert (row["status"], row["reply"]) == ("rejected", "本班无法接收")


def test_loan_expiry_and_switch(client, pair, admin_h, monkeypatch):
    from app import collaboration
    from app.routers import collaborations
    a, c = pair
    wid = person(c.team).id
    approved, pending = [ok(call(client, a, "/loan", **loan(c, a)))["id"] for _ in range(2)]
    approve(client, c, approved, [wid])
    with SessionLocal() as db:
        row = db.get(Collaboration, approved)
        end, day = aware(row.ends_at), date.fromisoformat(row.snapshot["day"])
    assert [x["id"] for x in ok(client.get(SETTINGS, headers=admin_h))["blockers"]] == [approved, pending]
    for mod in (collaboration, collaborations):
        monkeypatch.setattr(mod, "utcnow", lambda: end)
    # 已下班的借调不再能撤回，待确认的申请仍提醒到对方处理为止。
    assert [x["id"] for x in ok(client.get(SETTINGS, headers=admin_h))["blockers"]] == [pending]
    assert call(client, a, f"/{approved}/decide", action="withdraw", status="approved").status_code == 409
    assert call(client, c, f"/{pending}/preview").status_code == 409
    assert not ok(switch(client, admin_h, False))["enabled"]
    with SessionLocal() as db:
        assert db.get(Collaboration, pending).status == "expired"
        assert att(db, wid, day).collaboration_id == approved


def test_loan_work_and_least_access(client, pair, factory):
    from openpyxl import load_workbook
    from app import analysis, assistant, permissions
    from app.models import Plant, TaskWorker, Team, utcnow
    from app.schedule_service import load_schedule
    a, c = pair
    b = factory[1]
    w, other = person(c.team), person(c.team)
    with SessionLocal.begin() as db:
        d, k = load_schedule(db).for_team(a.team).shift_at(local_now())
        db.get(Team, a.team).pattern = [k]
        db.get(Team, b.team).pattern = [k]
        name = db.get(Worker, w.id).name
        host = db.get(Plant, a.plant).name_zh
    req = loan(c, a, d, kind=k)
    cid = ok(call(client, a, "/loan", **req))["id"]
    slot = dict(team_id=a.team, team_chosen=True, shift_date=str(d), shift_kind=k)
    blocked(client.post("/api/tasks", headers=a.h, json=task(a.team, worker_ids=[w.id], shift_date=str(d), shift_kind=k)))
    approve(client, c, cid, [w.id])
    opts = ok(client.get("/api/assignable", headers=a.access, params=slot))
    assert w.id in opts["worker_ids"] and other.id not in opts["worker_ids"]
    assert opts["guests"] == [dict(id=w.id, name=name, team_id=a.team, is_active=True)]
    elsewhere = ok(client.get("/api/assignable", headers=b.h, params=slot | {"team_id": b.team}))
    assert w.id not in elsewhere["worker_ids"] and "guests" not in elsewhere
    blocked(client.post("/api/tasks", headers=b.h, json=task(b.team, worker_ids=[w.id], shift_date=str(d), shift_kind=k)))
    grid = ok(client.get("/api/attendance", headers=a.access, params=dict(team_id=a.team,
                    start=str(d - timedelta(days=1)), end=str(d + timedelta(days=2)))))
    cells = grid["cells"][str(w.id)]
    assert [day for day, cell in cells.items() if cell["status"]] == [str(d)]
    assert cells[str(d)]["loan_locked"]
    denied(client.get(f"/api/attendance?team_id={a.team}&start={d}&end={d}", headers=w.h))
    duty = ok(client.get("/api/duty", headers=a.access))
    guest = next(r for team in duty["teams"] for r in team["workers"] if r["worker"]["id"] == w.id)
    assert guest["worker"]["department_id"] is guest["worker"]["role_id"] is guest["role_id"] is None
    denied(client.get(f"/api/workers/{w.id}/day?day={d + timedelta(days=1)}", headers=a.access))
    denied(client.get(f"/api/explain/worker/{w.id}?day={d}", headers=a.access))
    why = ok(client.get(f"/api/explain/worker/{w.id}?day={d}", headers=c.access))
    assert any(x["code"] == "loan" and x["team_id"] == a.team and x["host"]["name_zh"] for x in why["steps"])
    assert name not in client.get("/api/workers?for_assignment=true", headers=a.access).text
    now = utcnow()
    body = task(a.team, worker_ids=[w.id], shift_date=str(d), shift_kind=k, status="done",
                start_at=(now - timedelta(hours=1)).isoformat(), end_at=now.isoformat()) | {"content": "用人厂专有内容"}
    assigned = ok(client.post("/api/tasks", headers=a.access, json=body))
    tid = assigned["id"]
    assert assigned["workers"][0]["team_id"] is assigned["workers"][0]["department_id"] is None
    denied(client.get(f"/api/tasks/{tid}", headers=c.access))
    with SessionLocal() as db:
        assert db.get(TaskWorker, (tid, w.id)).loan_id == cid
        for u in (a, c):
            stats = analysis.build_stats(db, d, d, u.team, "zh", u.dept, plant_id=u.plant)
            mine = [p for p in stats["people"] if p["name"] == name]
            if u == a:
                assert not mine
            else:
                assert mine[0]["task_hours"] == 1 and "用人厂专有内容" not in str(stats)
        actor = db.get(User, c.user.uid)
        ctx = assistant.Ctx(db, actor, permissions.who(db, actor), c.dept, "zh")
        out = assistant.tool_worker_work(ctx, name, str(d), str(d))
        assert out["people"][0]["hours"] == 1 and "用人厂专有内容" not in str(out)
    ok(call(client, a, f"/{cid}/decide", action="withdraw", status="approved"))
    blocked(client.post("/api/tasks", headers=a.h, json=body | {"client_id": str(uuid4())}))
    for u in (a, c):
        r = client.get("/api/export/tasks", headers=u.access, params=dict(start=str(d), end=str(d)))
        assert r.status_code == 200, r.text[:100] if r.status_code != 200 else ""
        book = load_workbook(BytesIO(r.content))
        rows = [r for r in book.worksheets[1].values if r[0] == name]
        if u == a:
            assert not rows
        else:
            assert rows[0][11] == 1 and host in rows[0][13]
            assert "用人厂专有内容" not in str(list(book.worksheets[0].values))


def test_guest_dispatch_and_permissions(client, pair, admin_h):
    from app import assistant, permissions
    from app.models import Team
    from app.schedule_service import load_schedule
    a, c = pair
    w = person(c.team, role_id(client, admin_h, "dept_admin"))
    with SessionLocal.begin() as db:
        sched = load_schedule(db).for_team(a.team)
        d, k = sched.shift_at(local_now())
        until = (sched.shift_window(d, k)[1] + timedelta(hours=1)).time().isoformat()
        for u in (a, c):
            db.get(Team, u.team).pattern = [k]
        name = db.get(Worker, w.id).name
        other_name = db.get(Worker, c.user.id).name
    when = dict(shift_date=str(d), shift_kind=k)
    text = "原厂专用测试作业"
    for status in ("done", "in_progress"):
        body = task(c.team, worker_ids=[w.id], status=status, **when) | {"content": text}
        ok(client.post("/api/tasks", headers=c.access, json=body))
    cid = ok(call(client, a, "/loan", **loan(c, a, d, kind=k)))["id"]
    approve(client, c, cid, [w.id])
    params = dict(team_id=a.team, team_chosen=True, text=text, **when)
    assert ok(client.get("/api/auth/me", headers=w.h))["on_loan"]
    items = ok(client.get("/api/dispatch/recommend", headers=a.access, params=params))["items"]
    guest = next(x for x in items if x["worker_id"] == w.id)
    assert guest["team_id"] == a.team and not guest["busy"]
    assert guest["similar"] == guest["total"] == guest["assigned"] == 0
    assert other_name not in str(items)
    with SessionLocal() as db:
        actor = db.get(User, a.user.uid)
        ctx = assistant.Ctx(db, actor, permissions.who(db, actor), a.dept, "zh")
        assert next(x for x in assistant.tool_on_duty(ctx)["people"] if x["name"] == name)["status"] == "idle"
        assert assistant.tool_search_tasks(ctx, keyword=text)["total"] == 0
        borrower = permissions.who(db, db.get(User, w.uid))
        assert borrower.team_ok("task.view", a.team)
        assert not borrower.team_ok("worker.pin", a.team)
    for path in ("attendance", "overtime", "overtime/people", "export/tasks"):
        denied(client.get(f"/api/{path}?team_id={a.team}&start={d}&end={d}", headers=w.h))
    denied(client.put("/api/attendance", headers=w.h, json=dict(worker_id=a.user.id, day=str(d), status="leave")))
    denied(client.get(f"/api/explain/worker/{a.user.id}?day={d}", headers=w.h))
    denied(call(client, a, headers=w.h))
    for wid in (w.id, c.user.id):
        r = client.post("/api/overtime", headers=a.access, json=dict(worker_ids=[wid], day=str(d), until="12:00"))
        denied(r)
        assert name not in r.text and other_name not in r.text
    note = "用人厂整班加班的内部备注"
    ok(client.post("/api/overtime", headers=a.access, json=dict(team_id=a.team, day=str(d), shift_kind=k, until=until, note=note)))
    assert note in client.get(f"/api/overtime?team_id={a.team}&start={d}&end={d}", headers=a.access).text
    people = ok(client.get(f"/api/overtime/people?team_id={c.team}&start={d}&end={d}", headers=c.access))
    assert note not in str(people) and next(x for x in people if x["worker_id"] == w.id)["hours"] == 1


def test_single_and_stale_header(client, admin_h, rollback_case):
    stale = admin_h | {"X-Department": "99999999"}
    assert ok(client.get(SETTINGS, headers=stale)) == {"enabled": False, "blockers": []}
    assert switch(client, stale, True).status_code == 409
    assert "collaboration" not in ok(client.get("/api/duty", headers=stale))
    assert "on_loan" not in ok(client.get("/api/auth/me", headers=stale))
    for suffix in ("", "/search?q=demo"):
        assert client.get("/api/equipment/99999999/docs" + suffix, headers=stale).status_code == 404
    tid = ok(client.post("/api/tasks", headers=stale, json=task(1)))["id"]
    assert "cross_teams" not in ok(client.get(f"/api/handover/default?team_id=1&task_ids={tid}", headers=stale))
    next_task, = ok(client.post("/api/handover", headers=stale, json=dict(task_ids=[tid], to_team_id=2)))
    assert next_task["team_id"] == 2
    assert client.get(BASE, headers=stale).status_code == 409


def test_two_shift_calendars(client, pair, monkeypatch):
    from datetime import datetime, time
    from app.models import ShiftConfig, Team
    from app.routers.handover import perform_handover
    from app.task_service import to_utc
    from fastapi import HTTPException

    a, c = pair
    tid = new_task(client, a)
    now = datetime(2031, 3, 6, 15, 30)
    monkeypatch.setattr("app.routers.handover.local_now", lambda: now)
    monkeypatch.setattr("app.routers.handover.utcnow", lambda: to_utc(now))
    with SessionLocal.begin() as db:
        cfg = db.scalar(select(ShiftConfig).where(ShiftConfig.plant_id == c.plant))
        cfg.day_start, cfg.middle_start, cfg.night_start = time(8), time(16), time(23)
        db.get(Team, c.team).pattern = ["day"]
        src = db.get(Task, tid)
        src.status, src.start_at, src.shift_date, src.shift_kind = "in_progress", to_utc(now.replace(hour=12)), now.date(), "day"
        for kwargs in (dict(auto=True), dict(kind="continue")):
            with pytest.raises(HTTPException) as e:
                perform_handover(db, [src], c.team, None, "zh", a.user.uid, **kwargs)
            assert e.value.status_code == 409
    cid = ok(call(client, a, "/handover", **handover(c, tid)))[0]["id"]
    approve(client, c, cid)
    with SessionLocal() as db:
        assert aware(db.get(Task, tid).end_at) == to_utc(now.replace(minute=0))
        child = db.scalars(select(Task).where(Task.source_task_id == tid)).one()
        assert (child.shift_date, child.shift_kind) == (now.date(), "day")


def test_spares_stay_with_issuer(client, pair):
    from app.models import SpareMovement
    from .test_spares import BASE as SPARES, api_part, api_receive, api_usage
    a, c = pair
    source, target = (dict(h=u.h, equipment=equipment(client, u)) for u in pair)
    eid = source["equipment"]["id"]
    tid = new_task(client, a, equipment_id=eid)

    def issue(unit, site, task_id):
        spare = api_part(client, site)
        api_receive(client, site, spare)
        usage = api_usage(client, site, spare, {"id": task_id}, equipment_id=eid)
        ok(client.post(f"{SPARES}/usages/{usage['id']}/confirm", headers=unit.h))
        with SessionLocal() as db:
            move = db.scalars(select(SpareMovement).where(SpareMovement.usage_id == usage["id"])).one()
            assert (move.department_id, move.plant_id, move.task_id) == (unit.dept, unit.plant, task_id)
        return spare["id"], usage["id"]

    original, u1 = issue(a, source, tid)
    cid = ok(call(client, a, "/handover", **handover(c, tid)))[0]["id"]
    approve(client, c, cid)
    with SessionLocal() as db:
        child = db.get(Collaboration, cid).outcome["task_id"]
    local, u2 = issue(c, target, child)
    for u, task_id, own, other, other_task, usage in (
            (c, child, local, original, tid, u1), (a, tid, original, local, child, u2)):
        for route in ("usages", "movements"):
            items = ok(client.get(f"{SPARES}/{route}?task_id={task_id}", headers=u.access))["items"]
            assert [i["spare_id"] for i in items] == [own]
            denied(client.get(f"{SPARES}/{route}?task_id={other_task}", headers=u.access))
        denied(client.post(f"{SPARES}/usages/{usage}/confirm", headers=u.access))
        denied(client.post(SPARES + "/usages", headers=u.access, json=dict(client_id=str(uuid4()),
                          spare_id=other, task_id=task_id, quantity=1)))


def test_loan_recheck_and_monthly_import(client, pair, admin_h):
    from .test_attendance_sheet import imp, sheet
    a, c = pair
    x, y = person(c.team), person(c.team)
    day = date(local_now().year + 1, 1, 2)
    req = loan(c, a, day, kind="night")
    row = ok(call(client, a, "/loan", **req))
    cid = row["id"]
    preview, decide = f"/{cid}/preview", f"/{cid}/decide"
    leader = at(person(c.team, role_id(client, admin_h, "leader")).h, c)
    denied(call(client, c, preview, headers=leader))
    denied(call(client, c, decide, headers=leader, action="approve", status="pending"))
    assert not ok(call(client, c, headers=leader))["received"]
    assert client.post(BASE + preview, headers=c.access, json={}).status_code == 409
    assert client.post(BASE + decide, headers=c.access, json=dict(action="reject", status="pending")).status_code == 409
    first = ok(call(client, c, preview, worker_ids=[x.id]))
    action = dict(action="approve", status="pending", confirmed=True, revision=first["revision"])
    assert call(client, c, decide, worker_ids=[y.id], **action).status_code == 409
    with SessionLocal.begin() as db:
        name = db.get(Worker, x.id).name
        db.add(Attendance(worker_id=x.id, day=day, status="present", team_id=c.team, shift_kind="middle",
                          hours="16:00-19:00", code="BT", note="调班原记录", source="import", updated_by=c.user.uid))
    assert call(client, c, decide, worker_ids=[x.id], **action).status_code == 409
    latest = ok(call(client, c, preview, worker_ids=[x.id]))
    assert latest["conflicts"][0]["hours"] == "16:00-19:00"
    assert latest["conflicts"][0]["shift_kind"] == "middle"
    assert latest["conflicts"][0]["note"] == "调班原记录"
    assert "调班原记录" not in call(client, a).text
    action.update(worker_ids=[x.id], revision=latest["revision"])
    ok(call(client, c, decide, **action))
    days = [day.replace(day=i) for i in range(1, 32)]
    for value in (1, "AL"):
        data = sheet([[name, name, "SL", value]], days)
        assert imp(client, c.access, data, str(day)[:7]).status_code == 409
        with SessionLocal() as db:
            assert not att(db, x.id, days[0])
            assert att(db, x.id, day).collaboration_id == cid
    with SessionLocal.begin() as db:
        att(db, x.id, day).note = "已由其他操作更改"
    response = call(client, a, decide, action="withdraw", status="approved")
    assert response.status_code == 409 and response.json()["detail"] == "loan attendance changed, cannot restore"
    with SessionLocal.begin() as db:
        current = att(db, x.id, day)
        assert current.note == "已由其他操作更改"
        current.note = ""
    ok(call(client, a, decide, action="withdraw", status="approved"))
    with SessionLocal() as db:
        original = att(db, x.id, day)
        assert (original.status, original.team_id, original.shift_kind, original.hours, original.code, original.note,
                original.source, original.updated_by) == ("present", c.team, "middle", "16:00-19:00", "BT", "调班原记录",
                                                        "import", c.user.uid)
