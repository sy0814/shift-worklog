"""管理端成绩、盲改和本场标准答案。写入均先锁试卷。"""
from collections import Counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool, field_validator
from sqlalchemy import select
from sqlalchemy.orm import defer

from .. import (exam_bank as bank, exam_comments as comments, exam_excel, exam_grading as grading,
                exam_papers as papers, exam_suggest)
from ..models import Exam, ExamAssignment, ExamComment, ExamItem, ExamQuestionVersion, ExamRuling, Team, User, Worker
from ..translator import to_latin
from .exam_papers import Revision, finish, image_url, readable, team_name
from .exams import Context

router = APIRouter(prefix="/api/exams/papers", tags=["exams"])


def grader(ctx: Context = Depends(readable)):
    if not ctx.can["grade"]:
        raise HTTPException(404, "exam not found")
    return ctx


def paper(ctx, ident, write=False):
    dept = Exam.department_id == ctx.dept
    exam = (papers.lock_exam(ctx.db, ident, dept) if write else
            ctx.db.scalar(select(Exam).where(Exam.id == ident, dept)))
    if not exam:
        raise HTTPException(404, "exam not found")
    if exam.status == "draft":
        raise HTTPException(409, "exam not open")
    return exam


def result_item(ctx, q, sheet):
    data = q.data
    result = dict(id=q.id, no=q.no, code=data["code"], type=q.kind, stem=data["stem"], options=data["options"],
                  category=data["category"], image_url=image_url(ctx, q.version),
                  value=sheet.values.get(q.id), state=sheet.states[q.id])
    if ctx.can["answers"]:
        result.update(answer=q.answer, explanation=data["explanation"])
    return result


def results(ctx, exam, worker_id=None, export=False):
    db, now = ctx.db, papers.utcnow()
    a, c = ExamAssignment, ExamComment
    stmt = (select(a, Worker, Team, c, User.full_name).select_from(a).join(Worker).outerjoin(Team)
            .outerjoin(c, c.assignment_id == a.id).outerjoin(User, User.id == c.edited_by)
            .where(a.exam_id == exam.id, a.status != "withdrawn")
            .options(defer(a.option_order), defer(a.question_order)).order_by(a.id))
    if worker_id is not None:
        stmt = stmt.where(a.worker_id == worker_id)
    rows = db.execute(stmt).all()
    if worker_id is not None and not rows:
        raise HTTPException(404, "exam not found")
    progress = {row.id: papers.progress(row, exam, now) for row, *_ in rows}
    ids = [i for i, p in progress.items() if p["status"] == "submitted"]
    batch = grading.Batch(db, [exam.id], ids)
    on = comments.available(db)
    stats = {q.id: dict(id=q.id, code=q.data["code"], stem=q.data["stem"], category=q.data["category"],
                        type=q.kind, void=q.void, answered=0, correct=0, wrong=0, pending=0)
             for q in batch.questions[exam.id]}
    people, scores = [], []
    for row, worker, team, comment, editor in rows:
        p = progress[row.id]
        sheet = batch.sheet(exam, row.id) if p["status"] == "submitted" else None
        info = comments.describe(comment, sheet, on, editor)
        person = dict(worker_id=worker.id, name=worker.name, team_id=worker.team_id, team=team_name(team),
                      started_at=papers.utc(row.started_at), **p, score=sheet.score if sheet else None,
                      by_category=sheet.by_category if sheet else [], comment_status=info["status"])
        if worker_id is not None:
            items = [result_item(ctx, q, sheet) for q in sheet.questions] if sheet else []
            return dict(person, comment=info, answers_visible=ctx.can["answers"], items=items)
        if export:
            person["comment"] = comments.visible(info)["text"]
        people.append(person)
        if sheet:
            scores.append(sheet.score)
            for ident, state in sheet.states.items():
                item = stats[ident]
                item["answered"] += ident in sheet.values
                if state != "void":
                    item["wrong" if state == "blank" else state] += 1
    passed = Counter(s["passed"] for s in scores)
    summary = dict(submitted=len(scores), absent=sum(p["status"] == "absent" for p in people),
                   passed=passed[True], failed=passed[False], undecided=passed[None],
                   average=round(sum(s["percent"] for s in scores) / len(scores), 1) if scores else None)
    return dict(summary=summary, people=people, items=list(stats.values()))


@router.get("/{ident}/results")
def listing(ident: int, ctx: Context = Depends(readable)):
    return results(ctx, paper(ctx, ident))


