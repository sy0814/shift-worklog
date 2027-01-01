"""每个人在一段任务里的上班时间（用户 2026-12-01 要求：中午回去吃饭、上午下午分开干的，按人记）。

- 默认：这一段的每个人都按这一段的起止时间算（和以前一样）。
- 单独设：某个人可以写最多 4 段时间，按先后不重叠，都在这一段的起止时间里；最后一段的结束可以空着
  = 到这一段结束（进行中的段还没有结束时间时用）。设成和整段一样的不存。
- 工时：每人 = 他自己那几段之和；没单独设 = 这一段的结束 − 开始。一段的「人工」= 这一段所有人的工时之和。
  导出、AI 分析和问答汇总个人工时时，同一人跨任务重叠的时间只计一次；设备统计的处理用时照旧按这一段的总时长算。
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import Collaboration, Plant, Task, TaskWorker, TaskWorkPeriod

MAX_PERIODS = 4
SLACK = timedelta(minutes=5)  # 和完成时间一样：手机和服务器的钟差一点不算将来


def _utc(d: datetime | None) -> datetime | None:
    if d is not None and d.tzinfo is None:  # SQLite 读出来没有时区，存的是 UTC
        return d.replace(tzinfo=timezone.utc)
    return d


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime | None  # None = 到这一段结束


def load(db: Session, task_ids) -> dict[int, dict[int, list[Period]]]:
    """{任务 id: {员工 id: [时间段…]}}；只有单独设了的人。"""
    ids = list(task_ids)
    out: dict[int, dict[int, list[Period]]] = {}
    if not ids:
        return out
    rows = db.scalars(select(TaskWorkPeriod).where(TaskWorkPeriod.task_id.in_(ids))
                      .order_by(TaskWorkPeriod.task_id, TaskWorkPeriod.worker_id, TaskWorkPeriod.start_at))
    for r in rows:
        out.setdefault(r.task_id, {}).setdefault(r.worker_id, []).append(Period(_utc(r.start_at), _utc(r.end_at)))
    return out


def loan_work(db, workers, start, end, plant_id, lang):
    """出人厂只取本人的工时区间和干活的厂，撤回后已经发生的工时仍保留。"""
    out = {}
    if plant_id is None or not workers:
        return out
    rows = (select(TaskWorker.worker_id, Task.id, Task.start_at, Task.end_at,
                   getattr(Plant, "name_" + lang).label("plant"))
            .join(Task, Task.id == TaskWorker.task_id).join(Collaboration, Collaboration.id == TaskWorker.loan_id)
            .join(Plant, Plant.id == Task.plant_id)
            .where(Collaboration.to_plant_id == plant_id, Collaboration.from_plant_id == Task.plant_id,
                   TaskWorker.worker_id.in_(workers), Task.shift_date.between(start, end)))
    for row in db.execute(rows):
        out.setdefault(row.worker_id, []).append(row)
    return out


def _person_intervals(task: Task, periods: list[Period] | None) -> list[tuple[datetime, datetime]] | None:
    """解析一个人的 UTC 时段。任一时段起止不全，整条任务的个人工时都无法确定。"""
    if not periods:
        if task.start_at is None:
            return None
        periods = [Period(task.start_at, None)]
    intervals = []
    for p in periods:
        end = p.end or task.end_at
        if end is None:
            return None
        intervals.append((_utc(p.start).astimezone(timezone.utc), _utc(end).astimezone(timezone.utc)))
    return intervals


def person_hours(task: Task, periods: list[Period] | None) -> float | None:
    """这个人在这一段的工时（小时）；算不出来（还没开始 / 没结束）返回 None。"""
    intervals = _person_intervals(task, periods)
    if intervals is None:
        return None
    return sum((end - start).total_seconds() / 3600 for start, end in intervals)


def person_total_hours(tasks: Iterable[Task], worker_id: int,
                       periods: dict[int, dict[int, list[Period]]]) -> float:
    """传入此人参与的任务和 load 的结果，按 UTC 时间段的并集计算个人工时。"""
    intervals = []
    for task in tasks:
        mine = _person_intervals(task, periods.get(task.id, {}).get(worker_id))
        if mine:
            intervals.extend(mine)

    total = timedelta()
    covered_until = None
    for start, end in sorted(intervals):
        if covered_until is not None and start < covered_until:
            start = covered_until
        if end > start:
            total += end - start
            covered_until = end
    return total.total_seconds() / 3600


def hours_by_worker(task: Task, periods: dict[int, list[Period]] | None) -> dict[int, float | None]:
    """这一段每个参与人（含带队人）的工时。"""
    periods = periods or {}
    return {w.id: person_hours(task, periods.get(w.id)) for w in task.workers}


def check(ranges: list[tuple[datetime, datetime | None]], seg_start: datetime | None, seg_end: datetime | None,
          now: datetime) -> list[Period] | None:
    """检查并整理某个人单独设的时间。返回 None = 和整段一样（不用存）。不合规就 400。"""
    if seg_start is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "segment has no start time")
    if not 1 <= len(ranges) <= MAX_PERIODS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"work periods must be 1..{MAX_PERIODS}")
    seg_start, seg_end = _utc(seg_start), _utc(seg_end)
    limit = seg_end or now + SLACK
    ps = sorted((Period(_utc(s), _utc(e)) for s, e in ranges), key=lambda p: p.start)
    for i, p in enumerate(ps):
        last = i == len(ps) - 1
        if p.end is None and not last:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "only the last work period can be open")
        if p.start < seg_start or (p.end or p.start) > limit or p.start >= limit:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "work period outside the segment")
        if p.end is not None and p.end <= p.start:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "work period end before start")
        if not last and ps[i + 1].start < p.end:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "work periods overlap")
    # 到这一段结束的，结束时间存空；和整段一样 = 默认
    if seg_end is not None:
        ps = [Period(p.start, None if p.end == seg_end else p.end) for p in ps]
    if len(ps) == 1 and ps[0].start == seg_start and ps[0].end is None:
        return None
    return ps


def save(db: Session, task_id: int, worker_id: int, periods: list[Period] | None) -> None:
    db.execute(delete(TaskWorkPeriod).where(TaskWorkPeriod.task_id == task_id, TaskWorkPeriod.worker_id == worker_id))
    for p in periods or []:
        db.add(TaskWorkPeriod(task_id=task_id, worker_id=worker_id, start_at=p.start, end_at=p.end))


def fit(db: Session, task: Task) -> None:
    """这一段的起止时间或人员改了以后（普通修改、移交、重新打开）：删掉不再参与的人的；
    超出起止时间的部分剪掉，剪完没有了或者和整段一样的就恢复默认。"""
    mine = load(db, [task.id]).get(task.id, {})
    if not mine:
        return
    members = {w.id for w in task.workers}
    seg_start, seg_end = _utc(task.start_at), _utc(task.end_at)
    for wid, ps in mine.items():
        if wid not in members or seg_start is None:
            save(db, task.id, wid, None)
            continue
        kept = []
        for p in ps:
            s = max(p.start, seg_start)
            e = p.end if p.end is None or seg_end is None else min(p.end, seg_end)
            if seg_end is not None and s >= seg_end:
                continue
            if e is not None and e <= s:
                continue
            kept.append(Period(s, None if e == seg_end else e))
        if len(kept) == 1 and kept[0].start == seg_start and kept[0].end is None:
            kept = []
        if kept != ps:
            save(db, task.id, wid, kept or None)


def describe(periods: list[Period] | None, tz) -> str:
    """写进修改记录的文字：08:00-12:00, 13:00-结束；None = 整段。"""
    if not periods:
        return "*"
    f = lambda d: d.astimezone(tz).strftime("%m-%d %H:%M")
    return ", ".join(f"{f(p.start)}-{f(p.end) if p.end else '…'}" for p in periods)
