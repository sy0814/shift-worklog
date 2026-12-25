"""员工名册旁边的考试成绩：选一场已结束的考试，返回能看到的人的分数。只有分数，没有题目和答案。"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from .. import exam_grading as grading, exam_papers as papers, permissions
from ..db import get_db
from ..departments import get_dept
from ..models import Exam, ExamAssignment, User, Worker
from ..security import get_current_user

router = APIRouter(prefix="/api/exams/scores", tags=["exams"])


@router.get("")
def scores(request: Request, exam: int | None = None, db: Session = Depends(get_db),
           user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    """exam 不填、或那场已隐藏 / 不存在 = 最近结束的一场；0 = 只要考试列表。"""
    who = permissions.who(db, user)
    team = who.scope("exam.scores") == "team"
    if (dept is None or request.headers.get("X-Department", str(dept)) != str(dept)
            or not (dept == who.dept_id if team else who.dept_ok("exam.scores", dept))):
        raise HTTPException(404, "exam not found")
    now = papers.utcnow()
    rows = db.scalars(select(Exam).where(Exam.department_id == dept, Exam.hidden_at.is_(None), grading.closed(now))
                      .order_by(func.coalesce(Exam.closed_at, Exam.closes_at).desc(), Exam.id.desc())).all()
    chosen = None if exam == 0 else next((e for e in rows if e.id == exam), rows[0] if rows else None)
    result = []
    if chosen:
        a = ExamAssignment
        stmt = (select(a).join(Worker).where(a.exam_id == chosen.id, a.status != "withdrawn", Worker.department_id == dept)
                .options(defer(a.option_order), defer(a.question_order)))
        if team:
            stmt = stmt.where(Worker.team_id.in_(who.teams_in("exam.scores")))
        people = [(row, papers.progress(row, chosen, now)["status"]) for row in db.scalars(stmt)]
        batch = grading.Batch(db, [chosen.id], [row.id for row, status in people if status == "submitted"])
        result = [dict(worker_id=row.worker_id, status=status,
                       score=batch.sheet(chosen, row.id).score if status == "submitted" else None)
                  for row, status in people]
    grade = who.dept_ok("exam.grade", dept)
    return dict(options=[dict(id=e.id, title=e.title, closed_at=papers.utc(e.closed_at or e.closes_at),
                              shuffle_options=e.shuffle_options, shuffle_questions=e.shuffle_questions) for e in rows],
                exam=chosen.id if chosen else None, scores=result,
                can=dict(open=grade or who.dept_ok("exam.assign", dept), grade=grade))  # open = 能点开看答题情况
