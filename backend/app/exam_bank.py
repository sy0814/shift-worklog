"""题库读写、答案和审核规则。手工编辑与 Excel 共用相同的规范化和版本逻辑。"""
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import timezone
from typing import Literal

from fastapi import HTTPException
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, StrictBool, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from . import audit, security
from .models import ExamImage, ExamQuestion, ExamQuestionVersion, ExamReview, User, utcnow
from .translator import to_latin

LANGS = ("en", "sr", "zh")
MAX_IMAGE = 12 * 1024 * 1024
MAX_PIXELS = 16_000_000


class Text(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    en: str = ""
    sr: str = ""
    zh: str = ""

    @field_validator("*")
    @classmethod
    def newlines(cls, value):
        return value.replace("\r\n", "\n").replace("\r", "\n")

    @field_validator("sr")
    @classmethod
    def latin(cls, value):
        return to_latin(value)


class Option(Text):
    key: str


class Question(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    code: str
    category: Text = Text()
    stem: Text
    type: Literal["single", "multi", "tf", "blank"]
    difficulty: Literal["easy", "medium", "hard"] | None = None
    options: list[Option] = []
    answer: str | StrictBool | list[str] | list[list[str]] | None = None
    explanation: Text = Text()
    note: str = ""
    group: str = ""   # 同组的题随机抽题时最多抽到一道

    @field_validator("note")
    @classmethod
    def latin(cls, value):
        return to_latin(value.replace("\r\n", "\n").replace("\r", "\n"))


def valid_choice(kind, answer, keys):
    match kind:
        case "tf":
            return isinstance(answer, bool)
        case "single":
            return isinstance(answer, str) and answer in keys
        case "multi":
            return (isinstance(answer, list) and bool(answer)
                    and all(isinstance(k, str) and k in keys for k in answer)
                    and len(set(answer)) == len(answer))


def valid_answer(data):
    answer = data["answer"]
    if data["type"] == "blank":
        def valid(s):
            return isinstance(s, str) and s.strip() and not any(x in s for x in ("\x00", "\n", "\r", "||"))

        return (isinstance(answer, list) and bool(answer)
                and all(isinstance(g, list) and g and all(map(valid, g)) for g in answer))
    return valid_choice(data["type"], answer, {o["key"] for o in data["options"]})


def normalize(body: Question, answer_in_options=False):
    data = body.model_dump(exclude={"version"})
    if (not data["code"] or len(data["code"]) > 100 or len(data["code"].splitlines()) > 1
            or len(data["group"]) > 50 or len(data["group"].splitlines()) > 1 or not any(data["stem"].values())):
        raise HTTPException(400, "exam question invalid")
    if not data["group"]:
        del data["group"]   # 不分组就不存，旧题重新导入时内容不变
    options = data["options"]
    if data["type"] in ("tf", "blank"):
        answer_in_options |= any(o[l] for o in options for l in LANGS)
        data["options"] = []
    else:
        keys = [o["key"] for o in options]
        if (len(set(keys)) != len(keys) or len(keys) < 2
                or any(not re.fullmatch("[A-Z]", key) for key in keys)
                or any(not any(o[l] for l in LANGS) for o in options)
                or any(re.search(r"\n[A-Z]\.\s", o[l]) for o in options for l in LANGS)):
            raise HTTPException(400, "exam options invalid")
        options.sort(key=lambda o: o["key"])
    if data["type"] == "blank" and answer_in_options:
        data["answer_in_options"] = True
    answer = data["answer"]
    if answer in ("", []):
        data["answer"] = None
    elif answer is not None:
        if not valid_answer(data):
            raise HTTPException(400, "exam answer required")
        if data["type"] == "multi":
            answer.sort()
        if data["type"] == "blank":
            data["answer"] = [[to_latin(s) for s in group] for group in answer]
    # 标准表每个语种的选项、整组答案各占一个 Excel 单元格。
    texts = [data["code"], data["note"], data.get("group", ""), *data["category"].values(), *data["stem"].values(),
             *data["explanation"].values(), answer_text(data)]
    for lang in LANGS:
        texts.append(options_text(data, lang))
    if any(len(t) > 32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", t) for t in texts):
        raise HTTPException(400, "exam question invalid")
    return data


def options_text(data, lang):
    return "\n".join(f"{o['key']}. {o[lang]}" for o in data["options"] if o[lang])


def answer_text(data):
    answer = data["answer"]
    if answer is None:
        return ""
    if data["type"] == "blank":
        return "\n".join(" || ".join(g) for g in answer)
    if data["type"] == "multi":
        return ",".join(answer)
    return str(answer).upper()


def complete(data, lang):
    return data["stem"][lang] and all(o[lang] for o in data["options"])


def all_correct(data):
    return data["type"] == "multi" and data["answer"] is not None and len(data["answer"]) == len(data["options"])


def check_review(data, langs, confirm_all_correct):
    if not valid_answer(data):
        raise HTTPException(400, "exam answer required")
    if not langs or any(l not in LANGS or not complete(data, l) for l in langs):
        raise HTTPException(400, "exam translation incomplete")
    if all_correct(data) and not confirm_all_correct:
        raise HTTPException(400, "exam all options correct")
    return [l for l in LANGS if l in langs]


def warnings(data, image):
    result = []
    if data["answer"] is None:
        result.append("no_answer")
    if all_correct(data):
        result.append("all_correct")
    if data.get("answer_in_options"):
        result.append("answer_in_options")
    stem = next(data["stem"][l] for l in LANGS if data["stem"][l])
    if not image and re.search(r"\b(drawings?|pictures?|shown)\b", " ".join(data["stem"].values()), re.I):
        result.append("missing_image")
    if data["type"] == "blank" and data["answer"] and len(re.findall(r"_{2,}", stem)) != len(data["answer"]):
        result.append("blank_count")
    result.extend("no_" + l for l in ("sr", "zh") if not complete(data, l))
    if data["note"]:
        result.append("note")
    return result


def picture(raw: bytes):
    """去掉元数据，图纸和透明底符号用无损 PNG。先检查像素，再解码。"""
    if len(raw) > MAX_IMAGE:
        raise HTTPException(400, "exam image too large")
    try:
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP", "GIF", "BMP"]) as im:
            if im.width * im.height > MAX_PIXELS or max(im.size) > 16384:
                raise HTTPException(400, "exam image too large")
            out = io.BytesIO()
            clean = ImageOps.exif_transpose(im).convert("RGBA")
            clean.info.clear()
            clean.save(out, "PNG")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "exam image invalid") from None
    blob = out.getvalue()
    if len(blob) > MAX_IMAGE:
        raise HTTPException(400, "exam image too large")
    return hashlib.sha256(blob).hexdigest(), blob


def store_image(db, digest, blob):
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    db.execute(insert(ExamImage).values(digest=digest, data=blob).on_conflict_do_nothing())


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass
class Entry:
    question: ExamQuestion
    snapshot: ExamQuestionVersion
    review: ExamReview | None
    reviewer: str | None

    def output(self, uid):
        q, v, review = self.question, self.snapshot, self.review
        data = v.content.copy()
        data.pop("answer_in_options", None)
        return dict(data, id=q.id, status=q.status, version=q.revision,
                    warnings=warnings(v.content, v.image),
                    image_url=security.exam_image_url(f"questions/{q.id}", v.image, uid, q.department_id) if v.image else None,
                    approved_langs=review.approved_langs if review else [], reviewed_by=self.reviewer,
                    reviewed_at=_utc(review.reviewed_at) if review else None, updated_at=_utc(q.updated_at))


def current(dept):
    q, v, r = ExamQuestion, ExamQuestionVersion, ExamReview
    return (select(q, v, r, User.full_name).select_from(q)
            .join(v, (v.question_id == q.id) & (v.version == q.current_version))
            .outerjoin(r, (r.version_id == v.id) & (r.revision == q.revision))
            .outerjoin(User, User.id == r.reviewed_by)
            .where(q.department_id == dept).order_by(q.code))


def get(db, dept, ident, version=None):
    row = db.execute(current(dept).where(ExamQuestion.id == ident)).one_or_none()
    if row is None:
        raise HTTPException(404, "exam not found")
    entry = Entry(*row)
    if version is not None and version != entry.question.revision:
        raise HTTPException(409, "exam question changed")
    return entry


def save(db, user, dept, entry, data, image, *, action="update", langs=None, imported=False):
    """调用方先校验审核条件。状态变化不复制内容，改内容默认撤销当前审核。"""
    old = entry.snapshot if entry else None
    previous = old.content if old else {}
    fields = sorted(k for k in previous.keys() | data.keys() if previous.get(k) != data.get(k))
    if image != (old.image if old else None):
        fields.append("image")
    if not fields and (action == "update" or (action == "disable" and entry.question.status == "disabled")):
        return entry.question.id
    reviewed = {}
    if fields == ["group"] and not langs and entry and entry.question.status == "approved":
        # 同组只影响抽题，不影响答案：保持已核对，核对人和时间不变
        langs = entry.review.approved_langs
        reviewed = dict(reviewed_by=entry.review.reviewed_by, reviewed_at=entry.review.reviewed_at)
    if not entry:
        q = ExamQuestion(department_id=dept, code=data["code"], current_version=1)
        db.add(q)
        action = "create"
    else:
        q = entry.question
        if fields:
            q.current_version += 1
            q.code = data["code"]
    status = "approved" if langs else "disabled" if action == "disable" else "draft"
    if q.status != status:
        fields.append("status")
    q.status = status
    q.updated_at = utcnow()
    db.flush()
    if not old or q.current_version != old.version:
        old = ExamQuestionVersion(question_id=q.id, version=q.current_version, content=data,
                                  image=image, created_by=user.id)
        db.add(old)
    if langs:
        db.flush()
        db.add(ExamReview(**{"version_id": old.id, "revision": q.revision, "reviewed_by": user.id,
                             "approved_langs": langs, **reviewed}))
    if langs or (entry and entry.review):
        fields.extend(["approved_langs", "reviewed_by", "reviewed_at"])
    audit.log(db, user_id=user.id, entity="exam_question", entity_id=q.id, action=action,
              extra={"fields": fields, "version": q.revision, "source": "import" if imported else "manual",
                     "approved_langs": langs or []})
    return q.id
