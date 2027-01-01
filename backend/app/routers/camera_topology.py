"""监控视频拓扑图：读、保存、历史版本、照片、译文。页面是静态程序 frontend/public/camera-app/（嵌在「拓扑图 → 监控视频拓扑图」里）。

看 = camera.view；保存 = camera.edit。保存是整份替换：base_version 不是最新版就 409，不会盖掉别人的修改。
页面每改一处就保存一次；同一个人连续的保存在历史版本里合成一条，留痕仍逐项记。
"""

import hashlib
import io
from datetime import timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import app_settings, audit, camera_topology, departments, permissions, translation_service, translator
from ..config import get_settings
from ..db import begin_sqlite_write, get_db
from ..models import CameraPhoto, CameraText, CameraTopology, CameraTopologyVersion, Plant, User, Worker, utcnow
from ..schemas import UTCDateTime
from ..security import camera_photo_claims, camera_photo_url, get_current_user
from . import transfers

router = APIRouter(prefix="/api/camera-topology", tags=["camera-topology"])
KEEP = 100  # 历史版本留多少条
MERGE = timedelta(minutes=10)  # 同一个人这么久之内的连续保存合成一条
AUDIT_ROWS = 300  # 一次改得更多（例如整份导入）就只记一条汇总
MAX_PHOTO = 15 * 1024 * 1024
THUMB = 320


class PhotoOut(BaseModel):
    width: int
    height: int
    url: str


class TopologyOut(BaseModel):
    plant_id: int
    legacy_plant: bool
    version: int
    nodes: list[dict] | None
    device_max: int
    can_edit: bool
    can_export: bool
    can_import: bool
    user_id: int
    saved_at: UTCDateTime | None
    photos: dict[str, PhotoOut]
    texts: dict[str, dict[str, str]]


class TextIn(BaseModel):
    source_lang: str = Field(pattern="^(zh|sr|en)$")
    zh: str = Field(default="", max_length=2000)
    sr: str = Field(default="", max_length=2000)
    en: str = Field(default="", max_length=2000)


class SaveIn(BaseModel):
    plant_id: int | None = None
    base_version: int
    nodes: list[dict]
    device_max: int = Field(default=0, ge=0, le=99_999_999)
    separate: bool = False  # 导入、恢复历史版本：历史里单独一条，不和前后的修改合并
    texts: dict[str, TextIn] = Field(default_factory=dict, max_length=5000)  # 导入备份时带来的译文


class SavedOut(BaseModel):
    version: int
    saved_at: UTCDateTime


class VersionOut(BaseModel):
    version: int
    summary: dict
    saved_at: UTCDateTime
    saved_by: str


class TranslateIn(BaseModel):
    plant_id: int | None = None
    text: str = Field(min_length=1, max_length=500)


def viewer(plant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w = permissions.who(db, user)
    return w, transfers.map_plant(db, w, "camera", plant_id)


def _photo_out(p: CameraPhoto, uid: int) -> PhotoOut:
    return PhotoOut(width=p.width, height=p.height, url=camera_photo_url(p.id, p.sha256, p.plant_id, uid))


@router.get("", response_model=TopologyOut)
def read(view=Depends(viewer), db: Session = Depends(get_db)):
    w, pid = view
    row = db.scalar(select(CameraTopology).where(CameraTopology.plant_id == pid))
    # 不限当前引用，没保存的草稿、撤回、恢复历史都可能用到。
    photos = {p.id: _photo_out(p, w.user.id) for p in db.scalars(select(CameraPhoto).where(CameraPhoto.plant_id == pid))}
    nodes = row.data["nodes"] if row else []
    texts = {t.source: {"zh": t.text_zh or "", "sr": t.text_sr or "", "en": t.text_en or "", "source_lang": t.source_lang}
             for t in db.scalars(select(CameraText).where(CameraText.plant_id == pid, CameraText.translation_status == "done"))}
    return TopologyOut(plant_id=pid, legacy_plant=pid == app_settings.plant_for(db, None),
                       version=row.version if row else 0, nodes=camera_topology.to_page(nodes) if row else None,
                       device_max=row.data.get("device_max", 0) if row else 0, can_edit=w.plant_ok("camera.edit", pid),
                       can_export=transfers.can_export(w, "camera", pid), can_import=transfers.can_import(w, "camera", pid), user_id=w.user.id,
                       saved_at=row.saved_at if row else None, photos=photos, texts=texts)


@router.put("", response_model=SavedOut)
def save(body: SaveIn, plant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    begin_sqlite_write(db)
    pid = transfers.map_plant(db, permissions.who(db, user), "camera", plant_id, write=True, shown=body.plant_id)
    if not camera_topology.valid(body.nodes):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad camera topology data")
    nodes = camera_topology.to_db(body.nodes)
    db.scalar(select(Plant.id).where(Plant.id == pid).with_for_update())
    row = db.scalar(select(CameraTopology).where(CameraTopology.plant_id == pid).with_for_update())
    if body.base_version != (row.version if row else 0):
        raise HTTPException(status.HTTP_409_CONFLICT, "camera topology was changed by someone else")
    used = camera_topology.photo_ids(nodes)
    if used - set(db.scalars(select(CameraPhoto.id).where(CameraPhoto.plant_id == pid))):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "camera topology photo is missing")
    changes, summary = camera_topology.diff(row.data["nodes"] if row else None, nodes)
    uid, now = user.id, utcnow()
    if row is None:
        row = CameraTopology(plant_id=pid, version=0, data={})
        db.add(row)
    device_max = max(body.device_max, row.data.get("device_max", 0))  # 用过的设备编号不再用
    row.version, row.data, row.saved_at, row.saved_by = row.version + 1, {"nodes": nodes, "device_max": device_max}, now, uid
    _history(db, row, summary, body.separate)
    _audit(db, uid, pid, row.version, changes, summary)
    pending = _texts(db, pid, nodes, body.texts)
    try:
        db.commit()
    except IntegrityError:  # 两个人同时存第一版
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "camera topology was changed by someone else")
    for tid in pending:
        translation_service.enqueue_camera_text(tid)
    return SavedOut(version=row.version, saved_at=row.saved_at)


