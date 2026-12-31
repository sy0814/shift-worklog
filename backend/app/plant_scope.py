"""跨厂协作需先确认。比较业务两端的厂，不以操作人的权限或当前代管身份代替。"""

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Department, Plant, Team, Worker, Workshop
from .permissions import Who


def team_plants(db: Session, teams):
    return dict(db.execute(select(Team.id, Department.plant_id).join(Department)
                           .where(Team.id.in_(teams))).all())


def worker_plants():
    return (select(Worker.id, func.coalesce(Department.plant_id, Plant.id, Worker.plant_id).label("plant"))
            .select_from(Worker).outerjoin(Department, Worker.department_id == Department.id)
            .outerjoin(Workshop, Worker.workshop_id == Workshop.id).outerjoin(Plant, Workshop.plant == Plant.code))


def multiple_plants():
    """只统计有在用单位的厂。"""
    return (select(func.count(Department.plant_id.distinct()))
            .where(Department.is_active.is_(True)).scalar_subquery() > 1)


def local_workers(dept):
    """可供办理的人员，与公司管理员查名册、旧记录带出姓名分开。"""
    plant = select(Department.plant_id).where(Department.id == dept).scalar_subquery()
    people = worker_plants().subquery()
    # 单厂保留公司直属人员原有的当班派工资格。
    return select(people.c.id).where((people.c.plant == plant) | (people.c.plant.is_(None) & ~multiple_plants()))


def require_same(db: Session, *, dept=None, plant=None, teams=(), workers=()):
    """只在新增或更换目标时调用。旧记录的阅读、结束、撤销不重新审批。"""
    owners = {plant}
    if dept is not None:
        owners.add(db.scalar(select(Department.plant_id).where(Department.id == dept)))
    targets = set(teams) - {None}
    if targets:
        owners.update(team_plants(db, targets).values())
    people = set(workers) - {None}
    if people:
        owners.update(pid for _, pid in db.execute(worker_plants().where(Worker.id.in_(people))))
    if len(owners - {None}) > 1:
        raise HTTPException(409, "cross-plant changes need the other plant's approval")


def company_people(w: Who) -> bool:
    """名单看任务、人事、出勤等公司级业务授权。成员默认的拓扑图权限不扩大人员范围。"""
    return w.company_direct or any(w.scope(k) == "all" for k in (
        "task.view", "task.create", "task.edit", "task.handover", "project.manage", "inspection.manage",
        "worker.manage", "worker.account", "worker.assign_role", "worker.schedule", "worker.avatar",
        "worker.pin", "team.manage", "attendance.edit", "overtime.edit", "schedule.team_shift", "schedule.why",
    ))
