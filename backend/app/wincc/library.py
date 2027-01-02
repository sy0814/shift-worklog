"""曲线组和健康模板共用的厂内接收范围。推送只影响可见性，不授予监控权限。"""

from datetime import timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, ValidationError, model_validator
from sqlalchemy import func, select

from .. import areas, audit, permissions, plant_scope
from ..db import begin_sqlite_write
from ..models import Department, Plant, Role, User, WinccLibrary, Worker, Workshop
from ..routers.transfers import can_view
from . import scope
from .health_templates import BUILTINS, StrictModel, Template

Kind = Literal["trend", "template"]
Id = Annotated[int, Field(ge=1, le=2147483647)]
TARGETS = ("workshops", "departments", "roles", "users")


class Trend(StrictModel):
    point_ids: list[Id] = Field(min_length=1, max_length=8)
    span: Literal[3600, 28800, 86400, 604800, 2592000]


class Audience(StrictModel):
    all: bool = False
    workshops: list[Id] = Field(default_factory=list)
    departments: list[Id] = Field(default_factory=list)
    roles: list[Id] = Field(default_factory=list)
    users: list[Id] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_scope(self):
        if self.all == any(getattr(self, k) for k in TARGETS):
            raise ValueError
        return self


def invalid():
    raise HTTPException(422, "invalid library item")


def missing():
    raise HTTPException(404, "library item not found")


def check_rev(current, given):
    if current != given:
        raise HTTPException(409, "library item was changed")


def parse(model, value):
    try:
        return model.model_validate(value)
    except ValidationError:
        invalid()


def _points(db, pid, ids):
    try:
        scope.check_points(db, pid, ids)
    except HTTPException:
        invalid()


def _names(row):
    return {k: getattr(row, "name_" + k) for k in ("zh", "sr", "en")}


def people(db, w, pid, *, include_users=True):
    shops = db.scalars(select(Workshop).join(Plant, Plant.code == Workshop.plant).where(Plant.id == pid)
                       .order_by(Workshop.sort_order, Workshop.id)).all()
    depts = db.scalars(select(Department).where(Department.plant_id == pid, Department.is_active)
                       .order_by(Department.sort_order, Department.id)).all()
    shop_of = {d.id: d.workshop_id for d in depts}
    roles = db.scalars(select(Role).where((Role.plant_id.is_(None) | (Role.plant_id == pid)),
                                          Role.department_id.is_(None) | Role.department_id.in_(shop_of))
                       .order_by(Role.sort_order, Role.id)).all()
    users = []
    if include_users:
        local = plant_scope.worker_plants().subquery()
        query = (select(User, Worker).join(Worker, Worker.id == User.worker_id)
                 .join(local, local.c.id == Worker.id)
                 .where(local.c.plant == pid, User.is_active, Worker.is_active, User.role != "admin")
                 .order_by(Worker.name, User.id))
        query = plant_scope.visible_workers(db, w, areas.of(db, w.user), query)
        # WinCC 权限只看实际所属厂和角色，同厂同角色无需逐人加载排班。
        roles_by_id, allowed = {}, {}
        for user, worker in db.execute(query):
            if worker.role_id not in roles_by_id:
                roles_by_id[worker.role_id] = permissions.role_of(db, worker)
            role = roles_by_id[worker.role_id]
            if role is None:
                continue
            if role.id not in allowed:
                allowed[role.id] = can_view(permissions.who(db, user, sched=w.sched), "wincc", pid)
            if allowed[role.id]:
                users.append(dict(id=user.id, name=worker.name, department_id=worker.department_id,
                                  workshop_id=shop_of.get(worker.department_id) or worker.workshop_id, role_id=role.id))
    return dict(workshops=[dict(id=s.id, names=_names(s)) for s in shops],
                departments=[dict(id=d.id, names=_names(d), workshop_id=d.workshop_id) for d in depts],
                roles=[dict(id=r.id, names=_names(r), department_id=r.department_id) for r in roles], users=users)


def _audience(db, w, pid, value, old):
    if value is None:
        return None
    target = value.model_dump()
    added = {}
    for k in TARGETS:
        target[k] = list(dict.fromkeys(target[k]))
        added[k] = set(target[k]) - set((old or {}).get(k, []))
    if any(added.values()):
        options = people(db, w, pid, include_users=bool(added["users"]))
        if any(added[k] - {x["id"] for x in options[k]} for k in TARGETS):
            invalid()
    return target


def _receives(w, pid, audience, person):
    if audience["all"] or w.user.id in audience["users"]:
        return True
    org = audience["workshops"] or audience["departments"]
    roles = audience["roles"]
    # 用原名单是否为空决定是否限制，不能把已失效的编号过滤掉再判断。
    if not (org or roles) or pid != w.home_plant or not w.worker_id:
        return False
    dept, shop, role = person
    if org and dept not in audience["departments"] and shop not in audience["workshops"]:
        return False
    return not roles or role in roles


def _person(db, w):
    # 不用 w.dept_id，它可能是正在代管的单位。
    if not w.worker_id:
        return None, None, None
    worker = db.get(Worker, w.worker_id)
    dept = db.get(Department, worker.department_id) if worker.department_id else None
    role = permissions.role_of(db, worker)
    return worker.department_id, dept.workshop_id if dept else worker.workshop_id, role.id if role else None


def editable(row, w):
    return w.plant_ok("wincc.edit", row.plant_id) and (
        row.code is not None or row.owner_id == w.user.id or (w.is_company_admin and row.audience is not None))


def visible(db, row, w, person=None):
    if row.code:
        return editable(row, w)
    return row.owner_id == w.user.id or (row.audience is not None and (
        w.is_company_admin or _receives(w, row.plant_id, row.audience, person or _person(db, w))))


