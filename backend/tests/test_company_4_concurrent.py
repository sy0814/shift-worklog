"""真实的两个连接，不能套共用事务的 rollback_case。"""
from datetime import date

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog, Collaboration, Department, Task, TaskHandover
from .test_account_limits import ok, role_id, site
from .test_company_4 import BASE, att, call, handover, loan, new_task, switch
from .test_plant_scope import at, person
from .test_repeat_submit import race, repeat


def test_repeat_and_competing_requests(client, admin_h):
    a, c = (site(client, admin_h, name) for name in ("mining", "market"))
    with SessionLocal() as db:
        for u in (a, c):
            u.plant = db.get(Department, u.dept).plant_id
    a.access = a.h
    c.access = at(person(c.team, role_id(client, admin_h, "dept_admin")).h, c)
    ok(switch(client, admin_h, True))

    def url(unit, path):
        return f"{BASE}/{path}?plant_id={unit.plant}"

    tid = new_task(client, a)
    row, = repeat(client, a.access, url(a, "handover"), handover(c, tid)).json()
    cid = row["id"]
    view = ok(call(client, c, f"/{cid}/preview"))
    repeat(client, c.access, url(c, f"{cid}/decide"),
           dict(action="approve", status="pending", revision=view["revision"]), conflict=409)
    with SessionLocal() as db:
        child = db.scalars(select(Task.id).where(Task.source_task_id == tid)).one()
        assert db.scalars(select(TaskHandover.to_task_id).where(TaskHandover.from_task_id == tid)).one() == child
        assert list(db.scalars(select(AuditLog.new_value).where(AuditLog.entity == "collaboration",
                    AuditLog.entity_id == str(cid), AuditLog.field == "status").order_by(AuditLog.id))) == [
                        "pending", "approved"]

    wid = person(c.team).id
    req = loan(c, a)
    day = date.fromisoformat(req["day"])
    ids = [repeat(client, a.access, url(a, "loan"), body).json()["id"] for body in (req, loan(c, a, day))]
    approvals = []
    for i in ids:
        view = ok(call(client, c, f"/{i}/preview", worker_ids=[wid]))
        approvals.append(dict(action="approve", status="pending", revision=view["revision"],
                              worker_ids=[wid], confirmed=True))
    results = race(*(lambda i=i: call(client, c, f"/{ids[i]}/decide", **approvals[i]) for i in range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    first = next(ok(r)["id"] for r in results if r.status_code == 200)
    second = next(i for i in ids if i != first)
    with SessionLocal() as db:
        assert att(db, wid, day).collaboration_id == first
        assert db.get(Collaboration, second).status == "pending"
    clash = ok(call(client, c, f"/{second}/preview", worker_ids=[wid]))["conflicts"]
    assert clash[0]["blocked"] and clash[0]["source"] == "loan"
    repeat(client, a.access, url(a, f"{first}/decide"), dict(action="withdraw", status="approved"), conflict=409)
    with SessionLocal() as db:
        assert att(db, wid, day) is None
        assert db.get(Collaboration, first).status == "withdrawn"
    ok(call(client, c, f"/{second}/decide", action="reject", status="pending"))
    ok(switch(client, admin_h, False))
