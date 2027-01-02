"""Workshop spare catalog, reservations and a single confirmation ledger."""
from pathlib import Path
from typing import Literal
from uuid import uuid4
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.routing import APIRoute
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from .. import audit, change_undo, equipment_access, part_match, permissions, spare_service as svc
from .. import task_service, translation_service
from ..config import get_settings
from ..db import get_db
from ..departments import get_dept
from ..images import InvalidImage, process_spare_photo
from ..models import SparePart, SpareBalance, SpareUsage, SpareMovement, SpareIssue, Task, User, utcnow
from ..security import get_current_user, verify_spare_photo_token
from ..spare_schemas import SpareIn, SpareUpdate, UnlinkIn, UsageIn, ReceiveIn, CountIn, TransferIn, ReturnIn, ReverseIn

class StockRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request):
            try:
                return await original(request)
            except IntegrityError:
                # Includes a raced unique key raised by flush, before commit().
                raise HTTPException(409, "spare stock changed") from None
            except OperationalError as exc:
                if any(word in str(exc).lower() for word in ("locked", "deadlock", "serialization")):
                    raise HTTPException(409, "spare stock changed") from None
                raise
        return handle


router = APIRouter(prefix="/api/spares", tags=["spares"], route_class=StockRoute)


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "spare stock changed") from None


def _task_ids(db, user, dept, task_id):
    from ..departments import dept_of_team
    task = task_service.get_task_or_404(db, task_id)
    if dept_of_team(db, task.team_id) != dept:
        raise HTTPException(403, "spare task not allowed")
    task_service.require_detail(db, task, permissions.who(db, user), utcnow())
    return task_service.chain_task_ids(db, task)


def _page(db, q, page, page_size):
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    return list(db.scalars(q.offset((page - 1) * page_size).limit(page_size))), total


def _same_model_page(db, query, model, page, page_size):
    key = part_match.norm(model)
    if key is None:
        return [], 0
    # SQLite 和 PostgreSQL 的大小写、空白处理不同。按编号遍历筛选后的两列，
    # 在 Python 里统一核对型号，再只为当前页加载完整备件和关联数据。
    candidates = query.with_only_columns(SparePart.id, SparePart.model).execution_options(yield_per=1000)
    offset = (page - 1) * page_size
    ids, total = [], 0
    for pid, candidate in db.execute(candidates):
        if part_match.norm(candidate) == key:
            if offset <= total < offset + page_size:
                ids.append(pid)
            total += 1
    rows = list(db.scalars(query.where(SparePart.id.in_(ids)))) if ids else []
    return rows, total


