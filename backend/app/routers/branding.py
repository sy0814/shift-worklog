"""系统名称（三种语言，可只填一种，其他语言自动翻译；全部留空 = 默认名称）。读取不需要登录（登录页要显示），修改仅管理员。
顶部菜单（/menu）：每个车间各自改名、隐藏 / 显示，权限 menu.manage。"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import audit, permissions, translation_service
from ..db import get_db
from ..departments import get_dept
from ..models import AppSetting, Department, User
from ..security import get_current_user, require_company_admin

router = APIRouter(prefix="/api/branding", tags=["settings"])
KEY = "app_name"
# 顶部菜单，每个车间各一份（用户 2026-12-24，存 departments.menu），和 branding.js 的 MENU_NAMES 一致
# people 是「人员与排班」总入口，attendance、schedule 是其中的标签，沿用各自的改名和隐藏设置。
MENUS = ("home", "tasks", "projects", "equipment", "spares", "assistant", "topo_menu", "topology", "camera_topology", "wincc",
         "people", "attendance", "schedule", "admin")
MENU_KEEP = ("home", "admin")  # 只能改名：首页是登录后落脚的页面，「菜单设置」自己在「管理」里，隐藏了就改不回来
MENU_MAX = 40  # 太长会把顶部菜单挤乱


class Branding(BaseModel):
    zh: str = Field(default="", max_length=100)
    sr: str = Field(default="", max_length=100)
    en: str = Field(default="", max_length=100)


def _get(db: Session) -> Branding:
    row = db.get(AppSetting, KEY)
    return Branding(**(row.value if row and isinstance(row.value, dict) else {}))


@router.get("", response_model=Branding)
def get_branding(db: Session = Depends(get_db)):
    return _get(db)


@router.put("", response_model=Branding)
def put_branding(body: Branding, db: Session = Depends(get_db), admin: User = Depends(require_company_admin)):
    old = _get(db)
    new = Branding(**{k: v.strip() for k, v in body.model_dump().items()})
    if any(new.model_dump().values()):  # 只填了一种语言：其他语言自动翻译（全部留空 = 用默认名称）
        new = Branding(**{k: translation_service.fit(v, 100) for k, v in translation_service.fill_names(new.model_dump()).items()})
    if new != old:
        row = db.get(AppSetting, KEY)
        if row is None:
            db.add(AppSetting(key=KEY, value=new.model_dump()))
        else:
            row.value = new.model_dump()
        audit.log(db, user_id=admin.id, action="update", entity="setting", entity_id=KEY,
                  field=KEY, old=old.model_dump(), new=new.model_dump())
        db.commit()
    return new


class MenuItem(BaseModel):
    zh: str = Field(default="", max_length=MENU_MAX)
    sr: str = Field(default="", max_length=MENU_MAX)
    en: str = Field(default="", max_length=MENU_MAX)
    hidden: bool = False  # 在菜单里隐藏了（页面和数据都还在，可以再显示）


def _menus(dep: Department | None) -> dict[str, MenuItem]:
    saved = (dep.menu if dep else None) or {}
    return {k: MenuItem(**saved.get(k, {})) for k in MENUS}


@router.get("/menu")
def get_menu(db: Session = Depends(get_db), dept: int | None = Depends(get_dept)) -> dict[str, MenuItem]:
    """当前车间的顶部菜单；名称空 = 用默认名称。"""
    return _menus(db.get(Department, dept) if dept else None)


@router.put("/menu")
def outdated(_: User = Depends(get_current_user)):
    raise HTTPException(status.HTTP_409_CONFLICT, "page outdated, please refresh")  # 旧页面（系统设置里全厂一份的菜单名称）


@router.put("/menu/{key}")
def put_menu(key: str, body: MenuItem, db: Session = Depends(get_db), user: User = Depends(get_current_user),
             dept: int | None = Depends(get_dept)) -> dict[str, MenuItem]:
    """改当前车间的一个菜单：改名、隐藏 / 显示。"""
    permissions.require(permissions.who(db, user).dept_ok("menu.manage", dept))
    if key not in MENUS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown menu: {key}")
    if body.hidden and key in MENU_KEEP:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "this menu cannot be hidden")
    names = {k: v.strip() for k, v in body.model_dump(exclude={"hidden"}).items()}
    if names != _menus(db.get(Department, dept))[key].model_dump(exclude={"hidden"}):  # 只填了一种语言：其他语言自动翻译；全部留空 = 默认名称
        names = {k: translation_service.fit(v, MENU_MAX) for k, v in translation_service.fill_names(names).items()}
    dep = db.get(Department, dept, with_for_update=True, populate_existing=True)  # 翻译可能很慢，翻完再锁
    if dep is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    old = _menus(dep)[key]
    old_names = old.model_dump(exclude={"hidden"})
    if names != old_names:
        audit.log(db, user_id=user.id, action="update", entity="menu", entity_id=f"{dep.code}/{key}",
                  field="menu_names", old=old_names, new=names)
    if body.hidden != old.hidden:
        audit.log(db, user_id=user.id, action="update", entity="menu", entity_id=f"{dep.code}/{key}",
                  field="menu_hidden", old=old.hidden, new=body.hidden)
    dep.menu = (dep.menu or {}) | {key: names | {"hidden": body.hidden}}
    db.commit()
    return _menus(dep)
