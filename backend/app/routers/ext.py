"""CLI / MCP 共用的外部只读接口。只接受个人令牌，不接受网页登录凭据。"""

import hashlib
import re
import threading
from collections import OrderedDict
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .. import api_keys, areas, assistant, departments, permissions, spare_service
from ..api_privacy import Mask
from ..db import get_db
from ..models import ApiKey, Department, Plant, User, utcnow
from ..schemas import Lang, TaskKind
from ..task_service import aware
from . import duty, equipment_stats
from .wincc_out import _busy, _limit


class _Route(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def private(request):
            try:
                return await handle(request)
            except RequestValidationError:
                # 默认校验错误会把用户输入（例如 worker=真名）原样带回。
                raise HTTPException(422, "invalid query") from None

        return private


router = APIRouter(prefix="/api/ext/v1", tags=["ext"], route_class=_Route)
_bearer = HTTPBearer(scheme_name="ExternalApi", bearerFormat="mka_…", auto_error=False)
_requests, _failures = OrderedDict(), OrderedDict()
_heavy = threading.BoundedSemaphore(2)


def _units(db, w):
    """单位必须同时在网页可切换的范围和接口授权内，借调本身不授予单位权限。"""
    q = select(Department).join(Plant).where(Department.is_active, Plant.enabled)
    scope = w.scope("api.use")
    if scope == "dept" or not departments.can_switch(db, w.user):
        ids = areas.departments_of(db, w.user) if scope == "dept" else departments.switchable(db, w.user, who=w)
        home = departments.dept_of_user(db, w.user)
        q = q.where(Department.id.in_(ids | ({home} if home else set())))
    if scope == "plant":
        q = q.where(Department.id.in_(w.plant_depts))
    return list(db.scalars(q.order_by(Department.sort_order, Department.id)))


def _target(db, w, units, header):
    dept = departments.current(db, w.user, header)
    available = {d.id: d for d in units if w.dept_ok("api.use", d.id) and departments.sees(w, d.id)}
    if header is not None:
        permissions.require(str(dept) == header and dept in available, "not your department")
        return available[dept]
    # 默认单位可能已停用。代管单位仍须由客户端明确选中，不能擅自进入代管身份。
    return available.get(dept) or next(iter(available.values()), None)


class _Context(assistant.Ctx):
    key: ApiKey
    units: list[Department]
    mask: Mask

    def __post_init__(self):
        if self.dept is not None:  # 没有当前单位时，/me 只列可选单位，不回退到已停用的单位。
            super().__post_init__()

    def history_equipment(self, name):
        equipment_stats.require_stats(self.who)
        rows = super().history_equipment(name)  # 已按 equipment_access.visible 和位号所属厂筛选
        for e in rows:
            equipment_stats.require_timeline(self.who, e)
        return rows

    def duty_slot(self, which):
        # 按首页实际显示的班次、借调和忙闲状态，只取在岗人员。
        slot = duty.duty(which, self.db, self.user, self.dept)
        people = slot.managers + slot.top + [p for team in slot.teams for p in team.workers]
        return slot.shift_date, slot.shift_kind, [(self.worker_name(p.worker), p.team_id, p.status)
                                                   for p in people if p.status in duty.ON_DUTY]

    def query(self, fn, args):
        params = args.model_dump(exclude={"lang"}, exclude_none=True)
        if any(self.mask.forbidden(params[k]) for k in ("keyword", "team", "query", "equipment") if params.get(k)):
            raise HTTPException(422, "names are hidden in this api")
        self.lang = args.lang
        data = fn(self, **params)
        # 资料链接只在 AI 问答网页里能点，对外保持原来的格式：documents 是名称列表，段落没有 link
        if fn is assistant.tool_search_documents:
            for hit in data.get("results", []):
                hit.pop("link", None)
        elif fn is assistant.tool_equipment_history:
            for e in data.get("equipment", []):
                e["documents"] = [d["title"] for d in e["documents"]]
        return {"data": self.mask.clean(data)}


def _access(tool: api_keys.Tool | None = None):
    def authorize(request: Request, response: Response, db: Session = Depends(get_db),
                  header: str | None = Header(default=None, alias="X-Department"),
                  auth: HTTPAuthorizationCredentials | None = Depends(_bearer)):
        permissions.require(api_keys.enabled(db), "external api is off")
        # 部署时 uvicorn 只信任 127.0.0.1 上的 Caddy，不直接采用请求中的转发头。
        ip = request.client.host if request.client else ""
        token = auth.credentials if auth else ""
        now = utcnow()
        w = None
        if re.fullmatch(r"mka_[A-Za-z0-9_-]{43}", token):
            digest = hashlib.sha256(token.encode()).hexdigest()
            found = db.execute(select(ApiKey, User).join(User).where(ApiKey.digest == digest, ApiKey.expires_at > now)).first()
            if found:
                row, user = found
                user.acting_header = header
                w = api_keys.authorized(db, user)
        if w is None:
            _limit(_failures, ip, 30)
            raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": "Bearer"})
        _limit(_requests, row.digest, 60)
        permissions.require(tool is None or tool in row.tools)
        if header is not None:
            permissions.require(len(request.headers.getlist("X-Department")) == 1
                                and bool(re.fullmatch("[1-9][0-9]{0,9}", header)) and int(header) <= 2147483647,
                                "not your department")
        units = _units(db, w)
        target = _target(db, w, units, header)
        permissions.require(target is not None or tool is None, "not your department")
        if len(request.query_params) != len(request.query_params.multi_items()):
            raise HTTPException(422, "invalid query")
        costly = tool in ("equipment_history", "search_documents")
        if costly and not _heavy.acquire(blocking=False):
            _busy(1)
        try:
            ctx = _Context(db, user, w, target.id if target else None, "zh", company=False,
                           plant_id=target.plant_id if target else None)
            ctx.key, ctx.units, ctx.mask = row, units, Mask(db, user.id)
            response.headers["Cache-Control"] = "no-store"
            yield ctx
            cutoff = now - timedelta(minutes=1)
            if row.last_used_at is None or aware(row.last_used_at) <= cutoff:
                db.execute(update(ApiKey).where(ApiKey.id == row.id, ApiKey.digest == row.digest,
                           or_(ApiKey.last_used_at.is_(None), ApiKey.last_used_at <= cutoff))
                           .values(last_used_at=now, last_ip=ip).execution_options(synchronize_session=False))
                db.commit()
        finally:
            if costly:
                _heavy.release()

    return Depends(authorize, scope="function")


Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$")]


class Common(BaseModel, extra="forbid"):
    lang: Lang = "zh"


class Tasks(Common):
    keyword: Term | None = None
    equipment: Term | None = None
    team: Term | None = None
    status: Literal["any", "open", "not_started", "in_progress", "done", "handed_over", "discarded"] = "any"
    kind: TaskKind | None = None
    date_from: date | None = None
    date_to: date | None = None
    overdue_only: bool = False
    limit: int = Field(default=20, ge=1, le=40)


class History(Common):
    equipment: Term
    days: int = Field(default=180, ge=7, le=1095)


class Duty(Common):
    which: Literal["current", "next"] = "current"


class Documents(Common):
    query: Term
    equipment: Term | None = None


class Spares(Common):
    keyword: Term


@router.get("/me")
def me(args: Annotated[Common, Query()], ctx: _Context = _access()):
    units = [dict(id=d.id, name=ctx.mask.text(assistant._l(d, "name", args.lang))) for d in ctx.units]
    return dict(tools=ctx.key.tools, departments=units, department_id=ctx.dept, names_hidden=True,
                expires_at=aware(ctx.key.expires_at))


@router.get("/tasks")
def tasks(args: Annotated[Tasks, Query()], ctx: _Context = _access("search_tasks")):
    return ctx.query(assistant.tool_search_tasks, args)


@router.get("/equipment-history")
def history(args: Annotated[History, Query()], ctx: _Context = _access("equipment_history")):
    return ctx.query(assistant.tool_equipment_history, args)


@router.get("/on-duty")
def on_duty(args: Annotated[Duty, Query()], ctx: _Context = _access("on_duty")):
    return ctx.query(assistant.tool_on_duty, args)


@router.get("/documents")
def documents(args: Annotated[Documents, Query()], ctx: _Context = _access("search_documents")):
    return ctx.query(assistant.tool_search_documents, args)


@router.get("/spares")
def spares(args: Annotated[Spares, Query()], ctx: _Context = _access("search_spares")):
    spare_service.require(ctx.who, "spare.view", ctx.dept)
    return ctx.query(assistant.tool_search_spares, args)
