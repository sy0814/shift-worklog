"""网络拓扑台账：读、保存、历史版本。页面是静态程序 frontend/public/topology-app/（嵌在「拓扑图 → 网络拓扑图」里）。

看 = 角色权限 topology.view；保存 = topology.edit。保存是整份替换：base_version 不是最新版就 409，不会盖掉别人的修改。
"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import app_settings, permissions, topology, topology_naming, topology_store
from ..db import get_db
from ..models import TopologyLedger, TopologyVersion, User, Worker
from ..schemas import UTCDateTime
from ..security import get_current_user
from . import transfers

router = APIRouter(prefix="/api/topology", tags=["topology"])
MAX_TEMPLATE = 8 * 1024 * 1024


class LedgerOut(BaseModel):
    plant_id: int
    legacy_plant: bool
    version: int
    data: dict | None
    can_edit: bool
    can_export: bool
    can_import: bool
    user_id: int
    saved_at: UTCDateTime | None


class SaveIn(BaseModel):
    plant_id: int | None = None
    base_version: int
    data: dict
    template: str | None = Field(default=None, max_length=MAX_TEMPLATE)
    summary: dict | None = None  # 网页自己算的摘要，不用（后端重新算）


class PreviewIn(BaseModel):
    plant_id: int | None = None
    data: object
    naming: dict | None = None


class SavedOut(BaseModel):
    version: int
    saved_at: UTCDateTime


class VersionOut(BaseModel):
    version: int
    summary: dict
    saved_at: UTCDateTime
    saved_by: str


def viewer(plant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w = permissions.who(db, user)
    return w, transfers.map_plant(db, w, "topology", plant_id)


@router.get("", response_model=LedgerOut)
def read(view=Depends(viewer), db: Session = Depends(get_db)):
    w, pid = view
    row = db.scalar(select(TopologyLedger).where(TopologyLedger.plant_id == pid))
    return LedgerOut(plant_id=pid, legacy_plant=pid == app_settings.plant_for(db, None),
                     version=row.version if row else 0, data=row.data if row else None,
                     can_edit=w.plant_ok("topology.edit", pid),
                     can_export=transfers.can_export(w, "topology", pid), can_import=transfers.can_import(w, "topology", pid),
                     user_id=w.user.id, saved_at=row.saved_at if row else None)


@router.get("/template")
def template(view=Depends(viewer), db: Session = Depends(get_db)):
    return {"template": db.scalar(select(TopologyLedger.template).where(TopologyLedger.plant_id == view[1]))}


@router.post("/cable-numbers/preview")
def preview(body: PreviewIn, plant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    transfers.map_plant(db, permissions.who(db, user), "topology", plant_id, write=True, shown=body.plant_id)
    data = body.data
    if not topology.valid(data) or (body.naming is not None and not topology_naming.valid_shape(body.naming)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad topology data")
    ids = [r.get("_id") for r in topology.rows(data, "links")]
    opts = data.get("options") or {}
    if (not all(isinstance(i, str) and i.strip() for i in ids) or len(set(ids)) != len(ids)
            or not isinstance(opts, dict) or not isinstance(opts.get("区域", []), list)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad topology data")
    return topology_naming.preview(data, body.naming)


@router.put("", response_model=SavedOut)
def save(body: SaveIn, plant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    w = permissions.who(db, user)
    pid = transfers.map_plant(db, w, "topology", plant_id, write=True, shown=body.plant_id)
    if not topology.valid(body.data):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad topology data")
    data = {k: v for k, v in body.data.items() if k != "saveHistory"}  # 历史由服务器记
    row = topology_store.locked(db, pid)
    if body.base_version != (row.version if row else 0):
        raise HTTPException(status.HTTP_409_CONFLICT, "topology was changed by someone else")
    row = topology_store.store(db, w.user.id, pid, row, data, body.template)
    return SavedOut(version=row.version, saved_at=row.saved_at)


@router.get("/versions", response_model=list[VersionOut])
def versions(view=Depends(viewer), db: Session = Depends(get_db)):
    rows = db.execute(select(TopologyVersion.version, TopologyVersion.summary, TopologyVersion.saved_at, User.username,
                             Worker.name).outerjoin(User, User.id == TopologyVersion.saved_by)
                      .outerjoin(Worker, Worker.id == User.worker_id)
                      .where(TopologyVersion.plant_id == view[1]).order_by(TopologyVersion.version.desc()))
    return [VersionOut(version=v, summary=m, saved_at=at, saved_by=name or username or "") for v, m, at, username, name in rows]


@router.get("/versions/{version}")
def version_data(version: int, view=Depends(viewer), db: Session = Depends(get_db)):
    row = db.get(TopologyVersion, (view[1], version))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return {"data": row.data}
