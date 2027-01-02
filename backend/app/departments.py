"""车间（部门）：班组之上的一层。

- 每个班组属于一个车间（teams.department_id）；排班的主班组、合并显示、交接顺序、排班检查都只在车间内算（shifts.py）。
- 员工的车间（workers.department_id）：有班组时自动等于班组的车间（下面的 before_flush 同步），没有班组的人单独设。
- 「当前车间」：页面上正在看哪个车间。请求头 X-Department 指定；按看任务范围和代管任命切换。
- 只有一个车间时，前端不显示车间，和以前完全一样。
"""

from fastapi import Depends, HTTPException, Request
from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

from . import api_keys, areas, audit, permissions
from .db import begin_sqlite_write, get_db
from .models import AreaAdmin, Department, Plant, Role, Team, User, Worker, Workshop
from .security import get_current_user


def _revoke_on_move(db: Session, w: Worker) -> None:
    # 只看本人位置的变化，单位或车间整体换厂不算。
    old = db.execute(select(Worker.department_id, Worker.workshop_id, Worker.plant_id)
                     .where(Worker.id == w.id).with_for_update()).one()
    before = permissions.plant_of(db, *old)
    after = permissions.plant_of(db, w.department_id, w.workshop_id, w.plant_id)
    if before == after:
        return
    # 令牌不能带到新厂，调入、调离公司直属以及停用期间调动也算。
    api_keys.revoke_on_move(db, [w.id])
    if not w.is_active or before is None or after is None:
        return
    shops = select(Workshop.id).join(Plant, Plant.code == Workshop.plant).where(Plant.id == before)
    rows = select(AreaAdmin).join(User).where(User.worker_id == w.id,
        (AreaAdmin.plant_id == before) | AreaAdmin.workshop_id.in_(shops)).with_for_update()
    for row in db.scalars(rows):
        audit.log(db, user_id=None, action="delete", entity="area_admin", entity_id=row.id,
                  old={"user_id": row.user_id, "plant_id": row.plant_id, "workshop_id": row.workshop_id},
                  extra={"reason": "plant changed", "from": before, "to": after, "worker_id": w.id})
        db.delete(row)


def reset_role(db: Session, worker: Worker, reason: str, before: int, after: int | None) -> None:
    audit.log(db, user_id=None, action="update", entity="worker", entity_id=worker.id,
              field="role_id", old=worker.role_id, new=None,
              extra={"reason": reason, "from": before, "to": after})
    worker.role_id = None


@event.listens_for(Session, "before_flush")
def _sync_worker_department(session: Session, _ctx, _instances) -> None:
    """车间跟着班组走。调出车间后不再保留原车间的专用角色。"""
    for obj in list(session.new) + list(session.dirty):
        if not isinstance(obj, Worker):
            continue
        if obj.team_id is not None:
            team = session.get(Team, obj.team_id)
            if team is not None and obj.department_id != team.department_id:
                obj.department_id = team.department_id
        if obj.department_id is not None and (obj.plant_id is not None or obj.workshop_id is not None):
            obj.plant_id = obj.workshop_id = None
        # 也包括无班组员工直接调车间、整个班组换车间时已写入的新值。
        state = inspect(obj)
        if not state.persistent or not any(state.attrs[k].history.has_changes()
                                           for k in ("department_id", "workshop_id", "plant_id")):
            continue
        begin_sqlite_write(session)
        _revoke_on_move(session, obj)
        # 排班读取名册后可能有人分配了角色。只刷新未显式修改的角色，保留同次调入时指定的新角色。
        if not state.attrs.role_id.history.has_changes():
            session.refresh(obj, ["role_id"], with_for_update=True)
        if obj.role_id is None:
            continue
        dept, plant = session.execute(select(Role.department_id, Role.plant_id)
                                      .where(Role.id == obj.role_id).with_for_update(read=True)).one()
        if dept is not None and dept != obj.department_id:
            reset_role(session, obj, "department changed", dept, obj.department_id)
        if plant is not None:
            after = permissions.plant_of(session, obj.department_id, obj.workshop_id, obj.plant_id)
            if plant != after:
                reset_role(session, obj, "plant changed", plant, after)


def all_departments(db: Session, active_only: bool = False) -> list[Department]:
    q = select(Department).order_by(Department.sort_order, Department.id)
    if active_only:
        q = q.where(Department.is_active.is_(True))
    return list(db.scalars(q))


