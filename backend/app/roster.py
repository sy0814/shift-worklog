"""某个班次谁算在岗：统一规则（用户 2026-11-30 定的），这些地方都用这里，不要各写一套：
  - 首页人员状态（routers/duty.py）
  - 新建 / 修改任务时能选的人（routers/tasks.py 的 assignable_ids）
  - 录任务归哪个班（entry_slot）、预订归哪个班（task_plan_service.plan_slot）
  - 班组权限里「这个班在岗的人也算这个班那一组」（permissions.who）

规则：
  - 班次 (d, k) 的在岗 = 本车间这个班次所有在岗的人，不分班组：按出勤这天上这个班（含顶班、支援、个人循环；
    自定义时间段里午休、还没到点的「休息中」也算），以及算在别的班、但自定义时间段有一段落在这个班次里的人
  - 请假、休息、不在这个班的不算；别的车间的不算（借调 = 出勤里顶本车间的班组，按被顶的班组算）
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import attendance_service as att
from .models import Worker
from .schedule_service import local_hours
from .shifts import RECORDING_GRACE_HOURS
from .work_hours import overlap, working_now


@dataclass
class Presence:
    row: "att.DayAttendance"  # 让他算在这个班次的那一天的出勤
    how: str  # shift = 这天就上这个班 / now = 时间段现在正跨进这个班 / overlap = 算在别的班、有一段落在这个班次里
    team_id: int | None  # 这个班次里算哪个班组（顶班、支援的按被支援的班组）
    start: datetime | None = None  # overlap：在这个班次里从几点到几点（本地 naive）
    until: datetime | None = None


def _own_shift(row: dict, w: Worker, d: date, k: str) -> Presence | None:
    """按本人出勤，(d, k) 是不是他自己要上的班（不含只是时间段跨进来的）。"""
    a = row.get(d)
    if a is not None and a.status == "present" and a.shift_kind == k:
        return Presence(a, "shift", a.team_id or w.team_id)
    return None


def presence(sched, row: dict, w: Worker, d: date, k: str, start: datetime, end: datetime,
             now: datetime | None = None) -> Presence | None:
    """这个人算不算班次 (d, k) 在岗。row = {日期: 出勤}（要有 d 前后各一天）。
    now 给了 = 看「现在」（当前班次）：时间段已经结束的部分不算，时间段现在跨进这个班的也算。"""
    # 旧借调可能让相邻两天分属两厂，不能让另一厂同名的班次挡住本厂的时间段。
    if sched.plant_id is not None and len(sched.calendars) > 1:
        row = {day: a for day, a in row.items()
               if sched.for_team(a.team_id, w.department_id).plant_id == sched.plant_id}
    if (own := _own_shift(row, w, d, k)) is not None:
        return own
    if now is not None and start <= now < end and (x := working_now(sched, row, d, now)) is not None:
        return Presence(x, "now", x.team_id or w.team_id)
    if (x := overlap(sched, row, d, k, start, end, now)) is not None:
        return Presence(x[0], "overlap", x[0].team_id or w.team_id, x[1], x[2])
    return None


def dept_of(sched, p: Presence, w: Worker):
    """在这个班次里算哪个车间：按算的班组；没有班组（管理人员按个人排班）按名册的车间。"""
    team = sched.team(p.team_id) if p.team_id is not None else None
    return team.dept if team is not None else w.department_id


def on_duty(db: Session, sched, d: date, k: str, dept, now: datetime | None = None) -> dict[int, Presence]:
    """班次 (d, k) 本车间在岗的人：{员工 id: Presence}。"""
    return by_department(db, sched, {dept: (d, k)}, now)[dept]


def by_department(db, sched, slots, now):
    """运营总览、公司问答批量算在岗。每厂可处在不同班次日，名册和例外只读一次。"""
    out = {dept: {} for dept in slots}
    if not slots:
        return out
    days = [d for d, _ in slots.values()]
    workers = list(db.scalars(select(Worker).where(Worker.is_active.is_(True))))
    eff = att.effective(db, workers, min(days) - timedelta(days=1), max(days) + timedelta(days=1), sched)
    windows = {}
    for dept, (d, k) in slots.items():
        calendar = sched.for_dept(dept)
        windows[calendar.plant_id, d, k] = calendar
    for (pid, d, k), calendar in windows.items():
        start, end = calendar.shift_window(d, k)
        for w in workers:
            p = presence(calendar, eff[w.id], w, d, k, start, end, now)
            if p is not None:
                dept = dept_of(calendar, p, w)
                if slots.get(dept) == (d, k) and sched.for_dept(dept).plant_id == pid:
                    out[dept][w.id] = p
    return out


def _current_rows(db, sched, w, now):
    """跨厂旧支援：分别按出勤实际所属厂确定当前班次日（可能是今天或明天）。"""
    today = now.date()
    row = att.effective(db, [w], today - timedelta(days=1), today + timedelta(days=2), sched)[w.id]
    groups = {}
    for day, a in row.items():
        calendar = sched.for_team(a.team_id, w.department_id)
        groups.setdefault(calendar.plant_id, (calendar, {}))[1][day] = a
    # 两厂交班时间错开、刚好同时在班时，优先按借调的班组录入。
    home = sched.for_team(w.team_id, w.department_id).plant_id
    for pid in sorted(groups, key=lambda pid: pid == home):
        calendar, days = groups[pid]
        d, k = calendar.shift_at(now)
        start, end = calendar.shift_window(d, k)
        yield d, k, start, days, presence(calendar, days, w, d, k, start, end, now)


def current(db: Session, sched, w: Worker, now: datetime) -> tuple[date, str, Presence] | None:
    """这个人此刻在不在当前班次在岗：(班次日, 班次, Presence)；不在返回 None。"""
    return next(((d, k, p) for d, k, _, _, p in _current_rows(db, sched, w, now) if p is not None), None)


def slot_team(sched, p: Presence, w: Worker, d: date, k: str) -> int | None:
    """在班次 (d, k) 录的任务放进哪个班组：他算的那个班组上这个班就是它；不上（例如常白班的人时间段跨进中班）
    → 这个班次本车间的主班组（任务出现在那个班的交接班里）。"""
    team = sched.team(p.team_id) if p.team_id is not None else None
    if team is not None and sched.is_on(team, d, k):
        return team.id
    main = sched.main_team_on(d, k, dept_of(sched, p, w))
    return main.id if main is not None else p.team_id


def entry_slot(db: Session, sched, w: Worker | None, team, now: datetime) -> tuple[int, date, str]:
    """录任务（不是预订、没有特意选班组）归哪个班组、哪个班：
      1. 录的人此刻在当前班次在岗 → 当前班次（班组见 slot_team）；
         但他只是提前到岗、自己要上的是下一个班（例如 06:30-14:30 的人 06:45）→ 他自己的班（用户 2026-12-23）
      2. 此刻不在岗，但他刚下的班 / 马上要上的班是顶班（出勤改了班组，或改到本组不上的班）→
         刚下班 2 小时内 → 那个班；紧接着的下一个班 → 那个班
      3. 否则按班组：在班 → 当前班；下班 2 小时内补录 → 刚结束的班；再往后 → 它的下一个班（shifts.recording_slot）。
    特意选了班组的走 team_slot。"""
    sched = sched.for_dept(team.dept if team else (w.department_id if w else None))
    rows = list(_current_rows(db, sched, w, now)) if w is not None else []
    for d, k, start, row, p in sorted(rows, key=lambda r: r[-1] is None):
        nd, nk = sched.next_shift(d, k)
        following = _own_shift(row, w, nd, nk)
        found = None
        if p is not None:
            early = p.how != "shift" and following is not None and p.row is following.row
            found = (nd, nk, following) if early else (d, k, p)
        else:
            pd, pk = sched.prev_shift(d, k)
            just_ended = _own_shift(row, w, pd, pk) if local_hours(start, now) <= RECORDING_GRACE_HOURS else None
            for day, kind, own in ((pd, pk, just_ended), (nd, nk, following)):
                if own is None or own.row.source == "default":
                    continue
                if own.team_id != w.team_id or team is None or not sched.is_on(team, day, kind):
                    found = (day, kind, own)
                    break
        if found is not None:
            day, kind, own = found
            tid = slot_team(sched, own, w, day, kind)
            if tid is not None:
                return tid, day, kind
    d, k = sched.recording_slot(team, now) if team is not None else sched.shift_at(now)
    return (team.id if team is not None else None), d, k


def entry_options(sched, team, now: datetime) -> dict[str, tuple[date, str]]:
    """正在上班只选当前班；否则可补录最近 12 小时的班，或选下一个班。不固定班组没安排时仍能录入。"""
    sched = sched.for_dept(team.dept)
    d, k = sched.shift_at(now)
    if sched.is_on(team, d, k):
        return {"current": (d, k)}
    out = {}
    pd, pk = sched.prev_shift(d, k)
    while local_hours(sched.shift_window(pd, pk)[1], now) <= 12:
        if sched.is_on(team, pd, pk):
            out["ended"] = (pd, pk)
            break
        pd, pk = sched.prev_shift(pd, pk)
    try:
        out["next"] = sched.next_shift_of_team(team, d, k)
    except ValueError:  # 不固定班组没有下一班
        pass
    return out or {"current": (d, k)}


def team_slot(db: Session, sched, w: Worker | None, team, now: datetime, options) -> tuple[date, str]:
    """指定班组：只有一个候选就用它；下班两小时内或本人还在延时上班时，默认补录。"""
    if len(options) == 1:
        return next(iter(options.values()))
    ended = options["ended"]
    if local_hours(sched.for_dept(team.dept).shift_window(*ended)[1], now) <= RECORDING_GRACE_HOURS:
        return ended
    if w is not None and (cur := current(db, sched, w, now)) is not None:
        p = cur[2]
        if p.how == "now" and p.team_id == team.id and p.row.shift_kind == ended[1]:
            return ended
    return options["next"]