@router.get("/{ident}/results/{worker_id}")
def person(ident: int, worker_id: int, ctx: Context = Depends(readable)):
    return results(ctx, paper(ctx, ident), worker_id)


@router.get("/{ident}/results.xlsx")
def export(ident: int, lang: Literal["zh", "sr", "en"] = "zh", ctx: Context = Depends(readable)):
    data = results(ctx, paper(ctx, ident), export=True)
    content = exam_excel.results(data, lang)
    papers.log(ctx.db, ident, ctx.user.id, "export")
    ctx.db.commit()
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="results.xlsx"'})


class Rule(BaseModel):
    item_id: int
    value: object
    correct: StrictBool


class BatchRules(BaseModel):
    rulings: list[Rule] = Field(min_length=1, max_length=500)


def apply_rules(ctx, questions, values, rulings, now):
    # 校验原文确实有人交过，按归一化写法裁定。同一组可能有多种原文。
    by_id = {q.id: q for q in questions}
    submitted = {(item, tuple(v)) for sheet in values for item, v in sheet.items()}
    for body in rulings:
        q, value = by_id.get(body.item_id), body.value
        if (not q or not isinstance(value, list) or not all(isinstance(s, str) for s in value)
                or (q.id, tuple(value)) not in submitted or q.state(value, auto_only=True) != "pending"):
            raise HTTPException(400, "exam value invalid")
    for body in rulings:
        q, key = by_id[body.item_id], grading.answer_key(body.value)
        rule = q.rulings.get(key)
        if rule is None:
            rule = q.rulings[key] = ExamRuling(item_id=q.id, answer_key=key)
            ctx.db.add(rule)
        rule.value, rule.correct, rule.ruled_by, rule.ruled_at = body.value, body.correct, ctx.user.id, now


def review(ctx, exam, rulings=(), generated=None):
    db, now = ctx.db, papers.utcnow()
    ids = select(ExamAssignment.id).where(ExamAssignment.exam_id == exam.id, grading.submitted(now))
    batch = grading.Batch(db, [exam.id], ids, blanks_only=True)
    questions = batch.questions[exam.id]
    if rulings:
        apply_rules(ctx, questions, batch.values.values(), rulings, now)
    suggestions = exam_suggest.for_review(db, questions, generated)
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(
        select(ExamRuling.ruled_by).join(ExamItem).where(ExamItem.exam_id == exam.id)))).all())
    names[ctx.user.id] = ctx.user.full_name
    result, left = [], 0
    for q in questions:
        groups = {}
        for values in batch.values.values():
            value = values.get(q.id)
            if q.state(value, auto_only=True) != "pending":
                continue
            key = grading.answer_key(value)
            group = groups.setdefault(key, dict(value=value, count=0))
            group["count"] += 1
        if not groups:
            continue
        for key, group in groups.items():
            rule = q.rulings.get(key)
            suggestion = suggestions.get((q.id, key))
            if not rule and not suggestion:
                left += 1
            group.update(state=q.state(group["value"]), ruled_by=names[rule.ruled_by] if rule else None,
                         ruled_at=papers.utc(rule.ruled_at) if rule else None, suggestion=suggestion)
        answers = sorted(groups.values(), key=lambda g: (g["state"] != "pending", g["value"]))
        result.append(dict(item_id=q.id, no=q.no, code=q.data["code"], stem=q.data["stem"], answer=q.answer,
                           explanation=q.data["explanation"], image_url=image_url(ctx, q.version), answers=answers))
    result.sort(key=lambda r: r["answers"][0]["state"] != "pending")
    return dict(items=result, ai=dict(available=comments.available(db), left=left))


@router.get("/{ident}/review")
def read_review(ident: int, ctx: Context = Depends(grader)):
    return review(ctx, paper(ctx, ident))


def rule_and_log(ctx, ident, rulings, **extra):
    result = review(ctx, paper(ctx, ident, True), rulings)
    papers.log(ctx.db, ident, ctx.user.id, "rule", **extra)
    ctx.db.commit()
    return result


@router.post("/{ident}/review")
def rule(ident: int, body: Rule, ctx: Context = Depends(grader)):
    return rule_and_log(ctx, ident, [body], item_id=body.item_id)


@router.post("/{ident}/review/batch")
def rule_batch(ident: int, body: BatchRules, ctx: Context = Depends(grader)):
    ids = sorted({r.item_id for r in body.rulings})
    return rule_and_log(ctx, ident, body.rulings, item_ids=ids, count=len(body.rulings))