def default_id(db: Session) -> int | None:
    d = all_departments(db, active_only=True) or all_departments(db)
    return d[0].id if d else None


def team_ids(db: Session, dept_id: int | None) -> set[int]:
    if dept_id is None:
        return set()
    return set(db.scalars(select(Team.id).where(Team.department_id == dept_id)))


def list_teams(db: Session, who: permissions.Who, dept: int | None) -> set[int]:
    """跨单位看任务时，列表默认只看当前单位。"""
    visible = who.visible_team_ids()
    if visible is None:
        return team_ids(db, dept)
    if who.scope("task.view") == "plant":
        return visible & team_ids(db, dept)
    return visible


def dept_of_team(db: Session, team_id: int | None) -> int | None:
    return db.scalar(select(Team.department_id).where(Team.id == team_id)) if team_id else None


def dept_of_user(db: Session, user: User) -> int | None:
    """账号自己的车间：名册里的车间；没有就按账号的班组。系统管理员为 None。"""
    if user.role == "admin":
        return None
    if user.worker_id:
        d = db.scalar(select(Worker.department_id).where(Worker.id == user.worker_id))
        if d is not None:
            return d
    return dept_of_team(db, user.team_id)


def _can_switch(user: User, perms: dict) -> bool:
    return user.is_company_admin or perms.get("task.view") == "all"


def can_switch(db: Session, user: User) -> bool:
    """能不能在各车间之间切换：公司业务管理，或者「看任务」范围是全部的角色。"""
    if user.role == "admin":
        return user.is_company_admin
    worker = db.get(Worker, user.worker_id) if user.worker_id else None
    role = permissions.role_of(db, worker)
    return _can_switch(user, (role.permissions or {}) if role else {})


def _plant_depts(db: Session, worker: Worker | None, perms: dict) -> set[int]:
    # 默认的设备查看不参与选择当前单位，沿用 2A 的切换和回退规则。
    if not worker or not (permissions.elevated_plant(perms) - permissions.NO_DEPT):
        return set()
    plant = permissions.plant_of(db, worker.department_id, worker.workshop_id, worker.plant_id)
    if plant is None:
        return set()
    return set(db.scalars(select(Department.id).where(Department.plant_id == plant)))


def switchable(db: Session, user: User, *, who: permissions.Who | None = None,
               managed: set[int] | None = None) -> set[int]:
    """本人能切换的单位，另有全公司权限的看 can_switch。"""
    if managed is None:
        managed = areas.departments_of(db, user)
    if who is not None:
        if (who.own_perms or who.perms).get("task.view") == "plant":
            return managed | who.plant_depts
    elif user.worker_id and user.role != "admin":
        worker = db.get(Worker, user.worker_id)
        role = permissions.role_of(db, worker)
        if role and role.permissions.get("task.view") == "plant":
            return managed | _plant_depts(db, worker, role.permissions)
    return managed


def sees(who: permissions.Who, dept_id: int | None, team_id: int | None = None) -> bool:
    """厂内支援只增加当前合并组里的班组。跨厂借调不开放用人厂的班组资料。"""
    return (who.dept_ok("task.view", dept_id) or (dept_id is not None and dept_id == who.dept_id)
            or (team_id is not None and team_id in (who.group or ())
                and (not who.on_loan or dept_id in who.plant_depts)))


def require_team_visible(db: Session, user: User, team_id: int) -> None:
    permissions.require(sees(permissions.who(db, user), dept_of_team(db, team_id), team_id), "not your department")


def require_active(db: Session, dept_id: int) -> None:
    if not db.get(Department, dept_id).is_active:
        raise HTTPException(409, "department inactive")