def _history(db: Session, row: CameraTopology, summary: dict, separate: bool) -> None:
    v = CameraTopologyVersion
    history = select(v).where(v.plant_id == row.plant_id).order_by(v.version.desc())
    last, before = [*db.scalars(history.limit(2)), None, None][:2]
    started = row.saved_at - MERGE if separate else row.saved_at
    if not separate and last and before and last.saved_by == row.saved_by:  # 第一版（导入的原始数据）永远单独留着
        t = last.started_at if last.started_at.tzinfo else last.started_at.replace(tzinfo=timezone.utc)
        if row.saved_at - t < MERGE:
            started = t
            summary = camera_topology.diff(before.data["nodes"], row.data["nodes"])[1]
            db.delete(last)
    db.add(CameraTopologyVersion(plant_id=row.plant_id, version=row.version, data=row.data, summary=summary, started_at=started,
                                 saved_at=row.saved_at, saved_by=row.saved_by))
    db.flush()
    old = db.scalars(history.with_only_columns(v.version).offset(KEEP)).all()
    if old:
        db.execute(delete(v).where(v.plant_id == row.plant_id, v.version.in_(old)))


def _audit(db: Session, uid: int, plant_id: int, version: int, changes: list[dict], summary: dict) -> None:
    if len(changes) > AUDIT_ROWS or not changes:
        audit.log(db, user_id=uid, action="import" if changes else "update", entity="camera_topology", entity_id=version,
                  new=summary or None, extra={"version": version, "plant_id": plant_id})
        return
    for c in changes:
        audit.log(db, user_id=uid, action=c["action"], entity="camera_topology", entity_id=c["name"], field=c.get("field"),
                  old=c.get("old"), new=c.get("new"), extra={"version": version, "plant_id": plant_id})


def _texts(db: Session, plant_id: int, nodes: list[dict], given: dict[str, TextIn]) -> list[int]:
    """缺的译文登记成待翻译，返回要放进翻译队列的编号。已有的译文不动。"""
    have = {t.source: t for t in db.scalars(select(CameraText).where(CameraText.plant_id == plant_id))}
    for source, t in given.items():
        if 0 < len(source) <= 500 and source not in have:
            have[source] = row = CameraText(plant_id=plant_id, source=source, source_lang=t.source_lang, text_zh=t.zh or None, text_sr=t.sr or None,
                                            text_en=t.en or None, translation_status="done" if t.zh and t.sr and t.en else "pending",
                                            translation_attempts=0)
            db.add(row)
    out = []
    for source, (lang, known, shared) in camera_topology.missing_texts(nodes).items():
        row = have.get(source)
        if row is None:
            row = CameraText(plant_id=plant_id, source=source, source_lang=lang, translation_status="pending", translation_attempts=0,
                             **{f"text_{l}": v or None for l, v in known.items()})
            db.add(row)
        if row.translation_status == "pending":
            row.shared = shared
            out.append(row)
    db.flush()
    return [r.id for r in out]


