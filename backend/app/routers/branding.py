"""系统名称（三种语言，可只填一种，其他语言自动翻译；全部留空 = 默认名称）。读取不需要登录（登录页要显示），修改仅管理员。"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import audit, translation_service
from ..db import get_db
from ..models import AppSetting, User
from ..security import get_current_user, require_admin

router = APIRouter(prefix="/api/branding", tags=["settings"])
KEY = "app_name"
MENU_KEY = "menu_names"
# 能改名的菜单（用户 2026-12-22），和 branding.js 的 MENU_NAMES 一致
MENUS = ("topo_menu", "topology", "camera_topology")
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
def put_branding(body: Branding, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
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


class MenuName(BaseModel):
    zh: str = Field(default="", max_length=MENU_MAX)
    sr: str = Field(default="", max_length=MENU_MAX)
    en: str = Field(default="", max_length=MENU_MAX)


def _menus(db: Session) -> dict[str, dict]:
    row = db.get(AppSetting, MENU_KEY)
    saved = row.value if row and isinstance(row.value, dict) else {}
    return {k: MenuName(**saved.get(k, {})).model_dump() for k in MENUS}


@router.get("/menu")
def get_menu_names(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict[str, MenuName]:
    """菜单名称；空 = 用默认名称。"""
    return _menus(db)


@router.put("/menu")
def put_menu_names(body: dict[str, MenuName], db: Session = Depends(get_db),
                   admin: User = Depends(require_admin)) -> dict[str, MenuName]:
    if unknown := set(body) - set(MENUS):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown menu: {', '.join(sorted(unknown))}")
    old = _menus(db)
    new = dict(old)
    for key, name in body.items():
        names = {k: v.strip() for k, v in name.model_dump().items()}
        if names != old[key]:  # 只填了一种语言：其他语言自动翻译；全部留空 = 默认名称
            names = {k: translation_service.fit(v, MENU_MAX) for k, v in translation_service.fill_names(names).items()}
            audit.log(db, user_id=admin.id, action="update", entity="setting", entity_id=key, field=MENU_KEY,
                      old=old[key], new=names)
        new[key] = names
    if new != old:
        row = db.get(AppSetting, MENU_KEY)
        if row is None:
            db.add(AppSetting(key=MENU_KEY, value=new))
        else:
            row.value = new
        db.commit()
    return new
