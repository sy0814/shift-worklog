"""只识别用户指定的这一张照片。业务字段、照片和建议均不写库。"""

import logging
import threading
from time import monotonic
from collections import Counter
from datetime import timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, images, llm_config, part_vision, permissions, spare_service
from ..config import get_settings
from ..db import get_db
from ..departments import get_dept
from ..models import AuditLog, EquipmentPart, User, utcnow
from ..schemas import Lang
from ..security import get_current_user
from .equipment import _part_owner

router = APIRouter(tags=["part-recognition"])
log = logging.getLogger(__name__)
MAX_BYTES = 20 * 1024 * 1024
PER_HOUR = 200
SLOTS = threading.BoundedSemaphore(2)
_quota_lock = threading.Lock()
_pending = Counter()


class RecognizedPart(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    model: str | None = Field(max_length=200)
    manufacturer: str | None = Field(max_length=200)
    order_number: str | None = Field(max_length=200)
    technical_parameters: str = Field(max_length=10000)
    unclear: list[Literal["model", "manufacturer", "order_number", "technical_parameters"]]


class RecognitionOut(BaseModel):
    status: Literal["ok", "blurry", "none"]
    parts: list[RecognizedPart] = Field(max_length=part_vision.MAX_PARTS)
    unread: int = Field(ge=0, le=part_vision.MAX_PARTS)


async def _one_source(request: Request):
    # FastAPI 已解析并缓存表单。拒绝重复字段，不能无声地只发最后一张。
    form = await request.form()
    if (len(form.getlist("file")) + len(form.getlist("saved_id")) != 1
            or any(len(form.getlist(key)) > 1 for key in ("kind", "equipment_id"))):
        raise HTTPException(400, "choose one photo source")


def _source(db, user, dept, kind, eid, saved_id):
    if kind == "part":
        if eid is None:
            raise HTTPException(400, "equipment id required")
        _part_owner(db, eid, user, lock=False)
        if saved_id is None:
            return None
        part = db.get(EquipmentPart, saved_id)
        if part is None or part.equipment_id != eid:
            raise HTTPException(404, "equipment part not found")
    else:
        spare_service.require(permissions.who(db, user), "spare.manage", dept)
        if saved_id is None:
            return None
        part = spare_service.get_part(db, saved_id, dept)
    if not part.photo_path:
        raise HTTPException(400, "no photo")
    return part.photo_path


def _prepare(file, photo_path):
    try:
        if file is not None:
            return part_vision.prepare(file.file)
        root = Path(get_settings().upload_dir).resolve()
        path = (root / photo_path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(400, "no photo")
        with path.open("rb") as stream:
            return part_vision.prepare(stream)
    except images.InvalidImage:
        raise HTTPException(400, "not a supported image") from None
    except OSError:
        raise HTTPException(400, "no photo") from None


def _recognize(db, uid, entity, saved_id, image, lang, cfg, deadline):
    # 单进程。认领和结算与计数互斥，等待模型时既不持有锁，也不占用数据库连接。
    with _quota_lock:
        recent = db.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "ai_recognize", AuditLog.user_id == uid, AuditLog.at >= utcnow() - timedelta(hours=1)))
        db.rollback()
        if recent + _pending[uid] >= PER_HOUR:
            raise HTTPException(429, "too many part photos, try again later")
        _pending[uid] += 1

    requests = 0
    result = {"status": "failed", "parts": []}

    def on_send():
        nonlocal requests
        requests += 1

    try:
        result = part_vision.recognize(image, lang, cfg, on_send, deadline)
        return result
    except Exception as exc:
        # 上游可能回显整张图片、提示词或密钥。日志只允许错误类别和 HTTP 状态。
        code = getattr(exc, "status_code", None)
        log.warning("part recognition failed: %s", llm_config.error_text(cfg, f"{type(exc).__name__} {code}"))
        if code in (400, 415, 422):
            raise HTTPException(422, "AI model cannot read images") from None
        raise HTTPException(502, "part recognition failed") from None
    finally:
        with _quota_lock:
            _pending[uid] -= 1
            if not _pending[uid]:
                del _pending[uid]
            if requests:
                audit.log(db, user_id=uid, action="ai_recognize", entity=entity,
                          entity_id=saved_id if saved_id is not None else "",
                          extra={"source": "saved" if saved_id is not None else "file", "status": result["status"],
                                 "count": len(result["parts"]), "requests": requests})
                db.commit()


@router.post("/api/part-recognition", dependencies=[Depends(_one_source)], response_model=RecognitionOut)
def recognize(kind: Literal["part", "spare"] = Form(...), lang: Lang = Form(...),
              equipment_id: int | None = Form(None, gt=0, le=2147483647),
              saved_id: int | None = Form(None, gt=0, le=2147483647),
              file: UploadFile | None = File(None), db: Session = Depends(get_db),
              user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    deadline = monotonic() + 145  # 含排队、预处理和重试，给留痕和响应留时间
    if (file is None) == (saved_id is None):
        raise HTTPException(400, "choose one photo source")
    path = _source(db, user, dept, kind, equipment_id, saved_id)
    if file is not None and (file.size is None or file.size > MAX_BYTES):
        raise HTTPException(413, "file too large")
    uid = user.id
    db.rollback()
    cfg = llm_config.current()
    if not cfg.configured:
        raise HTTPException(503, "AI API not configured")
    if not SLOTS.acquire(timeout=20):
        raise HTTPException(429, "part recognition busy")
    try:
        image = _prepare(file, path)
        if image is None:
            return {"status": "blurry", "parts": [], "unread": 0}
        entity = "equipment_part" if kind == "part" else "spare_part"
        return _recognize(db, uid, entity, saved_id, image, lang, cfg, deadline)
    finally:
        SLOTS.release()