@router.get("/versions", response_model=list[VersionOut])
def versions(view=Depends(viewer), db: Session = Depends(get_db)):
    v = CameraTopologyVersion
    rows = db.execute(select(v.version, v.summary, v.saved_at, User.username, Worker.name).outerjoin(User, User.id == v.saved_by)
                      .outerjoin(Worker, Worker.id == User.worker_id).where(v.plant_id == view[1]).order_by(v.version.desc()))
    return [VersionOut(version=n, summary=m, saved_at=at, saved_by=name or username or "") for n, m, at, username, name in rows]


@router.get("/versions/{version}")
def version_data(version: int, view=Depends(viewer), db: Session = Depends(get_db)):
    row = db.get(CameraTopologyVersion, (view[1], version))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return {"nodes": camera_topology.to_page(row.data["nodes"])}


@router.post("/translate")
def translate(body: TranslateIn, plant_id: int | None = None, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    """修改窗口里填了一种语言，当场给出另外两种（用系统的术语表和翻译接口），人确认后才保存。"""
    transfers.map_plant(db, permissions.who(db, user), "camera", plant_id, write=True, shown=body.plant_id)
    try:
        # 编辑框试译只传文字，无法区分短标签和备注。
        r = translation_service.translate_text(body.text)
    except translator.TranslationError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "translation is not available")
    return {"source_lang": r.source_lang, "zh": r.zh, "sr": r.sr, "en": r.en}


# ---------------- 照片 ----------------
@router.put("/photos/{pid}", response_model=PhotoOut)
def upload_photo(pid: str, file: UploadFile = File(...), plant_id: int | None = None, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    w = permissions.who(db, user)
    plant_id = transfers.map_plant(db, w, "camera", plant_id, write=True)
    if not camera_topology.PHOTO_ID.match(pid):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad camera topology data")
    raw = file.file.read(MAX_PHOTO + 1)
    if len(raw) > MAX_PHOTO:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "file too large")
    digest = hashlib.sha256(raw).hexdigest()
    begin_sqlite_write(db)
    db.scalar(select(Plant.id).where(Plant.id == plant_id).with_for_update())
    row = db.get(CameraPhoto, (plant_id, pid))
    if row is None:
        try:
            with Image.open(io.BytesIO(raw)) as img:
                if img.format not in ("JPEG", "MPO"):
                    raise ValueError(img.format)
                width, height = img.size
                img.draft("RGB", (THUMB * 2, THUMB * 2))
                small = img.convert("RGB")
        except Exception:  # noqa: BLE001  Pillow 对坏文件会抛各种异常
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "not a supported image")
        small.thumbnail((THUMB, THUMB))
        rel = f"camera/{digest}.jpg"
        path = Path(get_settings().upload_dir) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        small.save(path.with_suffix(".thumb.jpg"), "JPEG", quality=82)
        row = CameraPhoto(plant_id=plant_id, id=pid, path=rel, sha256=digest, width=width, height=height, created_by=w.user.id)
        db.add(row)
        audit.log(db, user_id=w.user.id, action="create", entity="camera_photo", entity_id=pid, extra={"plant_id": plant_id, "bytes": len(raw)})
        db.commit()
    elif row.sha256 != digest:
        raise HTTPException(status.HTTP_409_CONFLICT, "camera photo id is taken")
    return _photo_out(row, user.id)


@router.get("/photos/{pid}", include_in_schema=False)
def photo(request: Request, pid: str, t: str, plant_id: int | None = None, thumb: bool = False,
          db: Session = Depends(get_db)):
    claims = camera_photo_claims(t, pid)
    home = app_settings.plant_for(db, None)
    owner = claims.get("plant", home)
    if owner != plant_id and (plant_id is not None or "plant" in claims):
        raise HTTPException(404)
    auth = request.headers.get("Authorization")
    uid = claims.get("uid")
    # 升级前的短期签名只有照片编号。在单厂仍可用，带登录头时也检查当前账号。
    if (not auth or uid is None) and (owner != home or departments.single_plant(db) != home):
        raise HTTPException(404)
    if auth:
        try:
            user = get_current_user(request, auth.removeprefix("Bearer "), db)
        except HTTPException:
            raise HTTPException(404) from None
        if uid is not None and user.id != uid:
            raise HTTPException(404)
    else:
        # 旧网页的 img 带不了登录头。
        user = db.get(User, uid) if uid else None
    if (auth or uid) and (not user or not user.is_active or user.must_change_password
                          or not transfers.can_view(permissions.who(db, user), "camera", owner)):
        raise HTTPException(404)
    row = db.get(CameraPhoto, (owner, pid))
    if row is None:
        raise HTTPException(404)
    path = Path(get_settings().upload_dir) / row.path
    if thumb:
        path = path.with_suffix(".thumb.jpg")
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=43200", "X-Content-Type-Options": "nosniff"})
