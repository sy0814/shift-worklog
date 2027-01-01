"""辅助派工：这件活谁合适（用户 2026-12-15）。

全部由程序按历史数据算（不调用 AI，没有额外负担）；历史越多越准，每完成一条任务都自动算进去：
  - 修过这台设备 / 这个部件几次，类似的活（内容相近）做过几次，同类型的活做过几次
  - 这台设备上平均每次用多久（按人算的工时）、最近一次是哪天
  - 现在忙不忙：有进行中的任务 = 忙碌，有安排了没开始的 = 已安排
只在「这个班次在岗的人」里推荐（统一规则 app/roster.py），所以推荐的人都能直接分配。
"""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import task_equipment, work_periods
from .models import Task, Worker
from .schedule_service import load_schedule, local_now
from .shifts import Schedule
from .task_service import to_utc, worker_tasks

HISTORY_DAYS = 365
DONE = ("done", "handed_over", "in_progress")


def _bigrams(text: str) -> set[str]:
    s = re.sub(r"[^0-9a-z一-鿿À-ɏ]+", "", (text or "").lower())
    return {s[i:i + 2] for i in range(len(s) - 1)}


def similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _task_grams(t: Task) -> list[set[str]]:
    return [g for lang in ("zh", "sr", "en") if (g := _bigrams(getattr(t, f"content_{lang}") or ""))]


def workload(db: Session, ids: set[int], sched: Schedule, now: datetime, today: date,
             exclude_task_id: int | None = None, *, plant_id=None) -> dict[int, dict]:
    """推荐和问答共用原有的近期口径（昨天起）。"""
    by_worker = worker_tasks(db, ids, sched, now, since=today - timedelta(days=1), exclude_task_id=exclude_task_id)
    out = {}
    for wid, tasks in by_worker.items():
        if plant_id is not None:
            tasks = [(t, slot) for t, slot in tasks if t.plant_id == plant_id]
            if not tasks:
                continue
        active = sum(t.status == "in_progress" and t.end_at is None for t, _ in tasks)
        out[wid] = {"busy": bool(active), "assigned": len(tasks) - active}
    return out


def recommend(db: Session, candidate_ids: set[int], *, today: date, equipment_id: int | None = None,
              part_id: int | None = None, kind: str | None = None, text: str = "",
              exclude_task_id: int | None = None, limit: int = 8,
              sched: Schedule | None = None, now: datetime | None = None, plant_id=None) -> list[dict]:
    """在 candidate_ids 里按合适程度排序。返回 [{worker_id, name, team_id, score, equipment, part, similar,
    kind, avg_hours, last_date, busy, assigned, total}]。"""
    if not candidate_ids:
        return []
    workers = {w.id: w for w in db.scalars(select(Worker).where(Worker.id.in_(candidate_ids)))}
    since = today - timedelta(days=HISTORY_DAYS)
    query = select(Task).options(selectinload(Task.workers)).where(
        Task.shift_date >= since, Task.status.in_(DONE), Task.workers.any(Worker.id.in_(candidate_ids)))
    if plant_id is not None:
        query = query.where(Task.plant_id == plant_id)
    rows = db.scalars(query).all()
    query_grams = _bigrams(text)
    devices = task_equipment.rows(db, list(rows)) if equipment_id is not None or part_id is not None else {}
    eq_of = {tid: {r.equipment_id for r in rs} for tid, rs in devices.items()}
    parts_of = {tid: {r.equipment_part_id for r in rs} for tid, rs in devices.items()}
    periods = work_periods.load(db, [t.id for t in rows if equipment_id in eq_of.get(t.id, ())])
    stat = {wid: defaultdict(float) for wid in workers}
    loads = workload(db, candidate_ids, sched or load_schedule(db), now or to_utc(local_now()), today,
                     exclude_task_id, plant_id=plant_id)
    for wid, counts in loads.items():
        stat[wid].update(counts)
    last = {}
    eq_hours = defaultdict(list)
    for t in rows:
        if t.id == exclude_task_id:
            continue
        members = [w.id for w in t.workers if w.id in stat]
        if not members:
            continue
        same_eq = equipment_id is not None and equipment_id in eq_of.get(t.id, ())
        same_part = part_id is not None and part_id in parts_of.get(t.id, ())
        sim = max((similarity(query_grams, g) for g in _task_grams(t)), default=0) if query_grams else 0
        for wid in members:
            s = stat[wid]
            s["total"] += 1
            if same_eq:
                s["equipment"] += 1
                h = work_periods.person_hours(t, periods.get(t.id, {}).get(wid))
                if h is not None and t.status != "in_progress":
                    eq_hours[wid].append(h)
            if same_part:
                s["part"] += 1
            if sim >= 0.5:
                s["similar"] += 1
            if kind and t.kind == kind:
                s["kind"] += 1
            if same_eq or same_part or sim >= 0.5:
                last[wid] = max(last.get(wid, t.shift_date), t.shift_date)
    out = []
    for wid, w in workers.items():
        s = stat[wid]
        score = (3 * s["part"] + 2 * s["equipment"] + 2 * s["similar"] + 0.3 * min(s["kind"], 20)
                 + 0.05 * min(s["total"], 100) - (3 if s["busy"] else 0) - min(s["assigned"], 3))
        hours = eq_hours.get(wid)
        out.append({
            "worker_id": wid, "name": w.name, "team_id": w.team_id, "score": round(score, 2),
            "equipment": int(s["equipment"]), "part": int(s["part"]), "similar": int(s["similar"]),
            "kind": int(s["kind"]), "total": int(s["total"]),
            "avg_hours": round(sum(hours) / len(hours), 1) if hours else None,
            "last_date": last[wid].isoformat() if wid in last else None,
            "busy": bool(s["busy"]), "assigned": int(s["assigned"]),
        })
    out.sort(key=lambda r: (-r["score"], r["busy"], r["name"]))
    return out[:limit]
