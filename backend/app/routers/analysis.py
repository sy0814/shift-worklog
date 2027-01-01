"""AI 工作量分析：系统管理员（全厂）、有「AI 工作量分析」权限的车间管理员（本车间）。"""

from datetime import date, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ai_terms, analysis, audit, departments, feishu, llm_config, permissions, report_schedule
from ..analysis_html import CSP, render_html
from ..config import get_settings
from ..departments import get_dept
from ..db import get_db
from ..models import AiReport, AppSetting, Team, User
from ..schemas import UTCDateTime
from ..security import get_current_user, require_company_admin, require_ops

router = APIRouter(prefix="/api/analysis", tags=["analysis"])
MAX_DAYS = 93


class ReportIn(BaseModel):
    plant_id: int | None = None
    start: date
    end: date
    team_id: int | None = None
    lang: str = Field(default="zh", pattern="^(zh|sr|en)$")


class ReportBrief(BaseModel):
    id: int
    plant_id: int | None
    company: bool
    created_at: UTCDateTime
    created_by_name: str
    start: date
    end: date
    team_id: int | None
    department_id: int | None = None
    lang: str
    status: str
    model: str
    finished_at: UTCDateTime | None
    kind: str = "manual"  # manual / daily / weekly / monthly
    feishu_status: str | None = None


class ReportOut(ReportBrief):
    has_html: bool = False
    stats: dict | None
    report_md: str | None
    error: str | None
    usage: dict | None


def _brief(r: AiReport, names: dict) -> dict:
    return dict(id=r.id, plant_id=r.plant_id, company=r.company, created_at=r.created_at, created_by_name=names.get(r.created_by, ""), start=r.start,
                end=r.end, team_id=r.team_id, department_id=r.department_id, lang=r.lang, status=r.status, model=r.model,
                finished_at=r.finished_at, kind=r.kind or "manual", feishu_status=r.feishu_status)


def _names(db: Session) -> dict:
    return dict(db.execute(select(User.id, User.full_name)).all())


def _get(db: Session, user: User, report_id: int) -> AiReport:
    w = permissions.who(db, user)
    permissions.require(w.has("analysis"))
    r = db.get(AiReport, report_id)
    if r is not None:
        if w.scope("analysis") == "all":
            return r
        if not r.company and r.plant_id is not None:
            if w.plant_ok("analysis", r.plant_id):
                return r
            dept = r.department_id or departments.dept_of_team(db, r.team_id)
            if w.scope("analysis") == "dept" and w.dept_ok("analysis", dept) and r.plant_id == (w.acting_plant or w.home_plant):
                return r
    raise HTTPException(404)


def _report_plant(db, w, dept, shown=None, *, by_team=False):
    # 单厂沿用 get_dept 的规则，无权切换时仍看本人单位。多厂不能把失效的单位头当成默认厂。
    # 只指定班组的请求能直接从班组找到厂。
    if not by_team or w.user.acting_header:
        shown = departments.page_plant(db, w, shown)
    return departments.target_plant(shown, db, dept)


@router.post("", response_model=ReportOut, status_code=201)
def create_report(body: ReportIn, db: Session = Depends(get_db), admin: User = Depends(get_current_user),
                  dept: int | None = Depends(get_dept)):
    """分析当前车间（选了班组就只分析这个班组）。"""
    if body.end < body.start or (body.end - body.start).days >= MAX_DAYS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"range must be 1..{MAX_DAYS} days")
    w = permissions.who(db, admin)
    permissions.require(w.has("analysis"))
    analysis.lock(db)
    team = db.get(Team, body.team_id) if body.team_id is not None else None
    if body.team_id is not None and (team is None or not w.dept_ok("analysis", team.department_id)):
        raise HTTPException(404, "team not found")
    dept = team.department_id if team else dept
    permissions.require(w.dept_ok("analysis", dept))
    pid = _report_plant(db, w, dept, body.plant_id, by_team=team is not None)
    if not llm_config.current().configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "AI API not configured")
    if analysis.busy(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "another analysis is running")
    r = AiReport(created_by=admin.id, plant_id=pid, start=body.start, end=body.end, team_id=body.team_id, department_id=dept,
                 lang=body.lang,
                 status="pending", model=llm_config.current().use("analysis")[0])
    db.add(r)
    db.flush()
    audit.log(db, user_id=admin.id, action="create", entity="ai_report", entity_id=r.id,
              new=body.model_dump(mode="json"), extra={"plant_id": pid})
    db.commit()
    analysis.start_in_background(r.id)
    return ReportOut(**_brief(r, _names(db)), stats=None, report_md=None, error=None, usage=None)


