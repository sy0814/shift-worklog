"""车间题库和答案审核。"""
from dataclasses import dataclass

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError
from starlette.datastructures import MutableHeaders

from .. import audit, exam_bank as bank, exam_comments, exam_excel, llm_config, permissions, security
from ..db import get_db
from ..departments import get_dept
from ..models import AppSetting, ExamImage, ExamQuestion, User
from ..security import get_current_user

router = APIRouter(prefix="/api/exams", tags=["exams"])


class NoStore:
    """包括鉴权、校验失败的响应。"""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def send_private(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        private = scope["type"] == "http" and scope["path"].startswith(router.prefix)
        await self.app(scope, receive, send_private if private else send)


@dataclass
class Context:
    db: Session
    user: User
    dept: int
    can: dict

    def get(self, ident, version=None):
        return bank.get(self.db, self.dept, ident, version)

    def save(self, entry, data, image, *, blob=None, **kw):
        try:
            if blob:
                bank.store_image(self.db, image, blob)
            ident = bank.save(self.db, self.user, self.dept, entry, data, image, **kw)
            self.db.flush()
            result = self.get(ident).output(self.user.id)
            self.db.commit()
            return result
        except (StaleDataError, IntegrityError):
            self.db.rollback()
            raise HTTPException(409, "exam question changed") from None


def allowed(request, db, user, dept, perm="exam.manage", *others):
    if dept is None:
        raise HTTPException(400, "department required")
    who = permissions.who(db, user)
    if (not any(who.dept_ok(key, dept) for key in (perm, *others))
            or request.headers.get("X-Department", str(dept)) != str(dept)):
        raise HTTPException(404, "exam not found")
    grade = who.dept_ok("exam.grade", dept)
    return Context(db, user, dept, dict(assign=who.dept_ok("exam.assign", dept), grade=grade,
                                       answers=grade or who.dept_ok("exam.manage", dept)))


def scope(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user),
          dept: int | None = Depends(get_dept)):
    return allowed(request, db, user, dept)


@dataclass
class Filters:
    q: str = ""
    category: str = ""
    type: str = ""
    difficulty: str = ""
    status: str = ""
    answer: str = ""
    image: bool | None = None
    warn: bool = False

    def matches(self, entry):
        data = entry.snapshot.content
        if self.q:
            needle = self.q.strip().casefold()
            if not any(needle in value.casefold() for value in (data["code"], *data["stem"].values())):
                return False
        if self.category and self.category not in data["category"].values():
            return False
        if self.type and self.type != data["type"]:
            return False
        if self.difficulty and self.difficulty != data["difficulty"]:
            return False
        if self.status and self.status != entry.question.status:
            return False
        if self.answer == "none" and data["answer"] is not None:
            return False
        if self.image is not None and self.image != bool(entry.snapshot.image):
            return False
        return not self.warn or bool(bank.warnings(data, entry.snapshot.image))


def _entries(ctx):
    for row in ctx.db.execute(bank.current(ctx.dept).execution_options(yield_per=200)):
        yield bank.Entry(*row)


@router.get("/questions")
def questions(page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=500),
              filters: Filters = Depends(), ctx: Context = Depends(scope)):
    counts = dict(all=0, draft=0, approved=0, disabled=0, no_answer=0)
    categories = {}
    items = []
    total = 0
    for entry in _entries(ctx):
        data = entry.snapshot.content
        counts["all"] += 1
        counts[entry.question.status] += 1
        counts["no_answer"] += int(data["answer"] is None)
        cat = data["category"]
        if any(cat.values()):
            categories.setdefault(cat["en"] or cat["sr"] or cat["zh"], cat)
        if filters.matches(entry):
            if (page - 1) * size <= total < page * size:
                items.append(entry.output(ctx.user.id))
            total += 1
    return dict(items=items, total=total, counts=counts, categories=[categories[k] for k in sorted(categories)])


@router.get("/questions/{ident}")
def question(ident: int, ctx: Context = Depends(scope)):
    return ctx.get(ident).output(ctx.user.id)


class Version(BaseModel):
    version: int


class Edit(bank.Question, Version):
    pass


class Approval(Version):
    langs: list[str]
    confirm_all_correct: StrictBool = False


@router.post("/questions")
def create(body: bank.Question, ctx: Context = Depends(scope)):
    data = bank.normalize(body)
    if ctx.db.scalar(bank.current(ctx.dept).where(ExamQuestion.code == data["code"])):
        raise HTTPException(409, "exam code exists")
    return ctx.save(None, data, None)


@router.put("/questions/{ident}")
def edit(ident: int, body: Edit, ctx: Context = Depends(scope)):
    entry = ctx.get(ident, body.version)
    data = bank.normalize(body, entry.snapshot.content.get("answer_in_options", False))
    if data["code"] != entry.question.code and ctx.db.scalar(bank.current(ctx.dept).where(ExamQuestion.code == data["code"])):
        raise HTTPException(409, "exam code exists")
    return ctx.save(entry, data, entry.snapshot.image)


@router.post("/questions/{ident}/approve")
def approve(ident: int, body: Approval, ctx: Context = Depends(scope)):
    entry = ctx.get(ident, body.version)
    if entry.question.status == "disabled":
        raise HTTPException(400, "exam question disabled")
    v = entry.snapshot
    langs = bank.check_review(v.content, body.langs, body.confirm_all_correct)
    return ctx.save(entry, v.content, v.image, action="approve", langs=langs)


class Picked(Version):
    id: int


class BulkApproval(BaseModel):
    questions: list[Picked] = Field(min_length=1, max_length=10000)
    langs: list[str]
    confirm_all_correct: StrictBool = False