def has_push(db, w, pid):
    rows = db.execute(select(WinccLibrary.owner_id, WinccLibrary.audience).where(
        WinccLibrary.plant_id == pid, WinccLibrary.kind == "template", WinccLibrary.audience.is_not(None))).all()
    if not rows:
        return False
    person = _person(db, w)
    return any(uid == w.user.id or _receives(w, pid, a, person) for uid, a in rows)


def describe(row, w, owner=None, code=None):
    if row is None:
        edit = code != "ballmill"
        result = dict(id=None, ref="b:" + code, kind="template", builtin=True, customized=False,
                      **BUILTINS[code], content_rev=1, rev=0, mine=False, pushed=False, can_edit=edit,
                      can_delete=False, updated_at=None)
    else:
        edit = editable(row, w)
        updated = row.updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        result = dict(id=row.id, ref="b:" + row.code if row.code else f"l:{row.id}", kind=row.kind,
                      builtin=bool(row.code), customized=bool(row.code), names=row.names, data=row.data,
                      content_rev=row.content_rev, rev=row.rev, mine=row.owner_id == w.user.id,
                      pushed=row.audience is not None, can_edit=edit, can_delete=edit and not row.code,
                      updated_at=int(updated.timestamp() * 1000))
    if edit:
        result.update(audience=row.audience if row else None, owner=owner)
    return result


def items(db, w, pid, kind):
    create = w.plant_ok("wincc.edit", pid)
    rows = db.execute(select(WinccLibrary, User.full_name).join(User, User.id == WinccLibrary.owner_id)
                      .where(WinccLibrary.plant_id == pid, WinccLibrary.kind == kind)
                      .order_by(WinccLibrary.id)).all()
    out = []
    if kind == "template" and create:
        changes = {r.code: (r, name) for r, name in rows if r.code}
        for code in BUILTINS:
            row, name = changes.get(code, (None, None))
            out.append(describe(row, w, name, code))
    person = _person(db, w)
    out += [describe(r, w, name) for r, name in rows if not r.code and visible(db, r, w, person)]
    if kind == "trend":
        _points(db, pid, (i for row in out for i in row["data"]["point_ids"]))
    return dict(can_create=create, items=out)


def lock(db, pid):
    # 首次改内置模板还没有行可锁，数量上限也要在同一把锁内检查。
    begin_sqlite_write(db)
    db.scalar(select(Plant.id).where(Plant.id == pid).with_for_update())


def template(db, w, pid, ref):
    query = select(WinccLibrary).where(WinccLibrary.plant_id == pid, WinccLibrary.kind == "template")
    code = ref[2:]
    if ref.startswith("b:") and code in BUILTINS:
        if not w.plant_ok("wincc.edit", pid):
            return None
        row = db.scalar(query.where(WinccLibrary.code == code))
        if row is None:
            return dict(ref=ref, content_rev=1, **BUILTINS[code])
    elif ref.startswith("l:") and code.isascii() and code.isdecimal() and len(code) <= 10 and int(code) <= 2147483647:
        row = db.scalar(query.where(WinccLibrary.id == int(code), WinccLibrary.code.is_(None)))
        if row is None or ref != f"l:{row.id}" or not visible(db, row, w):
            return None
    else:
        return None
    return dict(ref=ref, content_rev=row.content_rev, names=row.names, data=row.data)


def _snapshot(row):
    # 未推送的原件只对创建人可见，操作记录也不能把内容带给其他管理员。
    info = dict(kind=row.kind, code=row.code, rev=row.rev, content_rev=row.content_rev, audience=row.audience)
    if row.code or row.audience is not None:
        info.update({f"name_{lang}": name for lang, name in row.names.items()}, data=row.data)
    return info


def save(db, w, pid, body, row=None, code=None):
    kind = row.kind if row else "template" if code else body.kind
    names = body.names.model_dump() if body.names else row.names
    data = body.data
    if data is None:
        data = row.data
    elif kind == "template":
        data = parse(Template, data).model_dump()
    else:
        data = parse(Trend, data).model_dump()
        data["point_ids"] = list(dict.fromkeys(data["point_ids"]))
    if kind == "trend":
        _points(db, pid, data["point_ids"])
    audience = row.audience if row else None
    if "audience" in body.model_fields_set:
        audience = _audience(db, w, pid, body.audience, audience)
    uid = w.user.id
    old = _snapshot(row) if row else None
    if row is None:
        if db.scalar(select(func.count()).select_from(WinccLibrary).where(
                WinccLibrary.plant_id == pid, WinccLibrary.kind == kind)) >= 100:
            raise HTTPException(409, "too many library items")
        row = WinccLibrary(plant_id=pid, kind=kind, code=code, owner_id=uid, rev=1, content_rev=1)
        if code and BUILTINS[code] != dict(names=names, data=data):
            row.content_rev += 1
        db.add(row)
    else:
        row.rev += 1
        if (row.names, row.data) != (names, data):
            row.content_rev += 1
    row.names, row.data, row.audience, row.updated_by = names, data, audience, uid
    db.flush()
    audit.log(db, user_id=uid, entity="wincc_library", entity_id=row.id, action="update" if old else "create",
              old=old, new=_snapshot(row), extra={"plant_id": pid})
    result = describe(row, w, db.get(User, row.owner_id).full_name)
    db.commit()
    return result


def remove(db, w, row):
    audit.log(db, user_id=w.user.id, entity="wincc_library", entity_id=row.id, action="delete",
              old=_snapshot(row), extra={"plant_id": row.plant_id})
    db.delete(row)
    db.commit()
