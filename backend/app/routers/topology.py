"""网络拓扑台账：读、保存、历史版本。页面是静态程序 frontend/public/topology-app/（嵌在「拓扑图 → 网络拓扑图」里）。

看 = 角色权限 topology.view；保存 = topology.edit。保存是整份替换：base_version 不是最新版就 409，不会盖掉别人的修改。
"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, permissions, topology
from ..db import get_db
from ..models import TopologyLedger, TopologyVersion, User, Worker, utcnow
from ..schemas import UTCDateTime
from ..security import get_current_user

router = APIRouter(prefix="/api/topology", tags=["topology"])
KEEP = 100  # 历史版本留多少个
AUDIT_ROWS = 300  # 一次改得更多（例如整份导入）就只记一条汇总
MAX_TEMPLATE = 8 * 1024 * 1024


class LedgerOut(BaseModel):
    version: int
    data: dict | None
    can_edit: bool
    user_id: int
    saved_at: UTCDateTime | None


class SaveIn(BaseModel):
    base_version: int
    data: dict
    template: str | None = Field(default=None, max_length=MAX_TEMPLATE)
    summary: dict | None = None  # 网页自己算的摘要，不用（后端重新算）


class SavedOut(BaseModel):
    version: int
    saved_at: UTCDateTime


class VersionOut(BaseModel):
    version: int
    summary: dict
    saved_at: UTCDateTime
    saved_by: str


def viewer(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> permissions.Who:
    w = permissions.who(db, user)
    permissions.require(w.has("topology.view") or w.has("topology.edit"))
    return w


def editor(w: permissions.Who = Depends(viewer)) -> permissions.Who:
    permissions.require(w.has("topology.edit"))
    return w


@router.get("", response_model=LedgerOut)
def read(w: permissions.Who = Depends(viewer), db: Session = Depends(get_db)):
    row = db.get(TopologyLedger, 1)
    return LedgerOut(version=row.version if row else 0, data=row.data if row else None, can_edit=w.has("topology.edit"),
                     user_id=w.user.id, saved_at=row.saved_at if row else None)


@router.get("/template")
def template(_: permissions.Who = Depends(viewer), db: Session = Depends(get_db)):
    return {"template": db.scalar(select(TopologyLedger.template).where(TopologyLedger.id == 1))}


@router.put("", response_model=SavedOut)
def save(body: SaveIn, w: permissions.Who = Depends(editor), db: Session = Depends(get_db)):
    if not topology.valid(body.data):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "bad topology data")
    data = {k: v for k, v in body.data.items() if k != "saveHistory"}  # 历史由服务器记
    row = db.scalar(select(TopologyLedger).where(TopologyLedger.id == 1).with_for_update())
    if body.base_version != (row.version if row else 0):
        raise HTTPException(status.HTTP_409_CONFLICT, "topology was changed by someone else")
    changes, summary = topology.diff(row.data if row else None, data)
    now, uid = utcnow(), w.user.id
    if row is None:
        row = TopologyLedger(id=1, version=0)
        db.add(row)
    row.version, row.data, row.saved_at, row.saved_by = row.version + 1, data, now, uid
    if body.template:
        row.template = body.template
    db.add(TopologyVersion(version=row.version, data=data, summary=summary, saved_at=now, saved_by=uid))
    db.execute(delete(TopologyVersion).where(TopologyVersion.version <= row.version - KEEP))
    _audit(db, uid, row.version, changes, summary, bool(body.template))
    try:
        db.commit()
    except IntegrityError:  # 两个人同时存第一版
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "topology was changed by someone else")
    return SavedOut(version=row.version, saved_at=now)


def _audit(db: Session, uid: int, version: int, changes: list[dict], summary: dict, new_template: bool) -> None:
    extra = {"version": version}
    if len(changes) > AUDIT_ROWS:
        audit.log(db, user_id=uid, action="import", entity="topology", entity_id=version, new=summary["sheets"], extra=extra)
    else:
        for c in changes:
            audit.log(db, user_id=uid, action=c["action"], entity="topology", entity_id=c["name"], field=c.get("field"),
                      old=c["row"] if c["action"] == "delete" else c.get("old"),
                      new=c["row"] if c["action"] == "create" else c.get("new"),
                      extra=extra | {"sheet": topology.SHEETS[c["sheet"]]})
    settings = summary["settings"] + (["template"] if new_template else [])
    if settings or not changes:
        audit.log(db, user_id=uid, action="update", entity="topology", entity_id=version,
                  field="settings" if settings else None, new=", ".join(settings) or None, extra=extra)


@router.get("/versions", response_model=list[VersionOut])
def versions(_: permissions.Who = Depends(viewer), db: Session = Depends(get_db)):
    rows = db.execute(select(TopologyVersion.version, TopologyVersion.summary, TopologyVersion.saved_at, User.username,
                             Worker.name).outerjoin(User, User.id == TopologyVersion.saved_by)
                      .outerjoin(Worker, Worker.id == User.worker_id).order_by(TopologyVersion.version.desc()))
    return [VersionOut(version=v, summary=m, saved_at=at, saved_by=name or username or "") for v, m, at, username, name in rows]


@router.get("/versions/{version}")
def version_data(version: int, _: permissions.Who = Depends(viewer), db: Session = Depends(get_db)):
    row = db.get(TopologyVersion, version)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return {"data": row.data}
