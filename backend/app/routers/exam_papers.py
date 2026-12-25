"""组卷、发卷和进度。所有题目只投影展示字段，不能直接返回题库快照。"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from random import SystemRandom

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, defer

from .. import exam_bank as bank, exam_grading as grading, exam_papers as papers, security, translation_service
from ..db import get_db
from ..departments import get_dept
from ..models import (Exam, ExamAssignment, ExamImage, ExamItem, ExamQuestion, ExamQuestionVersion,
                      ExamReview, Team, User, Worker)
from ..security import get_current_user
from .exams import Context, Filters, allowed, image_user

router = APIRouter(prefix="/api/exams/papers", tags=["exams"])


def scope(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user),
          dept: int | None = Depends(get_dept)):
    return allowed(request, db, user, dept, "exam.assign")


def readable(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user),
             dept: int | None = Depends(get_dept)):
    return allowed(request, db, user, dept, "exam.assign", "exam.grade")


def image_url(ctx, version):
    path = f"papers/questions/{version.id}"
    return security.exam_image_url(path, version.image, ctx.user.id, ctx.dept) if version.image else None


def question(ctx, version, review):
    data = version.content
    return dict(question_id=version.question_id, code=data["code"], type=data["type"], difficulty=data["difficulty"],
                category=data["category"], stem=data["stem"], options=data["options"], group=data.get("group", ""),
                image_url=image_url(ctx, version),
                langs=review.approved_langs if review else [], usable=bool(review))


@router.get("/questions/{version_id}/image")
def image(version_id: int, request: Request, t: str = "", db: Session = Depends(get_db)):
    user, claims = image_user(request, db, t, f"papers/questions/{version_id}")
    allowed(request, db, user, claims["dept"], "exam.assign", "exam.grade")
    v = db.get(ExamQuestionVersion, version_id)
    if not v or not v.image or v.image != claims["image"]:
        raise HTTPException(404, "exam not found")
    return Response(db.get(ExamImage, v.image).data, media_type="image/png")


def approved(ctx, exclude):
    stmt = bank.current(ctx.dept).where(ExamQuestion.status == "approved", ExamQuestion.id.not_in(exclude))
    for row in ctx.db.execute(stmt.execution_options(yield_per=200)):
        yield bank.Entry(*row)


@router.get("/questions")
def questions(q: str = "", category: str = "", type: str = "", difficulty: str = "", image: bool | None = None,
              exclude: str = "", page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=500),
              ctx: Context = Depends(scope)):
    try:
        ids = [int(x) for x in exclude.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "exam question invalid") from None
    filters = Filters(q=q, category=category, difficulty=difficulty, image=image)
    categories, items, total = {}, [], 0
    types = dict.fromkeys(("single", "multi", "tf", "blank"), 0)
    for entry in approved(ctx, ids):
        data = entry.snapshot.content
        cat = data["category"]
        if any(cat.values()):
            categories.setdefault(cat["en"] or cat["sr"] or cat["zh"], cat)
        if not filters.matches(entry):
            continue
        types[data["type"]] += 1
        if type and data["type"] != type:
            continue
        if (page - 1) * size <= total < page * size:
            items.append(question(ctx, entry.snapshot, entry.review))
        total += 1
    return dict(items=items, total=total, types=types, categories=[categories[k] for k in sorted(categories)])


class Rule(BaseModel):
    category: str = ""
    type: str = ""
    difficulty: str = ""
    count: int = Field(ge=0)


class Draw(BaseModel):
    rules: list[Rule]
    exclude: list[int] = []


@router.post("/random")
def draw(body: Draw, ctx: Context = Depends(scope)):
    pool = {e.question.id: e for e in approved(ctx, body.exclude)}
    group = lambda e: e.snapshot.content.get("group", "").casefold()
    # 同组的题当成一道：随机留一个代表再抽；卷子里已有同组的就不再抽
    used = {group(bank.Entry(*r)) for r in ctx.db.execute(
        bank.current(ctx.dept).where(ExamQuestion.id.in_(body.exclude)))} - {""} if body.exclude else set()
    items, short = [], []
    for index, rule in enumerate(body.rules):
        filters = Filters(category=rule.category, type=rule.type, difficulty=rule.difficulty)
        choices, groups = [], defaultdict(list)
        for i, e in pool.items():
            if filters.matches(e) and group(e) not in used:
                (groups[group(e)] if group(e) else choices).append(i)
        choices += [SystemRandom().choice(ids) for ids in groups.values()]
        if len(choices) < rule.count:
            short.append(dict(index=index, missing=rule.count - len(choices)))
        for ident in SystemRandom().sample(choices, min(rule.count, len(choices))):
            e = pool.pop(ident)
            if group(e):
                used.add(group(e))
            items.append(question(ctx, e.snapshot, e.review))
    return dict(items=items, short=short)


def team_name(team):
    return {lang: getattr(team, "name_" + lang) if team else "" for lang in bank.LANGS}


@router.get("/people")
def people(ctx: Context = Depends(scope)):
    teams = {t.id: dict(id=t.id, name=team_name(t), workers=[]) for t in ctx.db.scalars(
        select(Team).where(Team.department_id == ctx.dept).order_by(Team.sort_order, Team.id))}
    for w, u, perms in papers.roster(ctx.db, Worker.department_id == ctx.dept, Worker.is_active):
        if w.team_id is None and None not in teams:
            teams[None] = dict(id=None, name=team_name(None), workers=[])
        teams[w.team_id]["workers"].append(dict(id=w.id, name=w.name, blocked=papers.blocked(ctx.dept, w, u, perms)))
    return dict(teams=list(teams.values()))


def summary(ctx, exam, creator, count, counts, now, pending):
    status = papers.status(exam, now)
    people = {k: counts[k] for k in ("assigned", "in_progress", "submitted", "absent")}
    if status == "closed":
        people["absent"] += people["assigned"]
        people["assigned"] = 0
    people["total"] = sum(people.values())
    return dict(id=exam.id, status=status, created_by=creator, revision=exam.revision,
                shuffle_options=exam.shuffle_options, shuffle_questions=exam.shuffle_questions,
                can=ctx.can, pending=pending, show_answers=exam.show_answers, people=people, **papers.info(exam, count))


@router.get("")
def listing(ctx: Context = Depends(readable)):
    now = papers.utcnow()
    rows = ctx.db.execute(select(Exam, User.full_name, papers.item_count(Exam.id))
                          .join(User).where(Exam.department_id == ctx.dept).order_by(Exam.id.desc())).all()
    counts = defaultdict(Counter)
    a = ExamAssignment
    due = func.count().filter(a.status == "in_progress", a.deadline_at <= now)
    stmt = (select(a.exam_id, a.status, func.count(), due).join(Exam)
            .where(Exam.department_id == ctx.dept, a.status != "withdrawn").group_by(a.exam_id, a.status))
    for ident, state, total, expired in ctx.db.execute(stmt):
        counts[ident][state] += total - expired
        counts[ident]["submitted"] += expired
    cutoff = now - timedelta(days=60)
    recent = [e.id for e, _, _ in rows if papers.status(e, now) == "open" or
              (papers.status(e, now) == "closed" and papers.utc(e.closed_at or e.closes_at) >= cutoff)]
    pending = grading.pending_counts(ctx.db, recent, now)
    return [summary(ctx, e, name, count, counts[e.id], now, pending[e.id]) for e, name, count in rows]


def current_items(ctx, exam, lock=False):
    if lock:
        # 与导入按相同题号顺序锁定。等锁之后另起 SELECT，才能看见刚提交的新版本和审核。
        ctx.db.execute(select(ExamQuestion.id).join(ExamItem).where(ExamItem.exam_id == exam.id)
                       .order_by(ExamQuestion.code).with_for_update(of=ExamQuestion)).all()
    stmt = bank.current(ctx.dept).join(ExamItem, ExamItem.question_id == ExamQuestion.id).add_columns(ExamItem)
    return ctx.db.execute(stmt.where(ExamItem.exam_id == exam.id).order_by(None).order_by(ExamItem.position)).all()


def detail(ctx, exam):
    db, now = ctx.db, papers.utcnow()
    if exam.status == "draft":
        rows = [(item, v, r) for _, v, r, _, item in current_items(ctx, exam)]
        pending = 0
    else:
        stmt = (select(ExamItem, ExamQuestionVersion, ExamReview).select_from(ExamItem)
                .join(ExamQuestionVersion, ExamItem.version_id == ExamQuestionVersion.id)
                .join(ExamReview, ExamItem.review_id == ExamReview.id)
                .where(ExamItem.exam_id == exam.id).order_by(ExamItem.position))
        rows = db.execute(stmt).all()
        pending = grading.pending_counts(db, [exam.id], now, ((i, v) for i, v, _ in rows))[exam.id]
    items = []
    for item, v, review in rows:
        out = question(ctx, v, review)
        out.update(id=item.id, override=next(iter(item.override or {}), None))
        if ctx.can["answers"]:
            out.update(answer=grading.effective(item, v.content), original_answer=v.content["answer"],
                       explanation=v.content["explanation"], override_reason=item.override_reason)
        items.append(out)
    a = ExamAssignment
    stmt = (select(a, Worker, Team, papers.answered(a.id)).select_from(a).join(Worker).outerjoin(Team)
            .where(a.exam_id == exam.id).options(defer(a.option_order), defer(a.question_order)).order_by(a.id))
    people_list = [dict(worker_id=w.id, name=w.name, team_id=w.team_id, team=team_name(t), answered=n,
                        started_at=papers.utc(row.started_at), withdraw_reason=row.withdraw_reason,
                        **papers.progress(row, exam, now)) for row, w, t, n in db.execute(stmt)]
    counts = Counter(p["status"] for p in people_list)
    info = summary(ctx, exam, db.get(User, exam.created_by).full_name, len(items), counts, now, pending)
    return dict(info, items=items, team_ids=exam.team_ids, worker_ids=exam.worker_ids, people_list=people_list)


def get(ctx, ident, *, draft=False, revision=None, ended=False):
    exam = papers.lock_exam(ctx.db, ident, Exam.department_id == ctx.dept)
    if not exam:
        raise HTTPException(404, "exam not found")
    if draft and exam.status != "draft":
        raise HTTPException(409, "exam already published")
    if revision is not None and revision != exam.revision:
        raise HTTPException(409, "exam paper changed")
    allow = ("scheduled", "open", "closed") if ended else ("scheduled", "open")
    if not draft and papers.status(exam, papers.utcnow()) not in allow:
        raise HTTPException(409, "exam not open")
    return exam


@router.get("/{ident}")
def read(ident: int, ctx: Context = Depends(readable)):
    exam = ctx.db.scalar(select(Exam).where(Exam.id == ident, Exam.department_id == ctx.dept))
    if not exam:
        raise HTTPException(404, "exam not found")
    return detail(ctx, exam)


class Revision(BaseModel):
    revision: int


class Draft(BaseModel):
    title: bank.Text
    opens_at: datetime | None = None
    closes_at: datetime | None = None
    duration_min: int = Field(ge=1, le=600)
    pass_percent: int = Field(ge=0, le=100)
    show_answers: StrictBool = True
    shuffle_options: StrictBool = True
    shuffle_questions: StrictBool = False
    question_ids: list[int] = []
    team_ids: list[int] = []
    worker_ids: list[int] = []


class Edit(Draft, Revision):
    pass


def finish(ctx, exam, action, **extra):
    papers.log(ctx.db, exam.id, ctx.user.id, action, **extra)
    ctx.db.flush()
    result = detail(ctx, exam)
    ctx.db.commit()
    return result


def check_ids(ctx, model, ids):
    stmt = select(model.id).where(model.department_id == ctx.dept, model.id.in_(ids))
    if ids and set(ids) != set(ctx.db.scalars(stmt)):
        raise HTTPException(404, "exam not found")


def full_title(title):
    """空着的语言自动翻译。没翻成就空着（显示时用填了的那种），以后还能点「翻译」。要在锁试卷之前调用。"""
    names = title.model_dump()
    given = [v for v in names.values() if v]
    if not given:
        raise HTTPException(400, "exam title required")
    filled = translation_service.fill_names(names)
    return {k: v or ("" if filled[k] in given else translation_service.fit(filled[k], 100)) for k, v in names.items()}


def save(ctx, body, title, exam=None):
    db = ctx.db
    if len(set(body.question_ids)) != len(body.question_ids):
        raise HTTPException(400, "exam question invalid")
    check_ids(ctx, ExamQuestion, body.question_ids)
    check_ids(ctx, Team, body.team_ids)
    check_ids(ctx, Worker, body.worker_ids)
    if exam:
        action = "update"
        exam.revision += 1  # 只改题目顺序也要推进版本
        db.execute(delete(ExamItem).where(ExamItem.exam_id == exam.id))
    else:
        action = "create"
        exam = Exam(department_id=ctx.dept, created_by=ctx.user.id)
        db.add(exam)
    exam.title = title
    exam.opens_at, exam.closes_at = papers.utc(body.opens_at), papers.utc(body.closes_at)
    exam.duration_min, exam.pass_percent = body.duration_min, body.pass_percent
    exam.show_answers = body.show_answers
    exam.shuffle_options, exam.shuffle_questions = body.shuffle_options, body.shuffle_questions
    exam.team_ids, exam.worker_ids = list(dict.fromkeys(body.team_ids)), list(dict.fromkeys(body.worker_ids))
    db.flush()
    db.add_all(ExamItem(exam_id=exam.id, position=i, question_id=q) for i, q in enumerate(body.question_ids, 1))
    return finish(ctx, exam, action)


@router.post("")
def create(body: Draft, ctx: Context = Depends(scope)):
    return save(ctx, body, full_title(body.title))


@router.put("/{ident}")
def edit(ident: int, body: Edit, ctx: Context = Depends(scope)):
    title = full_title(body.title)
    return save(ctx, body, title, get(ctx, ident, draft=True, revision=body.revision))


@router.delete("/{ident}")
def remove(ident: int, revision: int, ctx: Context = Depends(scope)):
    exam = get(ctx, ident, draft=True, revision=revision)
    ctx.db.execute(delete(ExamItem).where(ExamItem.exam_id == ident))
    ctx.db.delete(exam)
    papers.log(ctx.db, ident, ctx.user.id, "delete")
    ctx.db.commit()
    return {"ok": True}


def assign(ctx, exam, worker_ids, team_ids=()):
    db = ctx.db
    target = Worker.id.in_(worker_ids) | Worker.team_id.in_(team_ids)
    rows = papers.roster(db, Worker.department_id == ctx.dept, Worker.is_active, target)
    a = ExamAssignment
    stmt = (select(a).where(a.exam_id == exam.id, a.worker_id.in_(worker_ids))
            .options(defer(a.option_order), defer(a.question_order)))
    existing = {row.worker_id: row for row in db.scalars(stmt)}
    added, skipped = [], []
    for w, u, perms in rows:
        row = existing.get(w.id)
        if row and row.status != "withdrawn":
            continue
        reason = papers.blocked(ctx.dept, w, u, perms)
        if reason:
            skipped.append(dict(worker_id=w.id, name=w.name, blocked=reason))
            continue
        if row:
            row.status, row.withdraw_reason = "assigned", None
        else:
            db.add(a(exam_id=exam.id, worker_id=w.id))
        added.append(w.id)
    return added, skipped


@router.post("/{ident}/publish")
def publish(ident: int, body: Revision, ctx: Context = Depends(scope)):
    exam = get(ctx, ident, draft=True, revision=body.revision)
    rows = current_items(ctx, exam, lock=True)
    if not rows:
        raise HTTPException(400, "exam needs questions")
    now = papers.utcnow()
    exam.opens_at = papers.utc(exam.opens_at) or now
    if not exam.closes_at or papers.utc(exam.closes_at) <= max(now, exam.opens_at):
        raise HTTPException(400, "exam time invalid")
    common = set(bank.LANGS)
    for q, v, review, _, item in rows:
        if q.status != "approved" or not review:
            raise HTTPException(400, "exam has unchecked questions")
        item.version_id, item.review_id = v.id, review.id
        common.intersection_update(review.approved_langs)
    if not common:
        raise HTTPException(400, "exam has no common language")
    added, skipped = assign(ctx, exam, exam.worker_ids, exam.team_ids)
    if not added:
        raise HTTPException(400, "exam needs people")
    exam.langs = [lang for lang in bank.LANGS if lang in common]
    # 单选、判断、多选、填空；同题型保持出卷的先后。先挪开再编号，不碰 (exam_id, position) 唯一约束。
    items = [item for _, _, _, _, item in sorted(rows, key=lambda r: papers.ORDER.index(r[1].content["type"]))]
    for start in (-len(items), 1):
        for i, item in enumerate(items, start):
            item.position = i
        ctx.db.flush()
    exam.status, exam.published_at = "published", now
    return finish(ctx, exam, "publish", worker_ids=added) | dict(skipped=skipped)


class ShowAnswers(Revision):
    show: StrictBool


@router.put("/{ident}/show-answers")
def show_answers(ident: int, body: ShowAnswers, ctx: Context = Depends(scope)):
    exam = get(ctx, ident, revision=body.revision, ended=True)
    if exam.show_answers == body.show:
        return detail(ctx, exam)
    exam.show_answers = body.show
    return finish(ctx, exam, "answers", show=body.show)


class People(BaseModel):
    worker_ids: list[int]


@router.post("/{ident}/people")
def add_people(ident: int, body: People, ctx: Context = Depends(scope)):
    exam = get(ctx, ident)
    check_ids(ctx, Worker, body.worker_ids)
    added, skipped = assign(ctx, exam, body.worker_ids)
    return finish(ctx, exam, "people", worker_ids=added) | dict(skipped=skipped)


@router.delete("/{ident}/people/{worker_id}")
def withdraw(ident: int, worker_id: int, reason: str = "", ctx: Context = Depends(scope)):
    exam = get(ctx, ident)
    a = ExamAssignment
    row = ctx.db.scalar(select(a).where(a.exam_id == ident, a.worker_id == worker_id).with_for_update())
    if not row or row.status == "withdrawn":
        raise HTTPException(404, "exam not found")
    if row.status != "assigned":
        raise HTTPException(409, "exam already started")
    if not reason.strip():
        raise HTTPException(400, "exam reason required")
    row.status, row.withdraw_reason = "withdrawn", reason.strip()
    return finish(ctx, exam, "withdraw", worker_id=worker_id, reason=row.withdraw_reason)


@router.post("/{ident}/close")
def close(ident: int, body: Revision, ctx: Context = Depends(scope)):
    exam = get(ctx, ident, revision=body.revision)
    papers.close(ctx.db, exam, ctx.user.id)
    ctx.db.flush()
    result = detail(ctx, exam)
    ctx.db.commit()
    return result