@router.get("")
def catalog(q: str = "", equipment_id: int | None = None, stock_status: Literal["all", "in_stock", "low"] = "all", page: int = Query(1, ge=1),
            page_size: int = Query(50, ge=1, le=200), include_inactive: bool = False,
            incomplete: Literal["all", "any", "model", "manufacturer", "technical_parameters", "equipment"] = "all",
            same_model: str | None = Query(None, max_length=200),
            db: Session = Depends(get_db), user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.view", dept)
    query = select(SparePart).where(SparePart.department_id == dept, svc.current_catalog())
    if not include_inactive:
        query = query.where(SparePart.is_active.is_(True))
    if stock_status != "all":
        available = select(func.round(func.coalesce(func.sum(SpareBalance.quantity - SpareBalance.reserved_qty), 0), 3)).where(
            SpareBalance.spare_id == SparePart.id).scalar_subquery()
        query = query.where(available > 0 if stock_status == "in_stock" else available < SparePart.minimum_qty)
    if q.strip():
        text = "%" + q.strip() + "%"
        query = query.where(or_(SparePart.code.ilike(text), svc.alias_matches(text), SparePart.model.ilike(text),
             SparePart.technical_parameters.ilike(text), SparePart.manufacturer.ilike(text), SparePart.order_number.ilike(text),
             SparePart.name_zh.ilike(text), SparePart.name_sr.ilike(text), SparePart.name_en.ilike(text)))
    if equipment_id is not None:
        svc.check_equipment(db, equipment_id, dept, who)
        query = query.where(SparePart.equipment.any(id=equipment_id))
    query = svc.incomplete_filter(query, incomplete).order_by(SparePart.code, SparePart.id)
    if same_model is None:
        rows, total = _page(db, query, page, page_size)
    else:
        rows, total = _same_model_page(db, query, same_model, page, page_size)
    where = svc.used_in(db, rows, who)
    visible = svc.visible_machines(db, rows, who)
    previous = svc.previous_codes(db, rows)
    return {"items": [svc.part_out(db, row, who, where.get(row.id, []), visible, previous[row.id])
                      for row in rows], "total": total}


@router.post("", status_code=201)
def create_part(body: SpareIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.manage", dept)
    svc.lock_catalog(db, dept)
    part = svc.save_part(db, user, dept, body.model_dump(), who=who)
    commit(db)
    translation_service.enqueue_spare(part.id)
    return svc.part_out(db, part, who)


@router.get("/usages")
def usages(status: str | None = None, task_id: int | None = None, equipment_id: int | None = None,
           spare_id: int | None = None, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500),
           db: Session = Depends(get_db), user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.view", dept)
    if task_id is not None:
        chain_ids = _task_ids(db, user, dept, task_id)
        query = select(SpareUsage).where(SpareUsage.task_id.in_(chain_ids))
        if who.scope("spare.view") == "plant":
            query = query.where(SpareUsage.department_id.in_(who.plant_depts))
    else:
        query = select(SpareUsage).where(SpareUsage.department_id == dept)
    if status:
        query = query.where(SpareUsage.status == status)
    if equipment_id is not None:
        svc.check_equipment(db, equipment_id, dept, who)
        query = query.where(SpareUsage.equipment_id == equipment_id)
    if spare_id is not None:
        query = query.where(SpareUsage.spare_id == spare_id)
    rows, total = _page(db, query.order_by(SpareUsage.id.desc()), page, page_size)
    return {"items": [svc.usage_out(db, row, who, history_only=row.department_id != dept) for row in rows], "total": total}


@router.post("/usages", status_code=201)
def request_usage(body: UsageIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                  dept: int | None = Depends(get_dept)):
    usage = svc.request_usage(db, user, dept, body)
    commit(db)
    return svc.usage_out(db, usage, permissions.who(db, user))


@router.post("/usages/{usage_id:int}/confirm")
def confirm(usage_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user),
            dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.issue", dept)
    svc.lock_stock(db, dept)
    usage = svc.get_usage(db, usage_id, dept, lock=True)
    svc.confirm_usage(db, user, usage)
    commit(db)
    return svc.usage_out(db, usage, who)


@router.post("/usages/{usage_id:int}/cancel")
def cancel(usage_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user),
           dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.view", dept)
    svc.lock_stock(db, dept)
    usage = svc.get_usage(db, usage_id, dept, lock=True)
    permissions.require(usage.requested_by == user.id or who.dept_ok("spare.issue", dept))
    svc.cancel_usage(db, user, usage)
    commit(db)
    return svc.usage_out(db, usage, who)


@router.post("/usages/{usage_id:int}/return")
def return_stock(usage_id: int, body: ReturnIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                 dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.issue", dept)
    svc.lock_stock(db, dept)
    usage = svc.get_usage(db, usage_id, dept, lock=True)
    svc.return_usage(db, user, usage, **body.model_dump())
    commit(db)
    return svc.usage_out(db, usage, who)


@router.get("/locations")
def locations(db: Session = Depends(get_db), user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    """本车间用过的库位（入库 / 移库时选，避免同一个货架写成几种样子）。"""
    svc.require(permissions.who(db, user), "spare.view", dept)
    rows = db.scalars(select(SpareBalance.location).join(SparePart, SparePart.id == SpareBalance.spare_id)
                      .where(SparePart.department_id == dept).distinct())
    return sorted({r for r in rows if r})


@router.get("/movements")
def movements(spare_id: int | None = None, task_id: int | None = None, page: int = Query(1, ge=1),
              page_size: int = Query(50, ge=1, le=500), db: Session = Depends(get_db),
              user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.view", dept)
    query = select(SpareMovement).where(SpareMovement.department_id == dept)
    if spare_id is not None:
        query = query.where(SpareMovement.spare_id == spare_id)
    if task_id is not None:
        query = query.where(SpareMovement.task_id.in_(_task_ids(db, user, dept, task_id)))
    rows, total = _page(db, query.order_by(SpareMovement.id.desc()), page, page_size)
    return {"items": [svc.movement_out(db, row, who) for row in rows], "total": total}


@router.post("/movements/{movement_id:int}/reverse")
def reverse(movement_id: int, body: ReverseIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
            dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.adjust", dept)
    svc.lock_stock(db, dept)
    movement = db.scalar(select(SpareMovement).where(SpareMovement.id == movement_id,
                          SpareMovement.department_id == dept))
    if movement is None:
        raise HTTPException(404)
    # 移库一次两笔：整组按编号锁，两个人各冲正一头也不会互相等
    db.scalars(select(SpareMovement.id).where(SpareMovement.group_id == movement.group_id, SpareMovement.department_id == dept)
               .order_by(SpareMovement.id).with_for_update()).all()
    result = svc.reverse_movement(db, user, movement, **body.model_dump())
    commit(db)
    return svc.movement_out(db, result, who)


@router.get("/{spare_id:int}")
def detail(spare_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user),
           dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.view", dept)
    return svc.part_out(db, svc.get_part(db, spare_id, dept), who)


@router.patch("/{spare_id:int}")
def edit(spare_id: int, body: SpareUpdate, response: Response, db: Session = Depends(get_db),
         user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.manage", dept)
    # 先锁车间再锁备件，和自检、合并、撤销同序。只改别的栏位也要：下面同一行写两次，
    # PostgreSQL 第二次会重新核对车间外键，那时才等车间就会和自检互相等。
    svc.lock_catalog(db, dept)
    part = svc.get_part(db, spare_id, dept, lock=True)
    data = body.model_dump(exclude_unset=True)
    expected, change = data.pop("expected", None), uuid4().hex
    change_undo.lock(db, part)
    before = svc.snapshot(part)
    if expected:
        hidden = equipment_access.hidden_ids(db, who, before["equipment_ids"])  # 窗口里没显示的设备不算别人改过
        shown = before | {"equipment_ids": [i for i in before["equipment_ids"] if i not in hidden]}
        change_undo.check_expected(db, change_undo.SPARE, part, expected, shown)
    svc.save_part(db, user, dept, data, part=part, change=change, who=who)
    changed = change_undo.changed_fields(before, svc.snapshot(part))
    commit(db)
    if changed:
        response.headers[change_undo.HEADER] = change
    translation_service.enqueue_spare(part.id)
    return svc.part_out(db, part, who)


@router.post("/{spare_id:int}/unlink")
def unlink(spare_id: int, body: UnlinkIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
           dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.manage", dept)
    svc.lock_catalog(db, dept)  # 和批量取消关联同序
    part = svc.get_part(db, spare_id, dept, lock=True)
    svc.unlink(db, user, part, body.note, who)
    commit(db)
    return svc.part_out(db, part, who)


@router.delete("/{spare_id:int}", status_code=204)
def delete(spare_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user),
           dept: int | None = Depends(get_dept)):
    svc.require(permissions.who(db, user), "spare.manage", dept)
    svc.lock_catalog(db, dept)
    part = svc.get_part(db, spare_id, dept, lock=True)
    if part.merged_codes or db.scalar(select(SpareUsage.id).where(SpareUsage.spare_id == part.id).limit(1)) or db.scalar(
        select(SpareMovement.id).where(SpareMovement.spare_id == part.id).limit(1)) or db.scalar(
        select(SpareIssue.id).where(SpareIssue.spare_id == part.id).limit(1)) or any(b.quantity or b.reserved_qty for b in part.balances):
        raise HTTPException(409, "spare already used")
    # 未用过的备件仍允许删除，旧码随外键级联清理，操作记录保留可查的编码。
    audit.log(db, user_id=user.id, action="delete", entity="spare_part", entity_id=part.id,
              old={"code": part.code, "name": svc.tri(part, "name"), "previous_codes": svc.previous_codes(db, [part])[part.id]})
    part.equipment = []
    for balance in part.balances:
        db.delete(balance)
    db.delete(part)
    commit(db)


@router.post("/{spare_id:int}/receive")
def receive(spare_id: int, body: ReceiveIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
            dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.receive", dept)
    svc.lock_stock(db, dept)  # 先拿写锁再读单位
    part = svc.get_part(db, spare_id, dept, lock=True)
    if not part.is_active:
        raise HTTPException(400, "spare inactive")
    result = svc.receive(db, user, part, **body.model_dump())
    commit(db)
    return svc.movement_out(db, result, who)


@router.post("/{spare_id:int}/count")
def count(spare_id: int, body: CountIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
          dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.adjust", dept)
    svc.lock_stock(db, dept)
    part = svc.get_part(db, spare_id, dept, lock=True)
    result = svc.count_stock(db, user, part, **body.model_dump())
    commit(db)
    return svc.movement_out(db, result, who)


@router.post("/{spare_id:int}/transfer")
def transfer(spare_id: int, body: TransferIn, db: Session = Depends(get_db), user: User = Depends(get_current_user),
             dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.receive", dept)
    svc.lock_stock(db, dept)  # 先拿写锁再读单位
    part = svc.get_part(db, spare_id, dept, lock=True)
    result = svc.transfer(db, user, part, **body.model_dump())
    commit(db)
    return svc.movement_out(db, result, who)


@router.post("/{spare_id:int}/photo")
async def upload_photo(spare_id: int, file: UploadFile = File(...), db: Session = Depends(get_db),
                       user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.manage", dept)
    part = svc.get_part(db, spare_id, dept, lock=True)
    data = await file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(413, "file too large")
    try:
        path = process_spare_photo(data, Path(get_settings().upload_dir))
    except InvalidImage:
        raise HTTPException(400, "not a supported image") from None
    audit.log(db, user_id=user.id, action="update", entity="spare_part", entity_id=part.id, field="photo", old=part.photo_path, new=path)
    part.photo_path = path
    commit(db)
    return svc.part_out(db, part, who)


@router.delete("/{spare_id:int}/photo")
def delete_photo(spare_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                 dept: int | None = Depends(get_dept)):
    who = permissions.who(db, user)
    svc.require(who, "spare.manage", dept)
    part = svc.get_part(db, spare_id, dept, lock=True)
    audit.log(db, user_id=user.id, action="update", entity="spare_part", entity_id=part.id, field="photo", old=part.photo_path, new=None)
    part.photo_path = None
    commit(db)
    return svc.part_out(db, part, who)


@router.get("/{spare_id:int}/photo", include_in_schema=False)
def photo(spare_id: int, t: str, db: Session = Depends(get_db)):
    part = db.get(SparePart, spare_id)
    if part is None or not part.photo_path or not verify_spare_photo_token(t, spare_id):
        raise HTTPException(404)
    path = Path(get_settings().upload_dir) / part.photo_path
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=43200"})
