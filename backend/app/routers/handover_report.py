"""按班次汇总可见的任务段、班次日志和出勤。"""

from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from .. import attendance_service, overtime_service, roster, shift_note_service, task_service, work_periods
from ..board_service import board_selection
from ..config import get_settings
from ..db import get_db
from ..departments import get_dept
from ..models import AuditLog, Role, Task, TaskLog, User, Worker
from ..schedule_service import load_schedule, local_now, member_days_between
from ..security import get_current_user
from ..shifts import OFF
from ..worker_history import Timelines

router = APIRouter(prefix="/api", tags=["handover"])


def report_slot(db, sched, team, now, first_day, day, kind):
    if day is not None and kind is not None:
        return day, kind
    if day is not None:
        scheduled = sched.shift_of(team, day)
        if scheduled in ("day", "middle", "night"):
            return day, scheduled
        raise HTTPException(404, "no completed shift for this team")
    # 先按班组自己的排班往回找。只有更近的休息日可能被个人出勤带出班次，一次性查询这些日期。
    d, k = sched.prev_shift(*sched.shift_at(now))
    base = replace(sched, member_fn=None)
    scheduled_slot = None
    candidates = []
    while d >= first_day and (team.active_from is None or d >= team.active_from):
        if kind is None or k == kind:
            planned = base.shift_of(team, d)
            if planned == k:
                scheduled_slot = (d, k)
                break
            if (planned == OFF and not team.is_main and team.active_on(d)
                    and (team.id, d) not in base.overrides):
                candidates.append((d, k))
        d, k = sched.prev_shift(d, k)
    if candidates:
        votes = member_days_between(db, base, candidates[-1][0], candidates[0][0], {team.id})
        for d, k in candidates:
            if votes[d].get(team.id) == k:
                return d, k
    if scheduled_slot is not None:
        return scheduled_slot
    raise HTTPException(404, "no completed shift for this team")


def task_sections(db, ids, day, kind, start, end, user, who):
    slot = and_(Task.shift_date == day, Task.shift_kind == kind)
    rows = db.scalars(select(Task).options(selectinload(Task.workers), selectinload(Task.attachments),
                                          selectinload(Task.lead), selectinload(Task.project))
                      .where(Task.team_id.in_(ids), or_(
                          and_(Task.status == "done", Task.confirmed_at >= start, Task.confirmed_at < end),
                          and_(Task.status == "discarded", Task.discarded_at >= start, Task.discarded_at < end),
                          slot))
                      .order_by(Task.id))
    tasks = [task for task in rows if task_service.visible(who, task)]
    work = [task for task in tasks if (task.shift_date, task.shift_kind) == (day, kind)]

    def in_window(at):
        return at is not None and start <= task_service.aware(at) < end

    tasks = [task for task in tasks
             if (task.status == "done" and in_window(task.confirmed_at))
             or (task.status == "discarded" and in_window(task.discarded_at))
             or ((task.shift_date, task.shift_kind) == (day, kind)
                 and task.status in (*task_service.OPEN, "handed_over"))]
    outbound_ids = [str(task.id) for task in tasks if task.status == "handed_over"]
    # TaskHandover 保存交接去向和说明，自动移交标志随同一次操作写在留痕里。
    auto_ids = {row.entity_id for row in db.scalars(select(AuditLog).where(
        AuditLog.entity == "task", AuditLog.entity_id.in_(outbound_ids),
        AuditLog.action == "handover", AuditLog.field == "to_team"
    )) if (row.extra or {}).get("auto")}
    sections = {key: [] for key in ("done", "handed_over", "still_open", "discarded")}
    output = task_service.tasks_out(db, tasks, user, who=who)
    for task, out in zip(tasks, output):
        key = "still_open" if task.status in task_service.OPEN else task.status
        sections[key].append({
            **out.model_dump(mode="json"),
            "received": task.source_task_id is not None and (task.shift_date, task.shift_kind) == (day, kind),
            "auto": str(task.id) in auto_ids,
        })
    # 只统计这一班任务段。确认或废弃在本班、但归属其他班的任务仍列在相应分区。
    return sections, work


def shift_logs(db, ids, day, kind, who):
    rows = db.execute(
        select(TaskLog, Task, func.coalesce(func.nullif(Worker.name, ""), func.nullif(User.full_name, ""), User.username))
        .join(Task, Task.id == TaskLog.task_id)
        .join(User, User.id == TaskLog.created_by)
        .outerjoin(Worker, Worker.id == TaskLog.worker_id)
        .options(selectinload(Task.workers))
        .where(TaskLog.shift_date == day, TaskLog.shift_kind == kind, TaskLog.deleted_at.is_(None),
               func.coalesce(TaskLog.team_id, Task.team_id).in_(ids))
        .order_by(TaskLog.recorded_at, TaskLog.id)
    )
    return [
        {"id": log.id, "task_id": task.id, "team_id": log.team_id or task.team_id, "author": author,
         "recorded_at": task_service.aware(log.recorded_at),
         "content": {"zh": log.content_zh, "sr": log.content_sr, "en": log.content_en},
         "source_lang": log.source_lang,
         "task_content": {"zh": task.content_zh, "sr": task.content_sr, "en": task.content_en},
         "task_source_lang": task.source_lang}
        for log, task, author in rows if task_service.visible(who, task)
    ]


