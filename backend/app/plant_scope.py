"""跨厂协作需先确认。比较业务两端的厂，不以操作人的权限或当前代管身份代替。"""

from fastapi import HTTPException
from sqlalchemy import func, inspect, or_, select, union_all
from sqlalchemy.orm import Session

from .models import (
    AiReport, Attendance, Collaboration, Department, Equipment, Exam, ExamImportBatch, ExamQuestion, InspectionRun,
    InspectionTemplate, MaintenanceWindow, Overtime, Plant, Project, SpareCodeHistory, SpareImportBatch, SpareIssue,
    SpareMovement, SparePart, SpareUsage, Task, Team, Worker, Workshop, WorkPlan,
)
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


def visible_workers(db, who, scope, q):
    from . import areas

    if not company_people(who):
        places = [Worker.id == who.worker_id, Worker.department_id.in_(who.plant_depts)]
        if who.home_plant is not None:
            # 单厂仍保留原来可选的公司直属人员（只给姓名等原有字段）。
            places.append(Worker.department_id.is_(None) & Worker.workshop_id.is_(None) &
                          Worker.plant_id.is_(None) & ~multiple_plants())
            places += [Worker.plant_id == who.home_plant,
                       Worker.workshop_id.in_(select(Workshop.id).join(Plant, Workshop.plant == Plant.code)
                                              .where(Plant.id == who.home_plant))]
        if scope.plants or scope.workshops:
            places += [Worker.department_id.in_(areas.departments_of(db, who.user)),
                       Worker.plant_id.in_(select(Plant.id).where(Plant.code.in_(scope.plants))),
                       Worker.workshop_id.in_(scope.workshops)]
        q = q.where(or_(*places))
    return q


def enabled_departments():
    return select(Department.id).join(Plant).where(Plant.enabled)


def require_enabled(db, plants):
    ids = set(plants) - {None}
    if ids and db.scalar(select(Plant.id).where(Plant.id.in_(ids), ~Plant.enabled)) is not None:
        raise HTTPException(409, "plant is not enabled for business records")


_UNIT_RECORDS = (WorkPlan, MaintenanceWindow, SparePart, SpareCodeHistory, SpareUsage, SpareImportBatch, SpareIssue,
                 Exam, ExamQuestion, ExamImportBatch)


def _has_business(db, row):
    # 整体调厂也不能把已有业务带进准备中的厂。设备随单位改厂，走下方同一个写入检查。
    rows = []
    if isinstance(row, Department):
        teams = select(Team.id).where(Team.department_id == row.id)
        workers = select(Worker.id).where(Worker.department_id == row.id)
        templates = select(InspectionTemplate.id).where(InspectionTemplate.department_id == row.id)
        rows.extend(select(1).where(m.department_id == row.id) for m in (*_UNIT_RECORDS, SpareMovement, AiReport))
        rows.append(select(1).where(InspectionRun.template_id.in_(templates)))
    else:
        teams = [row.id]
        workers = select(Worker.id).where(Worker.team_id == row.id)
    rows.extend(select(1).where(m.team_id.in_(teams)) for m in (Task, Project, InspectionRun, AiReport))
    rows.extend(select(1).where(m.worker_id.in_(workers) | m.team_id.in_(teams)) for m in (Attendance, Overtime))
    return db.scalar(union_all(*rows).limit(1)) is not None


def check_business(db, _ctx, _instances):
    """按实际写入的记录检查，不信任当前单位头。建组织、名册和设置（含巡查模板）不受限。"""
    plants, units, teams, workers, templates = set(), set(), set(), set(), set()
    for row in [*db.new, *db.dirty, *db.deleted]:
        if isinstance(row, Collaboration):
            plants.update((row.from_plant_id, row.to_plant_id))
        elif isinstance(row, (Task, Project, Equipment, SpareMovement, AiReport)):
            plants.add(row.plant_id)
        elif isinstance(row, _UNIT_RECORDS):
            units.add(row.department_id)
        elif isinstance(row, (Attendance, Overtime)):
            workers.add(row.worker_id)
            teams.add(row.team_id)
        elif isinstance(row, InspectionRun):
            templates.add(row.template_id)
            teams.add(row.team_id)
        elif isinstance(row, (Department, Team)) and row not in db.new:
            field = "plant_id" if isinstance(row, Department) else "department_id"
            if inspect(row).attrs[field].history.has_changes():
                pid = row.plant_id if isinstance(row, Department) else db.get(Department, row.department_id).plant_id
                if not db.get(Plant, pid).enabled and _has_business(db, row):
                    plants.add(pid)
    if templates:
        units.update(db.scalars(select(InspectionTemplate.department_id).where(InspectionTemplate.id.in_(templates))))
    if units:
        plants.update(db.scalars(select(Department.plant_id).where(Department.id.in_(units))))
    if teams - {None}:
        plants.update(team_plants(db, teams).values())
    if workers - {None}:
        plants.update(p for _, p in db.execute(worker_plants().where(Worker.id.in_(workers))))
    require_enabled(db, plants)
