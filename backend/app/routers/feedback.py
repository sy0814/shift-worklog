"""意见反馈：每个登录的人都能提交和看自己的；看全部、改状态、回复只给系统管理员。"""

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, translation_service, translator
from ..config import get_settings
from ..db import get_db
from ..departments import get_dept
from ..images import InvalidImage, process_spare_photo
from ..models import Feedback, FeedbackPhoto, User, utcnow
from ..schemas import Lang, Trilingual, UTCDateTime
from ..security import feedback_photo_url, get_current_user, require_company_admin, verify_feedback_photo_token

router = APIRouter(prefix="/api/feedback", tags=["feedback"])
MAX_PHOTOS = 5
MAX_PHOTO = 20 * 1024 * 1024
MINE = 50  # 「我的反馈」最多列最近多少条
Kind = Literal["problem", "suggestion"]
Status = Literal["new", "doing", "done", "declined"]


class FeedbackOut(BaseModel):
    id: int
    kind: Kind
    status: Status
    content: Trilingual
    content_lang: str
    reply: Trilingual
    reply_lang: str | None
    page: str
    device: str
    department_id: int | None
    author: str
    created_at: UTCDateTime
    handled_by: str | None
    handled_at: UTCDateTime | None
    photos: list[str]


class FeedbackAdminOut(FeedbackOut):
    user_agent: str


class FeedbackPage(BaseModel):
    items: list[FeedbackAdminOut]
    total: int
    counts: dict[str, int]  # 每种状态多少条（按类型筛选后的）


class FeedbackPatch(BaseModel):
    status: Status | None = None
    reply: str | None = Field(default=None, max_length=5000)  # 空字符串 = 删掉回复
    lang: Lang = "zh"  # 写回复时的界面语言（原文语言以模型判断为准）


def _tri(x: Feedback, field: str) -> Trilingual:
    return Trilingual(**{lang: getattr(x, f"{field}_{lang}") for lang in translator.LANGS})


def _out(db: Session, rows: list[Feedback]) -> list[dict]:
    photos: dict[int, list[str]] = {}
    for p in db.scalars(select(FeedbackPhoto).where(FeedbackPhoto.feedback_id.in_([x.id for x in rows]))
                        .order_by(FeedbackPhoto.id)):
        photos.setdefault(p.feedback_id, []).append(feedback_photo_url(p.id))
    uids = {x.created_by for x in rows} | {x.handled_by for x in rows if x.handled_by}
    names = {u.id: u.full_name or u.username for u in db.scalars(select(User).where(User.id.in_(uids)))}
    return [dict(id=x.id, kind=x.kind, status=x.status, content=_tri(x, "content"), content_lang=x.content_lang,
                 reply=_tri(x, "reply"), reply_lang=x.reply_lang, page=x.page, device=x.device,
                 user_agent=x.user_agent, department_id=x.department_id, author=names.get(x.created_by, ""),
                 created_at=x.created_at, handled_by=names.get(x.handled_by), handled_at=x.handled_at,
                 photos=photos.get(x.id, []))
            for x in rows]


def _existing(db: Session, client_id: str, user: User) -> dict | None:
    """同一条重复提交（第一次其实成功了、手机没收到回应）：直接返回那一条。"""
    x = db.scalar(select(Feedback).where(Feedback.client_id == client_id))
    if x is None:
        return None
    if x.created_by != user.id:
        raise HTTPException(409, "client_id already used")
    return _out(db, [x])[0]