@router.post("/{ident}/review/suggest")
def suggest(ident: int, ctx: Context = Depends(grader)):
    result = review(ctx, paper(ctx, ident))
    if not result["ai"]["available"]:
        raise HTTPException(409, "exam comments off")
    if not result["ai"]["left"]:
        return result
    messages, targets = exam_suggest.prepare(ctx.db, ctx.dept, result["items"])
    ctx.db.rollback()  # 结束只读事务，调模型期间不持有连接或锁。
    try:
        generated = exam_suggest.generate(messages, targets)
    except Exception:
        raise HTTPException(502, "exam suggest failed") from None
    result = review(ctx, paper(ctx, ident, True), generated=generated)
    ctx.db.commit()
    return result


class Key(Revision):
    answer: object = None
    void: StrictBool = False
    reason: str = ""


@router.put("/{ident}/items/{item_id}/key")
def change_key(ident: int, item_id: int, body: Key, ctx: Context = Depends(grader)):
    exam = paper(ctx, ident, True)
    if exam.revision != body.revision:
        raise HTTPException(409, "exam paper changed")
    if not body.reason.strip():
        raise HTTPException(400, "exam reason required")
    row = ctx.db.execute(select(ExamItem, ExamQuestionVersion).join(ExamQuestionVersion)
                         .where(ExamItem.exam_id == ident, ExamItem.id == item_id)).one_or_none()
    if not row:
        raise HTTPException(404, "exam not found")
    item, v = row
    override = None
    if "answer" in body.model_fields_set:
        data = v.content | dict(answer=body.answer)
        if body.void or not bank.valid_answer(data):
            raise HTTPException(400, "exam answer required")
        answer = body.answer
        if data["type"] == "blank":
            if len(answer) != len(v.content["answer"]):
                raise HTTPException(400, "exam answer required")
            answer = [[to_latin(s.strip()) for s in group] for group in answer]
        elif data["type"] == "multi":
            answer = sorted(answer)
        override = dict(answer=answer)
    elif body.void:
        others = select(ExamItem.override).where(ExamItem.exam_id == ident, ExamItem.id != item_id)
        if all(o and o.get("void") for o in ctx.db.scalars(others)):
            raise HTTPException(400, "exam needs questions")
        override = dict(void=True)
    item.override, item.override_reason = override, body.reason.strip()
    item.override_by, item.override_at = ctx.user.id, papers.utcnow()
    exam.revision += 1
    return finish(ctx, exam, "key", item_id=item_id, reason=item.override_reason)


class Manual(BaseModel):
    text: bank.Text

    @field_validator("text")
    @classmethod
    def check_text(cls, text):
        if any(len(s) > 4000 or "\x00" in s for s in text.model_dump().values()):
            raise ValueError("exam comment invalid")
        return text


@router.put("/{ident}/results/{worker_id}/comment")
def edit_comment(ident: int, worker_id: int, body: Manual, ctx: Context = Depends(grader)):
    db, exam = ctx.db, paper(ctx, ident, True)
    a, now = ExamAssignment, papers.utcnow()
    row = db.scalar(select(a).where(a.exam_id == ident, a.worker_id == worker_id, a.status != "withdrawn"))
    if not row:
        raise HTTPException(404, "exam not found")
    if papers.progress(row, exam, now)["status"] != "submitted":
        raise HTTPException(409, "exam not finished")
    comment = db.get(ExamComment, row.id)
    if not comment:
        comment = ExamComment(assignment_id=row.id)
        db.add(comment)
    text = body.text.model_dump()
    comment.manual = text if any(text.values()) else None
    comment.edited_by, comment.edited_at, comment.updated_at = ctx.user.id, now, now
    if comment.status == "running":
        comment.status = "queued"
    papers.log(db, ident, ctx.user.id, "comment", worker_id=worker_id)
    db.flush()
    result = results(ctx, exam, worker_id)
    db.commit()
    return result


class Retry(BaseModel):
    worker_ids: list[int] | None = None


@router.post("/{ident}/comments/retry")
def retry(ident: int, body: Retry, ctx: Context = Depends(grader)):
    exam, now = paper(ctx, ident, True), papers.utcnow()
    if papers.status(exam, now) != "closed":
        raise HTTPException(409, "exam not closed")
    if not comments.available(ctx.db):
        raise HTTPException(409, "exam comments off")
    count = comments.retry(ctx.db, exam, body.worker_ids, now)
    ctx.db.commit()
    return dict(queued=count)