@router.post("/questions/approve")
def approve_many(body: BulkApproval, ctx: Context = Depends(scope)):
    """批量核对：不合格的跳过并说明原因。每题只记它有完整译文的语言，之前核对过的语言保留。"""
    if not body.langs or any(l not in bank.LANGS for l in body.langs):
        raise HTTPException(400, "exam translation incomplete")
    versions = {p.id: p.version for p in body.questions}
    approved, skipped = 0, []
    try:
        for entry in list(_entries(ctx)):   # 按题号顺序，和导入的加锁顺序一致
            q, v = entry.question, entry.snapshot
            version = versions.pop(q.id, None)
            if version is None:
                continue
            langs = [l for l in body.langs if bank.complete(v.content, l)]
            reason = ("changed" if version != q.revision else "disabled" if q.status == "disabled" else
                      "no_answer" if not bank.valid_answer(v.content) else "no_langs" if not langs else
                      "all_correct" if bank.all_correct(v.content) and not body.confirm_all_correct else None)
            if reason:
                skipped.append(dict(id=q.id, code=q.code, reason=reason))
                continue
            before = entry.review.approved_langs if entry.review and q.status == "approved" else []
            langs = bank.check_review(v.content, [*{*langs, *before}], body.confirm_all_correct)
            if langs != before:
                bank.save(ctx.db, ctx.user, ctx.dept, entry, v.content, v.image, action="approve", langs=langs)
            approved += 1
        if versions:
            raise HTTPException(404, "exam not found")
        ctx.db.commit()
    except StaleDataError:
        ctx.db.rollback()
        raise HTTPException(409, "exam question changed") from None
    return dict(approved=approved, skipped=skipped)


@router.post("/questions/{ident}/disable")
def disable(ident: int, body: Version, ctx: Context = Depends(scope)):
    entry = ctx.get(ident, body.version)
    return ctx.save(entry, entry.snapshot.content, entry.snapshot.image, action="disable")


@router.post("/questions/{ident}/enable")
def enable(ident: int, body: Version, ctx: Context = Depends(scope)):
    entry = ctx.get(ident, body.version)
    if entry.question.status != "disabled":
        return entry.output(ctx.user.id)
    return ctx.save(entry, entry.snapshot.content, entry.snapshot.image, action="enable")


@router.post("/questions/{ident}/image")
def upload(ident: int, file: UploadFile, version: int = Form(), ctx: Context = Depends(scope)):
    entry = ctx.get(ident, version)
    digest, blob = bank.picture(file.file.read(bank.MAX_IMAGE + 1))
    return ctx.save(entry, entry.snapshot.content, digest, blob=blob)


@router.delete("/questions/{ident}/image")
def remove_image(ident: int, version: int, ctx: Context = Depends(scope)):
    entry = ctx.get(ident, version)
    return ctx.save(entry, entry.snapshot.content, None)


def image_user(request, db, t, path):
    claims = security.exam_image_claims(t, path)
    user = db.get(User, claims["uid"])
    if not user or not user.is_active or user.must_change_password:
        raise HTTPException(404, "exam not found")
    # <img> 不带 Authorization；如果请求另带登录凭据，必须是同一账号。
    if "authorization" in request.headers:
        scheme, _, token = request.headers["authorization"].partition(" ")
        try:
            if scheme.lower() != "bearer" or get_current_user(request, token, db).id != user.id:
                raise HTTPException(404, "exam not found")
        except HTTPException:
            raise HTTPException(404, "exam not found") from None
    return user, claims


@router.get("/questions/{ident}/image")
def image(ident: int, request: Request, t: str = "", db: Session = Depends(get_db)):
    user, claims = image_user(request, db, t, f"questions/{ident}")
    ctx = allowed(request, db, user, claims["dept"])
    digest = ctx.get(ident).snapshot.image
    if not digest or digest != claims["image"]:
        raise HTTPException(404, "exam not found")
    return Response(db.get(ExamImage, digest).data, media_type="image/png")


class ImportCommit(BaseModel):
    token: str = Field(max_length=36)


@router.post("/import/preview")
def preview(file: UploadFile, ctx: Context = Depends(scope)):
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "exam excel invalid")
    return exam_excel.preview(ctx.db, ctx.user, ctx.dept, file.file.read(exam_excel.MAX_FILE + 1))


@router.post("/import/commit")
def commit(body: ImportCommit, ctx: Context = Depends(scope)):
    try:
        return exam_excel.commit(ctx.db, ctx.user, ctx.dept, body.token)
    except (IntegrityError, OperationalError, StaleDataError):
        ctx.db.rollback()
        raise HTTPException(409, "exam import changed") from None


@router.get("/export")
def export(filters: Filters = Depends(), ctx: Context = Depends(scope)):
    content = exam_excel.export(ctx.db, (e for e in _entries(ctx) if filters.matches(e)))
    audit.log(ctx.db, user_id=ctx.user.id, action="export", entity="exam_question", entity_id=ctx.dept)
    ctx.db.commit()
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="questions.xlsx"'})


class Settings(BaseModel):
    ai_comments: StrictBool


@router.get("/settings")
def settings(db: Session = Depends(get_db), _: User = Depends(security.require_company_admin)):
    return dict(ai_comments=exam_comments.enabled(db), configured=llm_config.current().configured)


@router.put("/settings")
def save_settings(body: Settings, db: Session = Depends(get_db), user: User = Depends(security.require_company_admin)):
    old = exam_comments.enabled(db)
    db.merge(AppSetting(key=exam_comments.KEY, value=body.ai_comments))
    audit.log(db, user_id=user.id, action="update", entity="exam_settings", entity_id=exam_comments.KEY,
              old=old, new=body.ai_comments)
    db.commit()
    return body
