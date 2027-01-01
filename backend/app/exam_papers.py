"""试卷、分配共用的时间和状态规则。读请求按时间推算，不等定时任务落库。"""
from sqlalchemy import func, select, update

from . import audit, permissions, plant_scope
from .db import SessionLocal
from .exam_bank import _utc
from .models import Exam, ExamAnswer, ExamAssignment, ExamItem, Role, User, Worker, utcnow


SEES_QUESTIONS = ("exam.manage", "exam.assign", "exam.grade")   # 能看到试题，不能参加考试（exam.scores 只看分数，不算）
ORDER = ("single", "tf", "multi", "blank")   # 试卷里题型的先后


def utc(value):
    return _utc(value) if value else None


def status(exam, now):
    if exam.status != "published":
        return exam.status
    if utc(exam.closes_at) <= now:
        return "closed"
    return "scheduled" if now < utc(exam.opens_at) else "open"


def progress(a, exam, now):
    if a.status == "in_progress" and utc(a.deadline_at) <= now:
        return dict(status="submitted", submitted_at=utc(a.deadline_at), submit_kind="auto")
    state = "absent" if a.status == "assigned" and status(exam, now) == "closed" else a.status
    return dict(status=state, submitted_at=utc(a.submitted_at), submit_kind=a.submit_kind)


def item_count(exam_id):
    return select(func.count(ExamItem.id)).where(ExamItem.exam_id == exam_id).scalar_subquery()


def answered(assignment_id):
    return (select(func.count(ExamAnswer.id)).where(ExamAnswer.assignment_id == assignment_id,
                                                    ExamAnswer.value.is_not(None)).scalar_subquery())


def info(exam, count):
    return dict(title=exam.title, langs=exam.langs, opens_at=utc(exam.opens_at), closes_at=utc(exam.closes_at),
                duration_min=exam.duration_min, pass_percent=exam.pass_percent, item_count=count)


def roster(db, *conditions):
    """批量取账号和角色，未设角色按成员算。无需为每个人加载排班。"""
    member = select(Role.id).where(Role.code == "member").scalar_subquery()
    return db.execute(select(Worker, User, Role.permissions).select_from(Worker)
                      .outerjoin(User, User.worker_id == Worker.id)
                      .outerjoin(Role, Role.id == func.coalesce(Worker.role_id, member))
                      .where(*conditions).order_by(Worker.name, Worker.id))


def blocked(dept, worker, user, perms):
    if not user or not user.is_active:
        return "no_account"
    who = permissions.Who(user, perms or {}, worker.id, None, worker.department_id)
    if any(who.dept_ok(k, dept) for k in SEES_QUESTIONS):
        return "answers"
    return None


def log(db, exam_id, uid, action, **extra):
    audit.log(db, user_id=uid, entity="exam_paper", entity_id=exam_id, action=action, extra=extra)


def submit(db, a, at, uid=None):
    a.status, a.submitted_at = "submitted", at
    a.submit_kind = "manual" if uid is not None else "auto"
    log(db, a.exam_id, uid, "submit", assignment_id=a.id, worker_id=a.worker_id, submit_kind=a.submit_kind)


def lock_exam(db, ident, *conditions):
    # SQLite 忽略 FOR UPDATE，先 UPDATE 再读。管理操作先锁试卷，再锁受影响的分配。
    scope = (Exam.id == ident, *conditions)
    db.execute(update(Exam).where(*scope).values(status=Exam.status))
    return db.scalar(select(Exam).where(*scope))


def close(db, exam, uid=None):
    a = ExamAssignment
    pending = db.scalars(select(a).where(a.exam_id == exam.id, a.status.in_(("assigned", "in_progress")))
                         .order_by(a.id).with_for_update()).all()
    at = min(utcnow(), utc(exam.closes_at)) if uid else utc(exam.closes_at)
    for row in pending:
        if row.status == "assigned":
            row.status = "absent"
        else:
            submit(db, row, min(at, utc(row.deadline_at)))
    exam.status, exam.closed_at = "closed", at
    log(db, exam.id, uid, "end")


def run_due(now=None):
    now = now or utcnow()
    a = ExamAssignment
    expired = (Exam.status == "published", Exam.closes_at <= now)
    due = (a.status == "in_progress", a.deadline_at <= now)
    with SessionLocal() as db:
        # 两个索引分别找整场截止和个人限时。空轮次只有 SELECT。
        ready = Exam.department_id.in_(plant_scope.enabled_departments())
        ids = db.scalars(select(Exam.id).where(ready, *expired).union(
            select(a.exam_id).join(Exam).where(ready, *due))).all()
        for ident in ids:
            exam = lock_exam(db, ident, Exam.status == "published")
            if exam and utc(exam.closes_at) <= now:
                close(db, exam)
            elif exam:
                for row in db.scalars(select(a).where(a.exam_id == ident, *due).with_for_update()):
                    submit(db, row, utc(row.deadline_at))
            db.commit()