@router.get("", response_model=list[ReportBrief])
def list_reports(limit: int = Query(default=30, le=200), company: bool = False, plant_id: int | None = None,
                 db: Session = Depends(get_db),
                 user: User = Depends(get_current_user), dept: int | None = Depends(get_dept)):
    """当前车间的报告。"""
    w = permissions.who(db, user)
    q = select(AiReport).where(AiReport.company == company)
    if company:
        permissions.require(w.scope("analysis") == "all")
        if plant_id is not None:
            raise HTTPException(409, "record changed by others")
    elif plant_id is not None:
        # 按历史记录的厂查全厂报告，包括后来调走的单位。
        permissions.require(w.plant_ok("analysis", plant_id))
        q = q.where(AiReport.plant_id == plant_id)
    else:
        permissions.require(w.dept_ok("analysis", dept))
        pid = _report_plant(db, w, dept)
        q = q.where(AiReport.department_id == dept, AiReport.plant_id == pid)
    names = _names(db)
    rows = db.scalars(q.order_by(AiReport.id.desc()).limit(limit)).all()
    return [_brief(r, names) for r in rows]


# ---------- 定期报表（日报 / 周报 / 月报）和飞书：系统管理员 ----------

class ScheduleOne(BaseModel):
    enabled: bool = False
    time: str = Field(default="07:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    lang: str = Field(default="zh", pattern="^(zh|sr|en)$")
    feishu: bool = False
    bot_ids: list[int] | None = None


class ScheduleIn(BaseModel):
    plant_id: int | None = None
    company: bool = False
    daily: ScheduleOne
    weekly: ScheduleOne
    monthly: ScheduleOne
    mask_names: bool = False


class FeishuIn(BaseModel):
    url: str | None = Field(default=None, max_length=500)  # None = 不改；"" = 清掉
    secret: str | None = Field(default=None, max_length=200)


class LangIn(BaseModel):
    lang: str = Field(default="zh", pattern="^(zh|sr|en)$")


def _schedule_out(db: Session, admin: User, pid: int | None, company=False) -> dict:
    common = feishu.shared(db)
    local = common and common.accepts(pid, company)
    hint = feishu.hint(db) if local and admin.is_ops else None
    # 暂停的群仍显示为已选，改时间或语言不能把它从计划里抹掉。实际发送只找启用的群。
    bots = [dict(id=b.id, name=b.name, topics=b.topics, enabled=b.enabled) for b in feishu.configured_bots(db)
            if b.accepts(pid, company) and not set(report_schedule.KINDS).isdisjoint(b.topics)]
    reports = report_schedule.settings(db, pid, company=company)
    for kind, plan in reports.items():
        if "bot_ids" in plan:
            plan["bot_ids"] = [b["id"] for b in bots if kind in b["topics"] and b["id"] in plan["bot_ids"]]
    return {"plant_id": pid, "company": company, "reports": reports, "mask_names": analysis.mask_names(db),
            "bots": bots, "feishu_others": sum(b["enabled"] and b["id"] != 0 for b in bots),
            "feishu": {"configured": hint is not None, "hint": hint,
                       "has_secret": bool(local and admin.is_ops and feishu.has_secret(db))}}


def _scope(db, admin, plant_id, company, *, write=False):
    if company:
        if plant_id is not None:
            raise HTTPException(409, "record changed by others")
        return None
    return departments.page_plant(db, permissions.who(db, admin), plant_id, write=write)


@router.get("/schedule")
def get_schedule(plant_id: int | None = None, company: bool = False,
                 db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    return _schedule_out(db, admin, _scope(db, admin, plant_id, company), company)


@router.put("/schedule")
def put_schedule(body: ScheduleIn, plant_id: int | None = None, company: bool | None = None,
                 db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    if (company is not None and company != body.company) or (plant_id is not None and body.plant_id not in (None, plant_id)):
        raise HTTPException(409, "record changed by others")
    analysis.lock(db)
    pid = _scope(db, admin, body.plant_id if body.plant_id is not None else plant_id, body.company, write=True)
    old = {"reports": report_schedule.settings(db, pid, company=body.company), "mask_names": analysis.mask_names(db)}
    data = body.model_dump(include=set(report_schedule.KINDS), exclude_none=True)
    bots = [b for b in feishu.configured_bots(db) if b.accepts(pid, body.company)]
    for kind, plan in data.items():
        if plant_id is None and "plant_id" not in body.model_fields_set and not body.company and "bot_ids" not in plan:
            # 旧单厂网页没有选群控件，不能因改时间就把指定的收件群扩大到所有订阅群。
            if "bot_ids" in old["reports"][kind]:
                plan["bot_ids"] = old["reports"][kind]["bot_ids"]
        if "bot_ids" in plan:
            allowed = {b.id for b in bots if kind in b.topics}
            if not set(plan["bot_ids"]) <= allowed or len(set(plan["bot_ids"])) != len(plan["bot_ids"]):
                raise HTTPException(422, "invalid report recipients")
    reports = report_schedule.save(db, data, pid, company=body.company)
    if "mask_names" in body.model_fields_set:
        db.merge(AppSetting(key=analysis.MASK_NAMES_KEY, value=body.mask_names))
    db.flush()
    audit.log(db, user_id=admin.id, action="update", entity="report_schedule", entity_id=0,
              old=old, new={"reports": reports, "mask_names": analysis.mask_names(db)},
              extra={"plant_id": pid, "company": body.company})
    db.commit()
    return _schedule_out(db, admin, pid, body.company)


def _legacy_bot(db):
    pid = departments.legacy_plant(db)
    bot = feishu.shared(db)
    if bot and bot.plant_id != pid:
        raise HTTPException(409, "record changed by others")
    return pid


@router.put("/feishu")
def put_feishu(body: FeishuIn, db: Session = Depends(get_db), admin: User = Depends(require_ops)):
    feishu.bump_revision(db)
    pid = _legacy_bot(db)
    if body.url == "":
        report_schedule.remove_bot(db, 0)
    try:
        feishu.save(db, url=body.url, secret=body.secret)
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid feishu webhook") from None
    # 地址和密钥本身不进操作记录
    audit.log(db, user_id=admin.id, action="update", entity="feishu_webhook", entity_id=0,
              extra={"plant_id": pid},
              new={"url": "cleared" if body.url == "" else ("changed" if body.url else "unchanged"),
                   "secret": "cleared" if body.secret == "" else ("changed" if body.secret else "unchanged")})
    db.commit()
    return _schedule_out(db, admin, pid) if admin.is_company_admin else {"plant_id": pid}


@router.post("/feishu/test", status_code=204)
def test_feishu(body: LangIn, db: Session = Depends(get_db), _: User = Depends(require_ops)):
    _legacy_bot(db)
    try:
        report_schedule.send_test(db, body.lang)
    except feishu.FeishuError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"feishu: {e}") from None


@router.post("/{report_id}/feishu", response_model=ReportBrief)
def resend_feishu(report_id: int, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    """把这份报告（再）发到飞书一次。"""
    r = _get(db, admin, report_id)
    if r.status != "done":
        raise HTTPException(status.HTTP_409_CONFLICT, "HTML report unavailable")
    report_schedule.send(db, r)
    audit.log(db, user_id=admin.id, action="feishu", entity="ai_report", entity_id=r.id,
              extra={"plant_id": r.plant_id, "company": r.company}, new={"result": r.feishu_status})
    db.commit()
    return _brief(r, _names(db))


@router.get("/{report_id}", response_model=ReportOut)
def get_report(report_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = _get(db, user, report_id)
    return ReportOut(**_brief(r, _names(db)), has_html=r.report_json is not None,
                     stats=r.stats, report_md=ai_terms.clean(r.report_md, r.lang), error=r.error, usage=r.usage)


@router.get("/{report_id}/html", response_class=HTMLResponse)
def get_report_html(report_id: int, download: bool = False, sections: str | None = None,
                    db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    r = _get(db, user, report_id)
    if r.status != "done" or r.report_json is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "HTML report unavailable")
    generated = r.finished_at or r.created_at
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)
    html = render_html(ai_terms.report(r.report_json, r.lang), r.stats, r.lang,
                       department_name=report_schedule.scope_name(db, r),
                       generated_at=generated.astimezone(get_settings().tz).strftime("%Y-%m-%d %H:%M"),
                       sections=[key.strip() for key in sections.split(",")] if sections is not None else None)
    headers = {"Content-Security-Policy": CSP, "Cache-Control": "no-store"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="ai-report-{r.start}-{r.end}.html"'
        audit.log(db, user_id=user.id, action="export", entity="ai_report", entity_id=r.id,
                  extra={"plant_id": r.plant_id, "company": r.company})
        db.commit()
    return HTMLResponse(html, headers=headers)


@router.post("/{report_id}/retry", response_model=ReportBrief)
def retry_report(report_id: int, db: Session = Depends(get_db), admin: User = Depends(get_current_user)):
    analysis.lock(db)
    r = _get(db, admin, report_id)
    if r.status != "failed":
        raise HTTPException(status.HTTP_409_CONFLICT, "only failed reports can be retried")
    if not analysis.same_scope(db, r):
        raise HTTPException(409, "record changed by others")
    if analysis.busy(db):
        raise HTTPException(409, "another analysis is running")
    r.status, r.error, r.finished_at, r.feishu_status = "pending", None, None, None
    audit.log(db, user_id=admin.id, action="retry", entity="ai_report", entity_id=r.id,
              extra={"plant_id": r.plant_id, "company": r.company})
    db.commit()
    analysis.start_in_background(r.id)
    return _brief(r, _names(db))
