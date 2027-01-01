"""浏览器在本地生成或读取文件前，按当前账号核对权限并留痕。"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import audit, departments
from ..db import get_db
from ..models import User
from ..permissions import Who, require, who
from ..security import get_current_user

router = APIRouter(prefix="/api/transfers", tags=["transfers"])


class FileTransferIn(BaseModel, extra="forbid"):
    plant_id: int | None = None
    kind: Literal[
        "wincc_points", "wincc_html", "wincc_screens", "wincc_parts", "wincc_checks", "wincc_import", "wincc_backup",
        "topology_xlsx", "topology_html", "topology_dxf", "topology_svg", "topology_import",
        "camera_json", "camera_html", "camera_cad", "camera_ips", "camera_import", "camera_backup",
    ]


def can_edit(w: Who, module: str, plant_id: int | None) -> bool:
    return w.has("wincc.edit") if module == "wincc" else w.plant_ok(f"{module}.edit", plant_id)


def can_view(w: Who, module: str, plant_id: int | None = None) -> bool:
    if module == "wincc":
        return w.has("wincc.view") or w.has("wincc.edit")
    return w.plant_ok(f"{module}.view", plant_id) or can_edit(w, module, plant_id)


def can_export(w: Who, module: str, plant_id: int | None = None) -> bool:
    # 两张拓扑图共用导入导出权限，看和改仍各管各的。
    allowed = w.has("wincc.export") if module == "wincc" else w.plant_ok("topology.export", plant_id)
    return allowed and can_view(w, module, plant_id)


def can_import(w: Who, module: str, plant_id: int | None = None) -> bool:
    allowed = w.has("wincc.import") if module == "wincc" else w.plant_ok("topology.import", plant_id)
    return allowed and can_edit(w, module, plant_id)


def map_plant(db: Session, w: Who, module: str, plant_id: int | None, *, write=False, shown=None) -> int:
    if shown is not None and plant_id is not None and shown != plant_id:
        raise HTTPException(409, "record changed by others")
    pid = departments.page_plant(db, w, shown if shown is not None else plant_id, write=write)
    require(can_edit(w, module, pid) if write else can_view(w, module, pid))
    return pid


@router.post("", status_code=204)
def transfer(body: FileTransferIn, plant_id: int | None = None, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    w = who(db, user)
    module, _, operation = body.kind.partition("_")
    pid = None
    if module != "wincc":
        if plant_id is not None and body.plant_id is not None and plant_id != body.plant_id:
            raise HTTPException(409, "record changed by others")
        pid = departments.page_plant(db, w, body.plant_id if body.plant_id is not None else plant_id, write=True)
    if operation == "backup":  # 覆盖前备份或保存冲突时抢救本人的修改
        require(can_edit(w, module, pid))
    elif operation == "import":
        require(can_import(w, module, pid))
    else:
        require(can_export(w, module, pid))
    audit.log(db, user_id=user.id, action="import" if operation == "import" else "export",
              entity="camera_topology" if module == "camera" else module, entity_id=body.kind,
              extra={"plant_id": pid} if pid is not None else None)
    db.commit()
