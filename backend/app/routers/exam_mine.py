"""考生只按登录账号关联的员工取分配，不使用当前车间。"""
from datetime import timedelta
from random import SystemRandom
from string import ascii_uppercase
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, defer

from .. import exam_bank, exam_comments as comments, exam_grading as grading, exam_papers as papers, security
from ..db import get_db
from ..models import (Exam, ExamAnswer, ExamAssignment, ExamComment, ExamImage, ExamItem, ExamQuestionVersion,
                      User, Worker)
from ..security import get_current_user
from .exams import image_user

router = APIRouter(prefix="/api/exams/mine", tags=["exams"])


def mine(user):
    return ExamAssignment.worker_id == user.worker_id, ExamAssignment.status != "withdrawn"


@router.get("/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not user.worker_id:
        return dict(open=0, total=0)
    a, now = ExamAssignment, papers.utcnow()
    # 只查该员工的状态和时间，不加载题目和选项。已开考的允许继续。
    available = (Exam.status == "published") & (Exam.opens_at <= now) & (Exam.closes_at > now)
    pending = func.count().filter(available, a.status == "assigned")
    ongoing = func.count().filter(available, a.status == "in_progress", a.deadline_at > now)
    stmt = (select(Exam.department_id, func.count(), pending, ongoing).select_from(a)
            .join(Exam).where(*mine(user)).group_by(Exam.department_id))
    total = opened = 0
    account = None
    for dept, count, assigned, active in db.execute(stmt):
        total += count
        opened += active
        if assigned:
            account = account or papers.roster(db, Worker.id == user.worker_id).one()
            if not papers.blocked(dept, *account):
                opened += assigned
    return dict(open=opened, total=total)


@router.get("")
def listing(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    a, now = ExamAssignment, papers.utcnow()
    stmt = (select(a, Exam, papers.item_count(a.exam_id), papers.answered(a.id))
            .join(Exam).where(*mine(user)).options(defer(a.option_order), defer(a.question_order)).order_by(a.id.desc()))
    rows = db.execute(stmt).all()
    done = {a.id: e for a, e, _, _ in rows if papers.progress(a, e, now)["status"] == "submitted"}
    batch = grading.Batch(db, [e.id for e in done.values()], list(done))
    return [dict(id=row.id, **papers.info(exam, count), exam_status=papers.status(exam, now),
                 started_at=papers.utc(row.started_at), deadline_at=papers.utc(row.deadline_at),
                 score=batch.sheet(exam, row.id).score if row.id in done else None,
                 answered=n, **papers.progress(row, exam, now)) for row, exam, count, n in rows]


def locked(db, user, ident, *, starting=False):
    a = ExamAssignment
    scope = (a.id == ident, *mine(user))
    # 开考、续答、保存、交卷都先锁同一行；排队等锁的时间也算在限时里。
    db.execute(update(a).where(*scope).values(status=a.status))
    stmt = select(a).where(*scope)
    if not starting:
        stmt = stmt.options(defer(a.question_order))
    row = db.scalar(stmt)
    if not row:
        raise HTTPException(404, "exam not found")
    exam = db.get(Exam, row.exam_id)
    now = papers.utcnow()
    if row.status == "in_progress" and papers.utc(row.deadline_at) <= now:
        papers.submit(db, row, papers.utc(row.deadline_at))
        db.commit()  # 即使接下来返回 409，也要保留自动交卷
    return row, exam, now


def translate(value, kind, mapping):
    if value is not None and kind == "single":
        return mapping[value]
    if value is not None and kind == "multi":
        return sorted(mapping[k] for k in value)
    return value


def localized(text, langs):
    return {lang: text[lang] for lang in langs}


def ordered_items(a, items):
    # 只排考生看到的输出，判分和评语依据仍按试卷顺序。
    if a.question_order is None:
        return items
    by_id = {item["id"]: item for item in items}
    return [by_id[i] for i in a.question_order]


def item_out(a, ident, v, value, langs, uid):
    data = v.content
    order = a.option_order[str(ident)]
    options = {o["key"]: o for o in data["options"]}
    display = dict(zip(order, ascii_uppercase))
    path = f"mine/{a.id}/items/{ident}"
    return dict(id=ident, type=data["type"], stem=localized(data["stem"], langs),
                options=[dict(key=display[k], **localized(options[k], langs)) for k in order],
                image_url=security.exam_image_url(path, v.image, uid) if v.image else None,
                value=translate(value, data["type"], display))


def result_item(a, q, sheet, langs, uid, show=True):
    item = item_out(a, q.id, q.version, sheet.values.get(q.id), langs, uid)
    display = dict(zip(a.option_order[str(q.id)], ascii_uppercase))
    return dict(item, code=q.data["code"], state=sheet.states[q.id],
                answer=translate(q.answer, q.kind, display) if show else None,
                category=localized(q.data["category"], langs),
                explanation=localized(q.data["explanation"], langs) if show else None)


@router.get("/{ident}/result")
def result(ident: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(ExamAssignment, Exam).join(Exam).where(ExamAssignment.id == ident, *mine(user))
    row = db.execute(stmt).one_or_none()
    if not row:
        raise HTTPException(409, "exam not finished")
    a, exam = row
    now = papers.utcnow()
    progress = papers.progress(a, exam, now)
    if progress["status"] != "submitted":
        raise HTTPException(409, "exam not finished")
    sheet = grading.Batch(db, [exam.id], [a.id]).sheet(exam, a.id)
    state = papers.status(exam, now)
    items, comment = None, dict(text=None, source=None)
    if state == "closed":
        items = [result_item(a, q, sheet, exam.langs, user.id, exam.show_answers) for q in sheet.questions]
        items = ordered_items(a, items)
        for no, item in enumerate(items, 1):
            item["no"] = no
        comment = comments.visible(comments.describe(db.get(ExamComment, a.id), sheet, comments.available(db)))
    return dict(id=a.id, title=exam.title, langs=exam.langs, pass_percent=exam.pass_percent, exam_status=state,
                show_answers=exam.show_answers, submitted_at=progress["submitted_at"], submit_kind=progress["submit_kind"], score=sheet.score,
                by_category=sheet.by_category, comment=comment, items=items)


@router.post("/{ident}/start")
def start(ident: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    a, exam, now = locked(db, user, ident, starting=True)
    state = papers.status(exam, now)
    if state == "scheduled":
        raise HTTPException(409, "exam not open")
    if state != "open" or a.status not in ("assigned", "in_progress"):
        raise HTTPException(409, "exam finished")
    first = a.status == "assigned"
    if first and papers.blocked(exam.department_id, *papers.roster(db, Worker.id == user.worker_id).one()) == "answers":
        raise HTTPException(403, "exam taker saw answers")
    stmt = (select(ExamItem.id, ExamQuestionVersion, ExamAnswer).select_from(ExamItem)
            .join(ExamQuestionVersion)
            .outerjoin(ExamAnswer, (ExamAnswer.item_id == ExamItem.id) & (ExamAnswer.assignment_id == a.id))
            .where(ExamItem.exam_id == exam.id).order_by(ExamItem.position))
    rows = db.execute(stmt).all()
    if first:
        a.status, a.started_at = "in_progress", now
        a.deadline_at = min(now + timedelta(minutes=exam.duration_min), papers.utc(exam.closes_at))
        a.option_order = {}
        rng = SystemRandom()
        for item, v, _ in rows:
            keys = [o["key"] for o in v.content["options"]]
            if exam.shuffle_options:
                rng.shuffle(keys)
            a.option_order[str(item)] = keys
        if exam.shuffle_questions:
            groups = {kind: [] for kind in papers.ORDER}
            for item, v, _ in rows:
                groups[v.content["type"]].append(item)
            for ids in groups.values():
                rng.shuffle(ids)
            a.question_order = [i for ids in groups.values() for i in ids]
    a.session = uuid4().hex
    items = [dict(item_out(a, item, v, answer.value if answer else None, exam.langs, user.id),
                  blanks=len(v.content["answer"]) if v.content["type"] == "blank" else 0,
                  seq=answer.seq if answer else 0) for item, v, answer in rows]
    items = ordered_items(a, items)
    papers.log(db, exam.id, user.id, "start", assignment_id=a.id, resume=not first)
    db.commit()
    return dict(id=a.id, title=exam.title, langs=exam.langs,
                deadline_at=papers.utc(a.deadline_at), server_now=papers.utcnow(), session=a.session, items=items)


class Opened(BaseModel):
    session: str


class Save(Opened):
    seq: int = Field(strict=True, ge=0, le=2147483647)
    value: object


def original(data, order, value):
    if value is None:
        return None
    mapping = dict(zip(ascii_uppercase, order))
    kind = data["type"]
    if kind == "blank":
        valid = (isinstance(value, list) and len(value) == len(data["answer"])
                 and all(isinstance(s, str) and len(s) <= 200 and "\x00" not in s for s in value))
        if valid and not any(s.strip() for s in value):
            return None
    else:
        valid = exam_bank.valid_choice(kind, value, mapping)
    if not valid:
        raise HTTPException(400, "exam value invalid")
    return translate(value, kind, mapping)


def check_session(a, session):
    if a.status != "in_progress":
        raise HTTPException(409, "exam finished" if a.status != "assigned" else "exam not open")
    if session != a.session:
        raise HTTPException(409, "exam opened elsewhere")


@router.put("/{ident}/answers/{item_id}")
def save(ident: int, item_id: int, body: Save, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    a, exam, now = locked(db, user, ident)
    if a.submit_kind == "auto" and papers.utc(a.deadline_at) <= now:
        raise HTTPException(409, "exam time over")
    check_session(a, body.session)
    v = db.scalar(select(ExamQuestionVersion).join(ExamItem).where(ExamItem.id == item_id, ExamItem.exam_id == exam.id))
    if not v:
        raise HTTPException(404, "exam not found")
    answer = db.scalar(select(ExamAnswer).where(ExamAnswer.assignment_id == ident, ExamAnswer.item_id == item_id))
    seq = answer.seq if answer else 0
    if body.seq <= seq:
        return dict(seq=seq)
    value = original(v.content, a.option_order[str(item_id)], body.value)
    if not answer:
        answer = ExamAnswer(assignment_id=ident, item_id=item_id)
        db.add(answer)
    answer.value, answer.seq, answer.saved_at = value, body.seq, now
    db.commit()
    return dict(seq=answer.seq)


@router.post("/{ident}/submit")
def submit(ident: int, body: Opened, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    a, exam, now = locked(db, user, ident)
    if a.status != "submitted":
        check_session(a, body.session)
        papers.submit(db, a, now, user.id)
    answered, total = db.execute(select(papers.answered(a.id), papers.item_count(exam.id))).one()
    db.commit()
    return dict(submitted_at=papers.utc(a.submitted_at), answered=answered, total=total)


@router.get("/{ident}/items/{item_id}/image")
def image(ident: int, item_id: int, request: Request, t: str = "", db: Session = Depends(get_db)):
    user, claims = image_user(request, db, t, f"mine/{ident}/items/{item_id}")
    a, now = ExamAssignment, papers.utcnow()
    active = (a.status == "in_progress") & (a.deadline_at > now)
    stmt = (select(ExamImage.data).select_from(a).join(Exam).join(ExamItem, ExamItem.exam_id == a.exam_id)
            .join(ExamQuestionVersion).join(ExamImage)
            .where(a.id == ident, *mine(user), active | (grading.closed(now) & grading.submitted(now)),
                   ExamItem.id == item_id, ExamImage.digest == claims["image"]))
    data = db.scalar(stmt)
    if data is None:
        raise HTTPException(404, "exam not found")
    return Response(data, media_type="image/png")
