"""任务查询、权限、可分配人员和响应数据。"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Sequence

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from . import plant_scope
from . import app_settings, departments, permissions, planning_service, project_service, roster
from .config import get_settings
from .db import begin_sqlite_write
from .models import Attachment, InspectionTemplate, Task, TaskHandover, TaskWorker, User, Worker, utcnow
from .schemas import (AttachmentOut, EquipmentBrief, HandoverInfo, ProjectBrief, TaskDeviceOut, TaskOut, TaskShift,
                      Trilingual, WorkerOut)
from .security import file_token
from .shifts import ORDER, RECORDING_GRACE_HOURS, Schedule


LANGS = ("zh", "sr", "en")
TERMINAL = {"handed_over", "discarded"}
OPEN = ("not_started", "in_progress")


def to_utc(d: datetime | None) -> datetime | None:
    """无时区的输入按工厂时区理解，统一转成 UTC。"""
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=get_settings().tz)
    return d.astimezone(timezone.utc)


def names(db: Session) -> dict[int, str]:
    return dict(db.execute(select(User.id, User.full_name)).all())


def att_out(a: Attachment, names: dict[int, str], can_delete: bool = False) -> AttachmentOut:
    t = file_token(a.id)
    base = f"/api/files/{a.id}"
    return AttachmentOut(
        id=a.id, client_id=a.client_id, filename=a.filename, width=a.width, height=a.height,
        taken_at=a.taken_at, taken_at_source=a.taken_at_source, uploaded_by=a.uploaded_by,
        uploaded_by_name=names.get(a.uploaded_by, ""), uploaded_at=a.uploaded_at,
        url_thumb=f"{base}/thumb?t={t}", url_view=f"{base}/view?t={t}",
        url_original=f"{base}/original?t={t}", can_delete=can_delete,
    )


def editable_team_ids(db: Session, user: User) -> set[int] | None:
    """本班组 + 合并显示的班组。None = 管理员（全部）。"""
    if user.is_company_admin:
        return None
    team_id = permissions.who(db, user).group
    return set(team_id or set())


def task_perms(w: "permissions.Who | None", task: Task) -> dict[str, bool]:
    """当前用户对这条任务能做什么（按角色权限）。已完成的任务要有「改已完成的任务」权限；已移交 / 已废弃的不能再改
    （校对译文除外）。"""
    keys = ("edit", "status", "handover", "discard", "photo", "correct", "log", "project")
    if w is None:
        return dict.fromkeys(keys, False)
    live = task.status not in TERMINAL
    open_ = task.status in OPEN
    done_ok = task.status != "done" or w.task_ok("task.edit_done", task)
    return {
        "edit": live and done_ok and w.task_ok("task.edit", task),
        "status": live and done_ok and w.task_ok("task.status", task),
        # 不可移交的任务、不可移交的项目的子项目不能移交
        "handover": open_ and w.task_ok("task.handover", task) and can_transfer(task),
        "discard": open_ and w.task_ok("task.discard", task),
        "photo": live and done_ok and w.task_ok("photo.upload", task),
        "correct": done_ok and w.task_ok("translation.correct", task),
        # 班次日志：能开始 / 完成或修改这条任务的人
        "log": live and done_ok and (w.task_ok("task.status", task) or w.task_ok("task.edit", task)),
    }


def chain_task_ids(db: Session, task: Task, *, ancestors=False) -> list[int]:
    """移交链在本厂的连续各段。跨厂只交接任务，历史、人员工时和用料不随链放开。"""
    ids = [task.id]
    parent_id = task.source_task_id
    same = Task.collaboration_id == task.collaboration_id
    while parent_id is not None and parent_id not in ids:
        row = db.execute(select(Task.id, Task.source_task_id).where(Task.id == parent_id, same)).first()
        if not row:
            break
        ids.append(parent_id)
        parent_id = row.source_task_id
    if ancestors:
        return ids
    ids.reverse()
    while True:
        child_id = db.scalar(select(Task.id).join(TaskHandover, Task.id == TaskHandover.to_task_id)
                             .where(TaskHandover.from_task_id == ids[-1], same))
        if child_id is None or child_id in ids:
            break
        ids.append(child_id)
    return ids


def is_booked(task: Task) -> bool:
    """预订的普通任务（还没开工、有计划时间；项目子项目的 visible_from 是项目计划开始，不算）。"""
    return task.status == "not_started" and task.visible_from is not None and task.project_id is None


def can_transfer(task: Task) -> bool:
    """任务自己可移交，并且（是项目子项目时）项目也可移交。"""
    return bool(task.transferable) and not (task.project_id and task.project and not task.project.transferable)


def photo_delete_ok(w: "permissions.Who | None", task: Task, a: Attachment) -> bool:
    if w is None or task.status in TERMINAL:
        return False
    if task.status == "done" and not w.task_ok("task.edit_done", task):
        return False
    s = w.scope("photo.delete")
    if s == "self":
        return a.uploaded_by == w.user.id
    return w.task_ok("photo.delete", task)


def aware(d: datetime) -> datetime:
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def is_paused(task: Task) -> bool:
    return task.status == "in_progress" and task.end_at is not None


def segment_end(sched, task: Task, now: datetime) -> datetime:
    """默认结束时间：暂停时间，或现在与下班时间中较早的一个。"""
    if is_paused(task):
        return aware(task.end_at)
    shift_end = to_utc(sched.for_team(task.team_id).shift_window(task.shift_date, task.shift_kind)[1])
    if task.start_at is not None and aware(task.start_at) >= shift_end:
        return now
    return min(now, shift_end)


def continuation_teams(w: "permissions.Who | None", sched: Schedule) -> list[int]:
    if w is None or w.scope("task.create") not in ("dept", "plant", "all"):
        return []
    return [team.id for team in sched.teams if w.team_ok("task.create", team.id)]


def continuation_slot(db: Session, sched: Schedule, w: "permissions.Who", local: datetime):
    """按录任务的归属规则找接续班次，同时返回录入人此刻是否在岗。"""
    worker = db.get(Worker, w.worker_id) if w.worker_id else None
    team = sched.team(w.user.team_id) if w.user.team_id is not None else None
    slot = roster.entry_slot(db, sched, worker, team, local)
    current = roster.current(db, sched, worker, local) if worker is not None else None
    return slot, current is not None


def can_continue(w: "permissions.Who | None", task: Task, team_id: int | None, on_duty: bool) -> bool:
    if task.status != "in_progress" or w is None:
        return False
    perms = task_perms(w, task)
    return perms["status"] or perms["edit"] or (on_duty and w.team_ok("task.create", team_id) and visible(w, task))


def can_assign_round(w: "permissions.Who | None", task: Task, edge: TaskHandover | None) -> bool:
    return bool(w and task.created_by == w.user.id and task.status == "not_started"
                and edge and edge.kind == "continue")


def round_numbers(incoming: dict, outgoing: dict, ids) -> dict[int, int]:
    rounds = {}
    for tid in ids:
        cur = tid
        n = 1
        while (edge := incoming.get(cur)) is not None and edge.kind == "continue":
            n += 1
            cur = edge.from_task_id
        if n > 1 or ((edge := outgoing.get(tid)) is not None and edge.kind == "continue"):
            rounds[tid] = n
    return rounds


def segment_hours(task: Task) -> float | None:
    if task.start_at is not None and task.end_at is not None:
        return (aware(task.end_at) - aware(task.start_at)).total_seconds() / 3600
    return None


@dataclass
class OutCtx:
    """把一批任务转成 TaskOut 时需要的附加数据（一次查询，避免逐条查）。"""

    names: dict[int, str]
    ho_from: dict[int, TaskHandover]  # from_task_id → 移交记录
    ho_to: dict[int, TaskHandover]  # to_task_id → 移交记录
    thresholds: dict[int, dict]
    now: datetime
    inspections: dict[int, str]  # 巡查项 id → 名称
    who: "permissions.Who | None"  # 当前用户的权限
    projects: dict  # 项目 id → ProjectBrief
    devices: dict[int, list]  # 任务 id → [TaskEquipment]（按顺序）
    equipment: dict  # 设备 id → EquipmentBrief
    received: dict  # 按协作单单独授权的设备，不能由同批其他任务带出
    parts: dict
    loans: set[tuple[int, int]]
    rounds: dict[int, int]
    sched: Schedule | None
    takeovers: dict[int, project_service.HandoverTarget]
    continue_slot: tuple[int | None, bool]
    continue_targets: dict[int, list[int]]
    current_shifts: dict[int, TaskShift]  # 任务 id → 不可移交的任务现在显示的班次
    log_counts: dict = None  # 任务 id → 整条移交链上的班次日志条数
    taken_over: set = None  # 移交过来、前面的段已经开始干过的「未开始」段（显示为进行中）


def project_briefs(db: Session, tasks: list[Task]) -> dict:
    from .models import Project

    ids = {t.project_id for t in tasks if t.project_id}
    if not ids:
        return {}
    projects = {p.id: p for p in db.scalars(select(Project).where(Project.id.in_(ids)))}
    # 共用批量查出的项目，避免 can_transfer 逐条加载。
    for t in tasks:
        if t.project_id:
            set_committed_value(t, "project", projects.get(t.project_id))
    prog = project_service.progress(db, list(ids))
    return {p.id: ProjectBrief(id=p.id, name=Trilingual(zh=p.name_zh, sr=p.name_sr, en=p.name_en),
                               source_lang=p.source_lang, transferable=p.transferable,
                               done=prog[p.id].done + prog[p.id].discarded, total=prog[p.id].total)
            for p in projects.values()}


def equipment_briefs(db: Session, ids: set[int], who) -> dict:
    from . import equipment_access
    from .models import Equipment

    if not ids:
        return {}
    return {e.id: EquipmentBrief(id=e.id, code=e.code, name=Trilingual(zh=e.name_zh, sr=e.name_sr, en=e.name_en),
                                 source_lang=e.source_lang)
            for e in db.scalars(select(Equipment).where(Equipment.id.in_(ids), equipment_access.visible(who) if who else True))}


def log_counts(db: Session, tasks: list[Task]) -> dict[int, int]:
    """每条任务整条移交链（自己 + 移交前的各条）上的班次日志条数（卡片上的「📝 N」，接班的人能看出上一班写了日志）。
    往上找祖先是一层一层批量查，日志按任务一次分组计数，不会每条任务查一次。"""
    from .models import TaskLog

    parent = {t.id: t.source_task_id for t in tasks}
    tickets = {t.id: t.collaboration_id for t in tasks}
    todo = {p for p in parent.values() if p and p not in parent}
    while todo:
        rows = db.execute(select(Task.id, Task.source_task_id, Task.collaboration_id).where(Task.id.in_(todo))).all()
        parent.update({i: s for i, s, _ in rows})
        tickets.update({i: c for i, _, c in rows})
        todo = {s for _, s, _ in rows if s and s not in parent}
    cnt = dict(db.execute(select(TaskLog.task_id, func.count()).where(
        TaskLog.task_id.in_(list(parent)), TaskLog.deleted_at.is_(None)).group_by(TaskLog.task_id)).all()) if parent else {}
    out = {}
    for t in tasks:
        n, cur, seen = 0, t.id, set()
        while cur and cur not in seen and tickets.get(cur) == t.collaboration_id:
            seen.add(cur)
            n += cnt.get(cur, 0)
            cur = parent.get(cur)
        out[t.id] = n
    return out


def taken_over_ids(db: Session, tasks: list[Task], incoming: dict[int, TaskHandover]) -> set[int]:
    """移交过来、还没人点开始的段里，整条链前面已经有段开始干过的（用户 2026-12-15：
    已经开始的活移交过来照样算「进行中」，开始时间等接手的人点「开始」或完成时再选）。
    状态在库里仍是未开始：忙碌、自动移交、工时都不变。"""
    todo = {t.id: incoming[t.id].from_task_id for t in tasks
            if t.status == "not_started" and t.id in incoming}
    out: set[int] = set()
    seen: set[int] = set()
    while todo:  # 一层一层往前找，链一般只有几段
        srcs = set(todo.values()) - seen
        seen |= srcs
        rows = db.execute(select(Task.id, Task.start_at).where(Task.id.in_(srcs))).all() if srcs else []
        started = {i for i, s in rows if s is not None}
        prev = dict(db.execute(select(TaskHandover.to_task_id, TaskHandover.from_task_id)
                               .where(TaskHandover.to_task_id.in_(srcs - started))).all()) if srcs - started else {}
        nxt = {}
        for tid, src in todo.items():
            if src in started:
                out.add(tid)
            elif src in prev and prev[src] not in seen:
                nxt[tid] = prev[src]
        todo = nxt
    return out


def stays_with_team(task: Task, now: datetime) -> bool:
    """没做完、不可移交、已经到了待办里的任务：一直留在原班组。"""
    return (task.status in OPEN and not can_transfer(task) and not planning_service.waiting(task.work_plan, now)
            and (task.visible_from is None or aware(task.visible_from) <= now))


Slot = tuple[date, str]


def slot_order(slot: Slot) -> tuple[date, int]:
    return slot[0], ORDER.index(slot[1])


def carried_over(task: Task, current: Slot, now: datetime) -> bool:
    """留到后面班次的不可移交任务，当前班和未来班仍按原归属处理。"""
    return (slot_order((task.shift_date, task.shift_kind)) < slot_order(current)
            and stays_with_team(task, now))


def _team_slot(sched: Schedule, team_id: int, current: Slot, now: datetime, *,
               start_floor: Slot | None = None) -> Slot | None:
    """开工时只往回找到原归属。显示和派人只回看补录期，过了就找下一班。"""
    team = sched.team(team_id)
    if team is None:
        return None
    sched = sched.for_dept(team.dept)
    if sched.is_on(team, *current):
        return current
    cutoff = (to_utc(sched.shift_window(*start_floor)[1]) if start_floor
              else now - timedelta(hours=RECORDING_GRACE_HOURS))
    slot = sched.prev_shift(*current)
    while to_utc(sched.shift_window(*slot)[1]) >= cutoff:
        if sched.is_on(team, *slot):
            return slot
        slot = sched.prev_shift(*slot)
    if start_floor:
        return None
    try:
        return sched.next_shift_of_team(team, *current)
    except ValueError:  # 不固定班组没有下一班
        return None


def effective_shifts(tasks: Sequence[Task], sched: Schedule, now: datetime, *,
                     display: bool = False) -> dict[int, Slot]:
    """只返回和归属不同的有效班次。派人和人员状态只看未开始，显示还包括进行中。"""
    local = project_service.to_local(now)
    slots: dict[int, Slot | None] = {}
    out = {}
    for t in tasks:
        if not display and t.status != "not_started":
            continue
        original = (t.shift_date, t.shift_kind)
        current = sched.for_team(t.team_id).shift_at(local)
        if not carried_over(t, current, now):
            continue
        if t.team_id not in slots:
            slots[t.team_id] = _team_slot(sched, t.team_id, current, now)
        slot = slots[t.team_id]
        if slot and slot_order(slot) > slot_order(original):
            out[t.id] = slot
    return out


def assignment_slot(task: Task, sched: Schedule, now: datetime) -> Slot:
    return effective_shifts([task], sched, now).get(task.id, (task.shift_date, task.shift_kind))


def start_slot(task: Task, sched: Schedule, at: datetime) -> Slot:
    """首次开工或直接完成，按实际时间回溯，最多回到原归属。"""
    original = (task.shift_date, task.shift_kind)
    current = sched.for_team(task.team_id).shift_at(project_service.to_local(at))
    if slot_order(current) <= slot_order(original):
        return original
    return _team_slot(sched, task.team_id, current, at, start_floor=original) or original


def make_ctx(db: Session, tasks: list[Task], user: User | None = None,
             *, who: "permissions.Who | None" = None, sched: Schedule | None = None, now: datetime | None = None) -> OutCtx:
    ids = [t.id for t in tasks]
    hos = db.scalars(select(TaskHandover).where(
        or_(TaskHandover.from_task_id.in_(ids), TaskHandover.to_task_id.in_(ids)))).all() if ids else []
    incoming = {h.to_task_id: h for h in hos}
    outgoing = {h.from_task_id: h for h in hos}
    parents = {h.from_task_id for h in incoming.values() if h.kind == "continue"} - set(ids)
    if parents:
        ancestors = select(TaskHandover.from_task_id, TaskHandover.to_task_id).where(
            TaskHandover.to_task_id.in_(parents), TaskHandover.kind == "continue",
        ).cte(recursive=True)
        ancestors = ancestors.union(select(TaskHandover.from_task_id, TaskHandover.to_task_id)
                                    .join(ancestors, TaskHandover.to_task_id == ancestors.c.from_task_id)
                                    .where(TaskHandover.kind == "continue"))
        incoming.update({h.to_task_id: h for h in db.scalars(
            select(TaskHandover).join(ancestors, TaskHandover.to_task_id == ancestors.c.to_task_id)
        )})
    cfg = app_settings.thresholds(db)
    insp_ids = {t.inspection_id for t in tasks if t.inspection_id}
    inspections = dict(db.execute(select(InspectionTemplate.id, InspectionTemplate.name)
                                  .where(InspectionTemplate.id.in_(insp_ids))).all()) if insp_ids else {}
    from .equipment_parts import briefs

    if who is None and user is not None:
        who = permissions.who(db, user, sched=sched)
    from .schedule_service import load_schedule, local_now

    now = now or utcnow()
    projects = project_briefs(db, tasks)
    active = any(t.status == "in_progress" for t in tasks)
    staying = any(stays_with_team(t, now) for t in tasks)
    if sched is None and (active or staying or any(project_service.handover_candidate(t, now) for t in tasks)):
        sched = (who and who.sched) or load_schedule(db)
    current = effective_shifts(tasks, sched, now, display=True) if staying else {}
    takeovers = {}
    if sched:
        for task in tasks:
            target = project_service.handover_target(task, sched, now)
            if target:
                takeovers[task.id] = target
    slot, on_duty = continuation_slot(db, sched, who, local_now()) if active and who else ((None, None, None), False)
    from . import task_equipment

    devices = task_equipment.rows(db, tasks)
    equipment = equipment_briefs(db, {r.equipment_id for rs in devices.values() for r in rs}, who)
    received = {}
    cids = {t.collaboration_id for t in tasks if t.collaboration_id}
    if who and cids:
        from . import equipment_access
        from .models import CollaborationEquipment

        grants = db.execute(equipment_access.handed_over(who).where(CollaborationEquipment.collaboration_id.in_(cids)))
        extra = list(grants)
        granted = equipment | equipment_briefs(db, {eid for _, eid in extra} - equipment.keys(), None)
        for cid, eid in extra:
            if eid in granted:
                received.setdefault(cid, {})[eid] = granted[eid]
    targets = {}
    if active:
        allowed = continuation_teams(who, sched)
        owners = plant_scope.team_plants(db, allowed)
        for tid in allowed:
            targets.setdefault(owners[tid], []).append(tid)
    return OutCtx(
        devices=devices,
        loans=set(db.execute(select(TaskWorker.task_id, TaskWorker.worker_id).where(
            TaskWorker.task_id.in_(ids), TaskWorker.loan_id.is_not(None)))) if ids else set(),
        rounds=round_numbers(incoming, outgoing, ids),
        sched=sched,
        takeovers=takeovers,
        current_shifts={tid: TaskShift(shift_date=d, shift_kind=k) for tid, (d, k) in current.items()},
        continue_slot=(slot[0], on_duty),
        continue_targets=targets,
        inspections=inspections,
        who=who,
        projects=projects,
        parts=briefs(db, {r.equipment_part_id for rs in devices.values() for r in rs if r.equipment_part_id}),
        equipment=equipment, received=received,
        log_counts=log_counts(db, tasks),
        taken_over=taken_over_ids(db, tasks, {h.to_task_id: h for h in hos}),
        names=names(db),
        ho_from={h.from_task_id: h for h in hos},
        ho_to={h.to_task_id: h for h in hos},
        thresholds=cfg,
        now=now,
    )


def visible_now(now: datetime | None = None):
    """还没到显示时间的预订和计划子项目不显示（待办、人员状态忙碌）。"""
    now = now or utcnow()
    return or_(Task.visible_from.is_(None), Task.visible_from <= now) & planning_service.visible_clause(now)


def worker_tasks(db: Session, ids: set[int], sched: Schedule, now: datetime, *,
                 since: date | None = None, exclude_task_id: int | None = None) -> dict[int, list[tuple[Task, Slot]]]:
    """按人批量取未完成的任务和班次。历史待办可能仍算在今天，应用有效班次后才能按日过滤。"""
    if not ids:
        return {}
    query = select(Task).options(selectinload(Task.workers), selectinload(Task.project)).where(
        Task.status.in_(OPEN), visible_now(),
        or_(Task.lead_worker_id.in_(ids), Task.workers.any(Worker.id.in_(ids))))
    if since is not None:
        query = query.where(or_(Task.shift_date >= since, Task.status == "not_started"))
    if exclude_task_id is not None:
        query = query.where(Task.id != exclude_task_id)
    rows = db.scalars(query).all()
    shifts = effective_shifts(rows, sched, now)
    out: dict[int, list[tuple[Task, Slot]]] = {}
    for t in rows:
        slot = shifts.get(t.id, (t.shift_date, t.shift_kind))
        if since is not None and slot[0] < since:
            continue
        people = {w.id for w in t.workers}
        if t.lead_worker_id is not None:
            people.add(t.lead_worker_id)
        for wid in people & ids:
            out.setdefault(wid, []).append((t, slot))
    return out


def overdue_clause(db: Session, now: datetime):
    """SQL 条件：未完成且达到时长、移交次数或计划开工警示。"""
    cfg = app_settings.thresholds(db)
    if not cfg:
        return planning_service.overdue_clause(now, **app_settings.DEFAULTS)
    unspecified = or_(Task.plant_id.is_(None), Task.plant_id.not_in(cfg))
    return or_(unspecified & planning_service.overdue_clause(now, **app_settings.DEFAULTS),
               *((Task.plant_id == pid) & planning_service.overdue_clause(now, **values)
                 for pid, values in cfg.items()))


def ho_info(h: TaskHandover | None, incoming: bool, names: dict[int, str]) -> HandoverInfo | None:
    if h is None:
        return None
    return HandoverInfo(
        kind=h.kind,
        team_id=h.from_team_id if incoming else h.to_team_id,
        task_id=h.from_task_id if incoming else h.to_task_id,
        default_team_id=h.default_team_id, note=h.note, note_lang=h.note_lang,
        by_name=names.get(h.by_user_id, ""), at=h.at,
    )


def _first_device(row, ctx: OutCtx) -> dict:
    if row is None:
        return {}
    return {"equipment_part_id": row.equipment_part_id, "equipment_part": ctx.parts.get(row.equipment_part_id),
            "fault_category": row.fault_category, "classify_source": row.classify_source}


def require_detail(db: Session, task: Task, w, now: datetime) -> Schedule | None:
    """看任务详情（各段、修改记录、班次日志、用料）：平时能看的人 + 正要接班的班组。只用在只读接口上。"""
    if visible(w, task):
        return None
    from .schedule_service import load_schedule

    sched = (w.sched or load_schedule(db)) if project_service.handover_candidate(task, now) else None
    target = project_service.handover_target(task, sched, now) if sched else None
    permissions.require(target and w.team_ok("task.view", target.team_id), "not your team's task")
    return sched


def can_takeover(w, target: project_service.HandoverTarget | None) -> bool:
    return bool(target and target.phase == "ready" and w and w.team_ok("task.status", target.team_id))


def task_out(task: Task, user: User, ctx: OutCtx) -> TaskOut:
    names = ctx.names
    perms = task_perms(ctx.who, task)
    target = ctx.takeovers.get(task.id)
    perms["takeover"] = can_takeover(ctx.who, target)
    age = (ctx.now - aware(task.chain_started_at)).total_seconds() / 3600
    late_start = (task.work_plan is None or task.work_plan.mode == "normal") and task.status == "not_started" and task.visible_from is not None and age >= 0
    overdue = planning_service.is_overdue(task, ctx.now, **ctx.thresholds.get(task.plant_id, app_settings.DEFAULTS))
    received = ctx.received.get(task.collaboration_id, {})
    equipment = ctx.equipment | received if received else ctx.equipment
    rows = [r for r in ctx.devices.get(task.id, []) if r.equipment_id in equipment]
    first = rows[0] if rows else None

    def person(w):
        return WorkerOut.guest(w) if (task.id, w.id) in ctx.loans else WorkerOut.model_validate(w)

    return TaskOut(
        work_plan=planning_service.out(task.work_plan, ctx.now),
        id=task.id, client_id=task.client_id,
        takeover=target.info() if target else None,
        current_shift=ctx.current_shifts.get(task.id),
        paused=is_paused(task),
        taken_over=task.id in (ctx.taken_over or ()),
        continued=ctx.ho_from.get(task.id) is not None and ctx.ho_from[task.id].kind == "continue",
        round_no=ctx.rounds.get(task.id),
        can_continue=can_continue(ctx.who, task, *ctx.continue_slot)
        and not (target and (target.phase == "ready" or not (perms["status"] or perms["edit"]))),
        continuation_teams=ctx.continue_targets.get(task.plant_id, []) if task.status == "in_progress" else [],
        can_assign_round=can_assign_round(ctx.who, task, ctx.ho_to.get(task.id)),
        continue_end_default=segment_end(ctx.sched, task, ctx.now) if task.status == "in_progress" else None,
        shift_over=bool(task.status == "in_progress" and ctx.sched is not None
                        and to_utc(ctx.sched.for_team(task.team_id).shift_window(task.shift_date, task.shift_kind)[1]) <= ctx.now),
        content=Trilingual(zh=task.content_zh, sr=task.content_sr, en=task.content_en),
        source_lang=task.source_lang,
        leftover=Trilingual(zh=task.leftover_zh, sr=task.leftover_sr, en=task.leftover_en),
        leftover_source_lang=task.leftover_source_lang,
        translation_status=task.translation_status,
        translation_error=task.translation_error if user.is_company_admin else None,
        manual_fields=list(task.manual_fields or []),
        team_id=task.team_id, origin_team_id=task.origin_team_id, source_task_id=task.source_task_id,
        inspection_id=task.inspection_id, inspection_name=ctx.inspections.get(task.inspection_id),
        status=task.status, shift_date=task.shift_date, shift_kind=task.shift_kind,
        start_at=task.start_at, end_at=task.end_at,
        confirmed_by=task.confirmed_by,
        confirmed_by_name=names.get(task.confirmed_by) if task.confirmed_by else None,
        confirmed_at=task.confirmed_at,
        created_by=task.created_by, created_by_name=names.get(task.created_by, ""),
        updated_by=task.updated_by, updated_by_name=names.get(task.updated_by, ""),
        recorded_at=task.recorded_at, created_at=task.created_at, updated_at=task.updated_at,
        lead=person(task.lead) if task.lead_worker_id and task.lead else None,
        workers=[person(w) for w in task.workers if w.id != task.lead_worker_id],
        attachments=[att_out(a, names, photo_delete_ok(ctx.who, task, a)) for a in task.attachments],
        can_edit=perms["edit"],
        can_correct=perms["correct"],
        perms=perms,
        project=ctx.projects.get(task.project_id) if not task.collaboration_id or (
            task.project and task.project.plant_id == task.plant_id) else None,
        **_first_device(first, ctx),
        devices=[TaskDeviceOut(equipment=equipment[r.equipment_id], read_only_docs=r.equipment_id in received,
                               result=r.result, part_id=r.equipment_part_id,
                               part=ctx.parts.get(r.equipment_part_id), fault_category=r.fault_category,
                               classify_source=r.classify_source) for r in rows],
        equipment_ids=[r.equipment_id for r in rows],
        equipments=[equipment[r.equipment_id] for r in rows],
        equipment=equipment[first.equipment_id] if first else None, transferable=can_transfer(task), kind=task.kind or "other",
        log_count=(ctx.log_counts or {}).get(task.id, 0),
        chain_started_at=task.chain_started_at, visible_from=task.visible_from, handover_count=task.handover_count,
        age_hours=round(age, 1), overdue=overdue, late_start=late_start, plan_auto=task.plan_auto,
        handover_in=ho_info(ctx.ho_to.get(task.id), True, names),
        handover_out=ho_info(ctx.ho_from.get(task.id), False, names),
        discard_reason=Trilingual(zh=task.discard_reason_zh, sr=task.discard_reason_sr, en=task.discard_reason_en),
        discard_reason_lang=task.discard_reason_lang,
        discarded_by_name=names.get(task.discarded_by) if task.discarded_by else None,
        discarded_at=task.discarded_at,
    )


def tasks_out(db: Session, tasks: list[Task], user: User,
              *, who: "permissions.Who | None" = None, sched: Schedule | None = None, now: datetime | None = None) -> list[TaskOut]:
    ctx = make_ctx(db, tasks, user, who=who, sched=sched, now=now)
    return [task_out(t, user, ctx) for t in tasks]


def one_out(db: Session, task: Task, user: User) -> TaskOut:
    return tasks_out(db, [task], user)[0]


def get_task_or_404(db: Session, task_id: int, *, lock: bool = False) -> Task:
    if lock:
        begin_sqlite_write(db)
    task = db.get(Task, task_id, options=[selectinload(Task.workers), selectinload(Task.attachments)],
                  with_for_update={"of": Task} if lock else None, populate_existing=lock)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return task


def require_plant_view(w, task):
    """先拒绝厂外无权访问的请求，不在错误文字里带出当前状态。"""
    if task.plant_id not in (None, w.home_plant, w.acting_plant):
        permissions.require(visible(w, task), "not your team's task")


def require(db: Session, task: Task, user: User, key: str = "edit") -> "permissions.Who":
    """检查对这条任务能不能做 key（edit / status / handover / discard / photo / correct），不能就抛错。"""
    w = permissions.who(db, user)
    require_plant_view(w, task)
    if task.status in TERMINAL and key != "correct":
        raise HTTPException(status.HTTP_409_CONFLICT, f"task is {task.status}")
    if not task_perms(w, task)[key]:
        if task.status == "done" and not w.task_ok("task.edit_done", task):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "task is done; only admin can edit it")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not your team's task")
    return w


def visible_query(db: Session, w: permissions.Who, query, dept: int | None, *, all_departments=False):
    """任务列表和问答共用。指定班组或跨单位查询时仍按本人权限筛选。"""
    if not all_departments and w.scope("task.view") in ("plant", "all"):
        return query.where(Task.team_id.in_(departments.list_teams(db, w, dept)))
    vis = w.visible_team_ids()
    if vis is None:
        return query
    allowed = Task.team_id.in_(vis)
    if w.worker_id:
        allowed = or_(allowed, Task.workers.any(Worker.id == w.worker_id))
    return query.where(allowed)


def visible(w: "permissions.Who", task: Task) -> bool:
    vis = w.visible_team_ids()
    return vis is None or task.team_id in vis or w.task_ok("task.view", task) or (
        w.worker_id is not None and (task.lead_worker_id == w.worker_id or any(x.id == w.worker_id for x in task.workers)))


def assignable_ids(db: Session, sched, team_id: int, d, k: str, w: permissions.Who | None = None,
                   *, include_off_duty: bool = False) -> set[int]:
    return assignment_lists(db, sched, team_id, d, k, w, include_off_duty=include_off_duty)[0]


def assignment_lists(db: Session, sched, team_id: int, d, k: str, w: permissions.Who | None,
                     *, include_off_duty: bool = False) -> tuple[set[int], set[int], dict[int, int]]:
    """返回可派名单和其中真正在岗的人。两份名单共用一次在岗判定和同一厂范围。"""
    team = sched.team(team_id)
    dept = team.dept if team else sched.depts()[0]
    present = roster.on_duty(db, sched, d, k, dept)
    here = set(present)
    loans = {i: p.row.loan_id for i, p in present.items() if p.row.loan_id and p.team_id == team_id}
    if not w:
        return here, here, loans
    # 推荐和派工都按任务所在厂筛。已借调的历史人员仍在出勤和原任务里显示。
    if not plant_scope.company_people(w) and dept not in w.plant_depts and w.dept_id != dept:
        return set(), set(), {}
    local = set(db.scalars(select(Worker.id).where(
        Worker.is_active.is_(True), Worker.id.in_(plant_scope.local_workers(dept)))))
    local.update(loans)
    here.intersection_update(local)
    scopes = {w.scope("task.edit"), w.scope("task.create")}
    if include_off_duty or ("plant" in scopes and scopes <= {"dept", "plant", "all"}):
        return local, here, loans
    return here, here, loans


def unrestricted(w: "permissions.Who") -> bool:
    """管理员、车间管理员（新建和修改任务的范围都是本车间或全厂）可以把任务分给任何人。"""
    return w.scope("task.edit") in ("dept", "all") and w.scope("task.create") in ("dept", "all")


def check_assignable(db: Session, w: permissions.Who, sched: Schedule, team_id: int, slot: Slot,
                     new_ids: set[int], *, changed_lead=None) -> dict[int, int]:
    """厂外新派工只认该日、该班、该班组的借调。管理员也不能绕过。"""
    targets = new_ids | (changed_lead or set())
    if not targets:
        return {}
    from . import attendance_service
    local = plant_scope.local_workers(sched.team(team_id).dept)
    foreign = targets - set(db.scalars(select(Worker.id).where(Worker.id.in_(targets), Worker.id.in_(local))))
    if foreign:
        attendance_service.lock_workers(db, foreign)
    if not foreign and unrestricted(w):
        return {}
    ids, _, loans = assignment_lists(db, sched, team_id, *slot, w)
    if foreign:
        plant_scope.require_same(db, teams=[team_id], workers=foreign - loans.keys())
    bad = new_ids - ids if not unrestricted(w) else set()
    if bad:
        if "plant" in (w.scope("task.create"), w.scope("task.edit")):
            raise HTTPException(403, "not your team's worker")
        names = ", ".join(n for (n,) in db.execute(select(Worker.name).where(Worker.id.in_(bad))).all())
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{names} is not on duty in this shift")

    return {i: loans[i] for i in foreign if i in loans}


def remember_loans(db, task, loans):
    if loans:
        db.flush()
        for wid, cid in loans.items():
            db.execute(update(TaskWorker).where(TaskWorker.task_id == task.id, TaskWorker.worker_id == wid)
                       .values(loan_id=cid))
