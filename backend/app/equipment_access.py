"""设备、部件和资料共用同一条可见条件。共享和任务关系都不授予管理权。"""

from sqlalchemy import or_, select, true
from sqlalchemy.orm import Session

from . import permissions, task_equipment
from .models import Department, Equipment, Plant, Task, TaskWorker
from .permissions import Who


def view_plants(w: Who) -> set[int] | None:
    """可直接查看设备的厂。None 表示不按厂过滤，空集只看任务关联。"""
    scope = w.scope("equipment.view")
    if scope == "all" or (scope == "plant" and w.company_direct):
        return None
    return w.equipment_plants if scope == "plant" else set()


def visible(w: Who):
    """本人参与（含带队、历史段），或当前合并组负责的未结段。只取该段关联的设备，
    不沿移交链、单位或借调所在厂扩展。用同一个子查询处理多台设备和按 id 读取。
    """
    plants = view_plants(w)
    if plants is None:
        return true()
    conditions = []
    if plants:
        conditions.extend((Equipment.plant_id.in_(plants), Equipment.company_shared.is_(True)))
    tasks = []
    if w.worker_id is not None:
        mine = select(TaskWorker.task_id).where(TaskWorker.worker_id == w.worker_id)
        tasks.extend((Task.lead_worker_id == w.worker_id, Task.id.in_(mine)))
    if w.group:
        tasks.append(Task.team_id.in_(w.group) & Task.status.in_(("not_started", "in_progress")))
    if tasks:
        links = task_equipment.links()
        # 与 task_equipment.matches 保持一致，兼容早期只写 tasks.equipment_id 的单设备记录。
        related = (select(links.c.equipment_id).join(Task, Task.id == links.c.task_id).where(or_(*tasks))
                   .union_all(select(Task.equipment_id).where(Task.equipment_id.is_not(None), or_(*tasks))))
        conditions.append(Equipment.id.in_(related))
    return or_(*conditions) if conditions else False


def code_scope(dept: int | None):
    """按编号匹配只在本厂和公司共用设备中查，仍需另验可见和业务权限。"""
    plant = (select(Department.plant_id).where(Department.id == dept) if dept is not None
             else select(Plant.id).where(Plant.code == "concentrator"))
    return or_(Equipment.plant_id == plant.scalar_subquery(), Equipment.company_shared.is_(True))


def ids(w: Who):
    return select(Equipment.id).where(visible(w))


def stats_tasks(w: Who):
    """设备统计保留本厂全部任务。外厂设备共享不扩大任务范围，只统计本人能看的段。"""
    teams = w.visible_team_ids()
    if teams is None:
        return true()
    allowed = Task.team_id.in_(teams)
    if w.home_plant is not None:
        allowed |= Task.plant_id == w.home_plant
    if w.worker_id is not None:
        mine = select(TaskWorker.task_id).where(TaskWorker.worker_id == w.worker_id)
        allowed |= (Task.lead_worker_id == w.worker_id) | Task.id.in_(mine)
    return allowed


def hidden_ids(db: Session, w: Who, existing) -> set[int]:
    """表单只能替换返回给它的关联。未显示的旧关联不参与删除和更新。
    只算还在台账里、但本人看不见的；已经删掉的设备不算，本厂的人要能清理这种失效关联。"""
    existing = set(existing)
    if not existing or view_plants(w) is None:
        return set()
    return set(db.scalars(select(Equipment.id).where(Equipment.id.in_(existing), ~Equipment.id.in_(ids(w)))))


def require_visible(db: Session, w: Who, eid: int):
    if view_plants(w) is not None:
        permissions.require(db.scalar(ids(w).where(Equipment.id == eid)) is not None, "not your department")


def allowed(w: Who, perm: str, e: Equipment) -> bool:
    """查看之外的独立权限。空单位属于本厂，仍沿用原来按单位下载共用资料的授权。"""
    if e.department_id is not None:
        return w.dept_ok(perm, e.department_id)
    if w.scope(perm) == "all":
        return True
    if e.plant_id not in w.equipment_plants:
        return False
    return w.scope(perm) == "plant" or (perm == "equipment.docs_download" and w.has(perm))
