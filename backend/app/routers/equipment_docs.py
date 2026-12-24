"""设备资料（图纸、说明书）：看 = 能看设备的人都能看；上传、删除分别授权。"""

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, knowledge, permissions, translation_service
from ..db import get_db
from ..models import Equipment, EquipmentDoc, User, utcnow
from ..schemas import UTCDateTime
from ..security import PREVIEW_SECONDS, get_current_user, preview_token, preview_user

router = APIRouter(prefix="/api/equipment", tags=["equipment"])


class DocOut(BaseModel):
    id: int
    equipment_id: int
    title: str
    title_zh: str | None = None
    title_en: str | None = None
    title_sr: str | None = None
    duplicate: bool = False
    kind: str
    filename: str
    content_type: str
    size: int
    pages: int | None
    text_status: str
    text_chars: int
    created_at: UTCDateTime
    can_delete: bool


class DocList(BaseModel):
    items: list[DocOut]
    can_upload: bool  # 角色权限「设备资料（上传、删除）」管得到这台设备


def _equipment(db: Session, eid: int) -> Equipment:
    e = db.get(Equipment, eid)
    if e is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "equipment not found")
    return e


def _out(d: EquipmentDoc, can: bool) -> DocOut:
    return DocOut(id=d.id, equipment_id=d.equipment_id, title=d.title, title_zh=d.title_zh, title_en=d.title_en, title_sr=d.title_sr, kind=d.kind, filename=d.filename,
                  content_type=d.content_type, size=d.size, pages=d.pages, text_status=d.text_status,
                  text_chars=d.text_chars, created_at=d.created_at, can_delete=can)


@router.get("/{eid}/docs", response_model=DocList)
def list_docs(eid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    e = _equipment(db, eid)
    who = permissions.who(db, user)
    can = who.dept_ok("equipment.docs_upload", e.department_id)
    rows = db.scalars(select(EquipmentDoc).where(EquipmentDoc.equipment_id == eid, EquipmentDoc.is_active.is_(True))
                      .order_by(EquipmentDoc.kind, EquipmentDoc.title))
    return DocList(items=[_out(d, who.dept_ok("equipment.docs_delete", e.department_id)) for d in rows], can_upload=can)


@router.post("/{eid}/docs", response_model=DocOut, status_code=201)
def upload_doc(eid: int, background: BackgroundTasks, file: UploadFile = File(...), title: str = Form(""), kind: str = Form("manual"),
                     db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    e = _equipment(db, eid)
    permissions.require(permissions.who(db, user).dept_ok("equipment.docs_upload", e.department_id),
                        "no permission to manage equipment documents")
    with knowledge.upload_lock(file.size):
        try:
            doc, duplicate = knowledge.save(db, e, title=title.strip(), kind=kind, filename=file.filename or "",
                                            stream=file.file, user_id=user.id)
            if not duplicate:
                audit.log(db, user_id=user.id, action="create", entity="equipment_doc", entity_id=doc.id,
                          extra={"equipment_id": e.id, "title": doc.title, "filename": doc.filename,
                                 "size": doc.size, "text_status": doc.text_status})
            db.commit()
        except knowledge.DocError as err:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(err)) from err
    if doc.text_status == "pending":
        background.add_task(knowledge.index_pending, doc.id)
    if translation_service.missing_doc_titles(doc):
        background.add_task(translation_service.enqueue_doc, doc.id)
    result = _out(doc, permissions.who(db, user).dept_ok("equipment.docs_delete", e.department_id))
    result.duplicate = duplicate
    return result


def _previewable(db, doc_id):
    doc = db.get(EquipmentDoc, doc_id)
    if not doc or not doc.is_active or doc.content_type not in {
        "application/pdf", "image/png", "image/jpeg", "image/webp", "application/acad", "application/dxf"
    } or not knowledge.file_path(doc).is_file():
        raise HTTPException(404)
    return doc


@router.post("/docs/{doc_id}/preview")
def start_preview(doc_id: int, request: Request, response: Response, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    _previewable(db, doc_id)
    path = f"/api/equipment/docs/{doc_id}/preview"
    response.set_cookie("doc_preview", preview_token(user.id, doc_id), path=path, httponly=True,
                        secure=request.url.scheme == "https", samesite="strict", max_age=PREVIEW_SECONDS)
    response.headers["Cache-Control"] = "no-store"
    return {"url": path}


@router.api_route("/docs/{doc_id}/preview", methods=["GET", "HEAD"], include_in_schema=False)
def preview_doc(doc_id: int, request: Request, db: Session = Depends(get_db)):
    preview_user(request.cookies.get("doc_preview", ""), doc_id, db)
    doc = _previewable(db, doc_id)
    return FileResponse(knowledge.file_path(doc), filename=doc.filename, media_type=doc.content_type,
                        content_disposition_type="inline", headers={
                            "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                            "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "no-referrer",
                        })


@router.get("/docs/{doc_id}/file", include_in_schema=False)
def download_doc(doc_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d = db.get(EquipmentDoc, doc_id)
    if d is None or not d.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    path = knowledge.file_path(d)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "file missing")
    return FileResponse(path, media_type=d.content_type, filename=d.filename,
                        headers={"Cache-Control": "private, no-cache"})


@router.delete("/docs/{doc_id}", status_code=204)
def delete_doc(doc_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """软删除：文件留在硬盘上（备份里也有），AI 不再查它。"""
    d = db.get(EquipmentDoc, doc_id)
    if d is None or not d.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    e = _equipment(db, d.equipment_id)
    permissions.require(permissions.who(db, user).dept_ok("equipment.docs_delete", e.department_id),
                        "no permission to manage equipment documents")
    d.is_active, d.deleted_by, d.deleted_at = False, user.id, utcnow()
    audit.log(db, user_id=user.id, action="delete", entity="equipment_doc", entity_id=d.id,
              extra={"equipment_id": e.id, "title": d.title})
    db.commit()