@router.post("", response_model=FeedbackOut, status_code=201)
def create(kind: Kind = Form(), content: str = Form(max_length=5000), lang: Lang = Form(),
           client_id: str = Form(pattern=r"^[0-9a-fA-F-]{36}$"),
           page: str = Form(default="/", max_length=2000, pattern=r"^/"),
           device: Literal["computer", "phone", "app"] = Form(default="computer"),
           files: list[UploadFile] = File(default=[]),
           user_agent: str = Header(default=""),
           db: Session = Depends(get_db), user: User = Depends(get_current_user),
           dept: int | None = Depends(get_dept)):
    text = content.strip()
    if not text:
        raise HTTPException(422, "content is empty")
    if lang == "sr":
        text = translator.to_latin(text)
    if (old := _existing(db, client_id, user)) is not None:
        return old
    if len(files) > MAX_PHOTOS:
        raise HTTPException(422, "too many feedback photos")

    root = Path(get_settings().upload_dir)
    paths: list[str] = []
    try:
        for f in files:
            data = f.file.read(MAX_PHOTO + 1)
            if len(data) > MAX_PHOTO:
                raise HTTPException(413, "file too large")
            try:
                paths.append(process_spare_photo(data, root, "feedback"))
            except InvalidImage:
                raise HTTPException(400, "not a supported image") from None
        x = Feedback(client_id=client_id, kind=kind, status="new", content_lang=lang, page=page[:300], device=device,
                     user_agent=user_agent[:300], department_id=dept, created_by=user.id)
        setattr(x, f"content_{lang}", text)
        db.add(x)
        db.flush()
        db.add_all(FeedbackPhoto(feedback_id=x.id, path=p) for p in paths)
        audit.log(db, user_id=user.id, action="create", entity="feedback", entity_id=x.id,
                  new={"kind": kind, "photos": len(paths)})
        db.commit()
    except Exception as e:
        db.rollback()
        for p in paths:  # 没存成：已经写到硬盘的图片不留下
            (root / p).unlink(missing_ok=True)
        if isinstance(e, IntegrityError) and (old := _existing(db, client_id, user)) is not None:
            return old
        raise
    translation_service.enqueue_feedback(x.id)
    db.refresh(x)
    return _out(db, [x])[0]


@router.get("/mine", response_model=list[FeedbackOut])
def mine(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _out(db, list(db.scalars(select(Feedback).where(Feedback.created_by == user.id)
                                    .order_by(Feedback.id.desc()).limit(MINE))))


@router.get("", response_model=FeedbackPage)
def list_all(status: Status | None = None, kind: Kind | None = None,
             limit: int = Query(default=30, ge=1, le=200), offset: int = Query(default=0, ge=0),
             db: Session = Depends(get_db), _: User = Depends(require_company_admin)):
    where = [Feedback.kind == kind] if kind else []
    counts = dict.fromkeys(("new", "doing", "done", "declined"), 0)
    counts |= dict(db.execute(select(Feedback.status, func.count()).where(*where).group_by(Feedback.status)).all())
    total = counts[status] if status else sum(counts.values())
    if status:
        where.append(Feedback.status == status)
    rows = list(db.scalars(select(Feedback).where(*where).order_by(Feedback.id.desc()).limit(limit).offset(offset)))
    return {"items": _out(db, rows), "total": total, "counts": counts}


@router.patch("/{fid:int}", response_model=FeedbackAdminOut)
def handle(fid: int, body: FeedbackPatch, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    x = db.get(Feedback, fid, with_for_update=True)
    if x is None:
        raise HTTPException(404, "feedback not found")
    changed = False
    if body.status:
        changed = audit.log_changes(db, x, {"status": body.status}, user_id=admin.id, entity="feedback", entity_id=x.id)
    if body.reply is not None:
        text = body.reply.strip()
        if body.lang == "sr":
            text = translator.to_latin(text)
        old = getattr(x, f"reply_{x.reply_lang}") if x.reply_lang else None
        # 没动过的回复不重新翻译（管理员看到的可能是译文，所以三列里有一列一样就算没改）
        if text not in {getattr(x, f"reply_{lang}") or "" for lang in translator.LANGS} or (not text and old):
            for lang in translator.LANGS:
                setattr(x, f"reply_{lang}", None)
            x.reply_lang = body.lang if text else None
            if text:
                setattr(x, f"reply_{body.lang}", text)
            x.translation_status, x.translation_attempts = "pending", 0
            audit.log(db, user_id=admin.id, action="update", entity="feedback", entity_id=x.id, field="reply",
                      old=old, new=text or None)
            changed = True
    if changed:
        x.handled_by, x.handled_at = admin.id, utcnow()
        db.commit()
        translation_service.enqueue_feedback(x.id)
        db.refresh(x)
    return _out(db, [x])[0]


@router.get("/photos/{pid:int}", include_in_schema=False)
def photo(pid: int, t: str, db: Session = Depends(get_db)):
    row = db.get(FeedbackPhoto, pid)
    if row is None or not verify_feedback_photo_token(t, pid):
        raise HTTPException(404)
    path = Path(get_settings().upload_dir) / row.path
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=43200"})
