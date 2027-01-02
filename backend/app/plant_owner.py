"""厂部归属：单位和设备跟着上级走，业务记录只记当时的厂。"""

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

from . import equipment_codes
from .models import (
    AiReport, CameraTopology, CameraTopologyVersion, Department, Equipment, Plant, Project, Role,
    SpareMovement, Task, Team, TopologyLedger, TopologyVersion, WinccAnomaly, WinccBot, WinccOutClient,
    WinccOutPush, WinccReport, WinccScreen, WinccSource, WinccTrendGroup, Worker, Workshop,
)

_SCOPED = (TopologyLedger, TopologyVersion, CameraTopology, CameraTopologyVersion, WinccBot,
           WinccSource, WinccScreen, WinccReport, WinccOutClient, WinccOutPush, WinccTrendGroup, WinccAnomaly)


def _key(obj):
    return obj.id if obj.id is not None else obj


def _ref(obj, name):
    # 通过关系一起新建时，外键还没写入，父对象也可能还没有编号。
    added = inspect(obj).attrs[name].history.added
    if added:
        return _key(added[0]) if added[0] is not None else None
    return getattr(obj, name + "_id")


def _changed(obj, *fields):
    attrs = inspect(obj).attrs
    return any(attrs[f].history.has_changes() for f in fields)


@event.listens_for(Session, "before_flush")
def _sync_plant(session: Session, _ctx, _instances):
    shops, teams, deps = {}, {}, set()
    by_team, by_dept, shared = {}, {}, []
    pending = session.new
    moved = []
    devices = set()
    for obj in list(pending) + list(session.dirty):
        new = obj in pending
        if isinstance(obj, Workshop) and (new or _changed(obj, "plant")):
            shops[_key(obj)] = obj.plant or "concentrator"
            if not new:
                moved.append(obj.id)
        elif isinstance(obj, Department) and (new or _changed(obj, "workshop_id", "workshop", "plant_id")):
            deps.add(obj)
        elif isinstance(obj, Team) and (new or _changed(obj, "department_id", "department")):
            teams[_key(obj)] = _ref(obj, "department")
        elif isinstance(obj, Equipment) and (new or _changed(
                obj, "department_id", "department", "plant_id", "code", "company_shared", "is_active")):
            devices.add(obj)
            dept = _ref(obj, "department")
            if dept is None:
                # 无单位设备保留所属厂，旧入口未指定厂时仍归选矿厂。
                if obj.plant_id is None:
                    shared.append(obj)
            else:
                by_dept[obj] = dept
        elif isinstance(obj, (Task, Project)):
            if (new and obj.plant_id is None) or (not new and _changed(obj, "team_id", "team")):
                by_team[obj] = _ref(obj, "team")
        elif new and isinstance(obj, (SpareMovement, AiReport)) and obj.plant_id is None:
            dept = _ref(obj, "department")
            if dept is None and isinstance(obj, AiReport):
                by_team[obj] = _ref(obj, "team")
            else:
                by_dept[obj] = dept
        elif new and isinstance(obj, _SCOPED) and obj.plant_id is None and not _changed(obj, "plant_id"):
            # 旧入口未指定厂；机器人显式传空表示全公司。
            from .departments import legacy_plant
            obj.plant_id = legacy_plant(session)

    if not (devices or moved or deps or shared or by_team or by_dept):
        return

    with session.no_autoflush:
        if devices or moved or deps:
            equipment_codes.lock(session)
        if moved:
            deps.update(session.scalars(select(Department).where(Department.workshop_id.in_(moved))))

        owners = _sync_departments(session, shops, moved, deps, shared, devices)

        # 普通任务批量只查一次；同次新建或调动的班组、单位优先取内存里的值。
        missing = set(by_team.values()) - teams.keys() - {None}
        if missing:
            q = select(Team.id, Team.department_id, Department.plant_id).join(Department).where(Team.id.in_(missing))
            for team, dept, plant in session.execute(q):
                teams[team] = dept
                owners.setdefault(dept, plant)
        for obj, team in by_team.items():
            by_dept[obj] = teams.get(team)
        missing = set(by_dept.values()) - owners.keys() - {None}
        if missing:
            owners.update(session.execute(select(Department.id, Department.plant_id)
                                          .where(Department.id.in_(missing))).all())
        for obj, dept in by_dept.items():
            obj.plant_id = owners.get(dept)
        equipment_codes.validate(session, devices)


def _sync_departments(session, shops, moved, deps, shared, devices):
    # 先按本次修改算单位，再批量同步设备。旧任务、项目、流水和报告不跟着改。
    if not deps and not shared and not moved:
        return {}
    shop_ids = {d: _ref(d, "workshop") for d in deps}
    missing = set(shop_ids.values()) - shops.keys() - {None}
    if missing:
        shops.update(session.execute(select(Workshop.id, Workshop.plant).where(Workshop.id.in_(missing))).all())
    shops[None] = "concentrator"
    owners = {}
    plants = dict(session.execute(select(Plant.code, Plant.id)).all())
    changes = []
    for dep, shop in shop_ids.items():
        dep.plant_id = owners[_key(dep)] = plants[shops[shop]]
        if inspect(dep).persistent and _changed(dep, "plant_id"):
            changes.append(dep.id)
    if changes:
        for device in session.scalars(select(Equipment).where(Equipment.department_id.in_(changes))):
            if device not in devices:  # 同时调出的按新单位走，脱离单位的保留原厂
                device.plant_id = owners[device.department_id]
                devices.add(device)
    if changes or moved:
        # 整个单位或车间调厂时人员外键没有变化，直属人员、停用人员也要收回原厂角色。
        from . import api_keys
        from .departments import reset_role
        affected = Worker.department_id.in_(changes) | Worker.workshop_id.in_(moved)
        api_keys.revoke_on_move(session, select(Worker.id).where(affected))
        q = select(Worker, Role.plant_id).join(Role, Role.id == Worker.role_id).where(
            Role.plant_id.is_not(None), affected)
        for worker, plant in session.execute(q.with_for_update(of=Worker)):
            after = owners.get(worker.department_id) or plants.get(shops.get(worker.workshop_id))
            if plant != after and not _changed(worker, "role_id", "department_id", "workshop_id", "plant_id"):
                reset_role(session, worker, "plant changed", plant, after)
    for obj in shared:
        obj.plant_id = plants["concentrator"]
    return owners