def current(db: Session, user: User, header: str | None, *, require_view: bool = False) -> int | None:
    """当前车间：能切换的人按请求头，否则是自己的车间；都没有就用第一个车间。"""
    worker, perms = None, {}
    if user.role != "admin" and user.worker_id and (header or not user.team_id):
        # 和原来查归属合并，直属人员没有请求头时也能选到本厂。
        worker, perms = db.execute(select(Worker, Role.permissions).outerjoin(Role,
            (Role.id == Worker.role_id) | (Worker.role_id.is_(None) & (Role.code == "member")))
            .where(Worker.id == user.worker_id)).one()
        perms = perms or {}
        own = worker.department_id or dept_of_team(db, user.team_id)
    else:
        own = dept_of_user(db, user)
    home = _plant_depts(db, worker, perms)
    view = perms.get("task.view")
    managed = None
    if header:
        try:
            want = int(header)
        except ValueError:
            want = None
        if want is not None and db.get(Department, want) is not None:
            if _can_switch(user, perms) or (view == "plant" and want in home):
                return want
            managed = areas.departments_of(db, user)
            if want in managed:
                return want
    if own is None and home:
        if view not in ("plant", "all"):
            home &= managed if managed is not None else areas.departments_of(db, user)
        own = db.scalar(select(Department.id).where(Department.id.in_(home), Department.is_active.is_(True))
                        .order_by(Department.sort_order, Department.id).limit(1))
    if require_view and own is None and view == "plant":
        raise HTTPException(403, "not your department")
    return own if own is not None else default_id(db)


def get_dept(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> int | None:
    """FastAPI 依赖：当前车间 id。"""
    return _request_dept(request, db, user, False)


def target_plant(plant_id: int | None = None, db: Session = Depends(get_db), dept: int | None = Depends(get_dept)) -> int:
    """改本厂设置用，返回要改的厂。页面带上它显示的是哪个厂：打开后单位换了厂就不保存，免得改到另一个厂。"""
    from .app_settings import plant_for
    current_id = plant_for(db, dept)
    if plant_id is not None and plant_id != current_id:
        raise HTTPException(409, "record changed by others")
    return current_id


def single_plant(db: Session) -> int | None:
    """兼容旧页面只限选矿厂。别厂即便只有直属人员或已经停用的单位，也不能混用。"""
    from .app_settings import plant_for
    plant = plant_for(db, None)
    other = select(Plant.id).where(Plant.enabled, Plant.id != plant).union_all(
        select(Department.id).where(Department.plant_id != plant),
        select(Worker.id).outerjoin(Workshop, Workshop.id == Worker.workshop_id)
        .where((Worker.plant_id != plant) | (Workshop.plant != "concentrator")))
    return plant if db.scalar(other.limit(1)) is None else None


def legacy_plant(db: Session) -> int:
    plant = single_plant(db)
    if plant is None:
        raise HTTPException(409, "choose a plant and reload the page")
    return plant


def page_plant(db: Session, w: permissions.Who, plant_id: int | None, *, write=False) -> int:
    """单厂不依赖单位头。多厂带单位时必须一致，不能用失效的单位退回第一个。"""
    only = single_plant(db)
    if only is not None:
        if plant_id is not None and plant_id != only:
            raise HTTPException(409, "record changed by others")
        return only
    header = getattr(w.user, "acting_header", None)
    if plant_id is None and (write or (not header and w.home_plant is None)):
        raise HTTPException(409, "choose a plant and reload the page")
    if header:
        if w.is_ops and not w.is_company_admin:  # WinCC 运维按厂核对单位，不授予业务切换权
            if not (header.isascii() and header.isdecimal() and len(header) <= 18 and db.get(Department, int(header))):
                raise HTTPException(409, "record changed by others")
            return target_plant(plant_id, db, int(header))
        dept = current(db, w.user, header)
        if not dept or str(dept) != header or not (w.dept_ok("task.view", dept) or dept == w.dept_id):
            raise HTTPException(409, "record changed by others")
        return target_plant(plant_id, db, dept)
    if plant_id is None:
        return w.home_plant
    if db.get(Plant, plant_id) is None:
        raise HTTPException(404, "plant not found")
    return plant_id


def get_view_dept(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> int | None:
    """只按当前单位查询的页面，不能给无厂的人读默认单位。"""
    return _request_dept(request, db, user, True)


def _request_dept(request, db, user, require_view):
    header = request.headers.get("X-Department")
    dept = current(db, user, header, require_view=require_view)
    if request.headers.get("X-Pinned-Department") == "1":
        target = db.get(Department, dept) if dept is not None else None
        if not target or not target.is_active or str(dept) != header:
            from . import plant_scope
            if header and header.isascii() and header.isdecimal() and len(header) <= 18:
                pinned = db.get(Department, int(header))
                if pinned and pinned.is_active:
                    plant_scope.require_same(db, dept=dept, plant=pinned.plant_id)
            raise HTTPException(409, "draft department unavailable")
    return dept