def shift_people(db, sched, ids, day, kind, start, end, tasks):
    workers = list(db.scalars(select(Worker).where(Worker.is_active.is_(True)).order_by(Worker.name, Worker.id)))
    roles = {r.id: r for r in db.scalars(select(Role))}
    member = next((r for r in roles.values() if r.code == "member"), None)
    managers = {w.id for w in workers if (role := roles.get(w.role_id, member)) is not None
                and (role.permissions or {}).get("task.create") in ("dept", "all")}
    workers = [w for w in workers if w.id not in managers]
    eff = attendance_service.effective(db, workers, day - timedelta(days=1), day + timedelta(days=1), sched)
    timelines = Timelines(db, workers)

    by_worker = defaultdict(list)
    periods = work_periods.load(db, [task.id for task in tasks])
    for task in tasks:
        for wid in {w.id for w in task.workers} | ({task.lead_worker_id} if task.lead_worker_id else set()):
            hours = work_periods.person_hours(task, periods.get(task.id, {}).get(wid))
            by_worker[wid].append((wid == task.lead_worker_id, hours or 0))

    people, absent, overtime_workers = [], [], []
    overtime_teams = {}
    for w in workers:
        home = timelines.on(w.id, day).team_id
        p = roster.presence(sched, eff[w.id], w, day, kind, start, end)
        team = p.team_id if p is not None else eff[w.id][day].team_id
        if team in ids:
            overtime_workers.append(w)
            overtime_teams[w.id] = team
        row = {"worker_id": w.id, "name": w.name}
        if p is not None and team in ids:
            presence_day = next(d for d, a in eff[w.id].items() if a is p.row)
            work = by_worker[w.id]
            people.append({**row, "team_id": team, "support": team != timelines.on(w.id, presence_day).team_id,
                           "task_count": len(work), "lead_count": sum(lead for lead, _ in work),
                           "hours": round(sum(hours for _, hours in work), 2)})
        a = eff[w.id][day]
        if home in ids and a.status in ("leave", "sick", "absent"):
            absent.append({**row, "team_id": home, "status": a.status, "note": a.note})

    overtime = overtime_service.expand(db, day, day, overtime_workers)
    worker_map = {w.id: w for w in overtime_workers}
    overtime = [{"worker_id": x.worker_id, "name": worker_map[x.worker_id].name,
                 "team_id": overtime_teams[x.worker_id], "hours": x.hours, "note": x.note,
                 "end_at": task_service.to_utc(x.end_local), "until": task_service.to_utc(x.until_local),
                 "whole_team": x.whole_team, "id": x.overtime_id}
                for x in overtime if x.shift_kind == kind]
    total = round(sum(hours for wid, work in by_worker.items() if wid not in managers for _, hours in work), 2)
    return people, absent, overtime, total


@router.get("/handover-report")
def handover_report(team_id: int | None = None, shift_date: date | None = None,
                    shift_kind: Literal["day", "middle", "night"] | None = None,
                    db: Session = Depends(get_db), user: User = Depends(get_current_user),
                    dept: int | None = Depends(get_dept)):
    sched = load_schedule(db)
    now = local_now()
    current = sched.shift_at(now)
    team_id, who = board_selection(db, sched, user, dept, *current, team_id)
    team = sched.team(team_id)
    if team is None:
        raise HTTPException(400, "team not found")
    # 日历年口径，闰日回退到 2 月 28 日。
    today = now.date()
    first_day = today.replace(year=today.year - 2, day=28 if (today.month, today.day) == (2, 29) else today.day)
    if shift_date is not None:
        if shift_date < first_day:
            raise HTTPException(400, "shift is more than two years old")
        if shift_date > current[0]:
            raise HTTPException(400, "shift has not started")
    day, kind = report_slot(db, sched, team, now, first_day, shift_date, shift_kind)
    start, end = sched.shift_window(day, kind)
    if start > now:
        raise HTTPException(400, "shift has not started")

    group = [t.id for t in sched.group_of(team, day, kind)]
    start_utc, end_utc = task_service.to_utc(start), task_service.to_utc(end)
    sections, tasks = task_sections(db, group, day, kind, start_utc, end_utc, user, who)
    logs = shift_logs(db, group, day, kind, who)
    people, absent, overtime, hours = shift_people(db, sched, group, day, kind, start, end, tasks)
    summary = {key: len(rows) for key, rows in sections.items()}
    summary.update(received=sum(row["received"] for rows in sections.values() for row in rows),
                   logs=len(logs), people=len(people), absent=len(absent), overtime=len(overtime), hours=hours)

    def adjacent(slot):
        d, k = slot
        return {"shift_date": d, "shift_kind": k} if d >= first_day and sched.shift_window(d, k)[0] <= now else None

    notes, = shift_note_service.read_slots(db, sched, who, now, [((day, kind), group)])
    return {"team_id": team_id, "team_ids": group, "shift_date": day, "shift_kind": kind,
            "window_start": start_utc, "window_end": end_utc, "generated_at": task_service.to_utc(now),
            "timezone": get_settings().app_timezone, "first_day": first_day, "current_shift": {"shift_date": current[0], "shift_kind": current[1]},
            "previous_shift": adjacent(sched.prev_shift(day, kind)), "next_shift": adjacent(sched.next_shift(day, kind)),
            "notes": notes,
            **sections, "logs": logs, "people": people, "absent": absent, "overtime": overtime, "summary": summary}
