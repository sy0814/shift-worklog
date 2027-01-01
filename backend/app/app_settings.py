"""后台可改的配置。"""

from datetime import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AppSetting, Department, Holiday, Plant, PlantSetting, ShiftConfig

DEFAULTS: dict = {
    # 未闭环警示：未完成且（从第一次录入起超过 N 小时 或 已移交 N 次及以上）
    "overdue_hours": 24,
    "overdue_handovers": 3,
}
# 新员工默认密码（不在 DEFAULTS 里，避免通过 GET /api/settings 给所有人看到；只有管理员能读写）
DEFAULT_PASSWORD_KEY = "default_password"
DEFAULT_PASSWORD = "123456"
# 登录页要不要写出默认密码（用户 2026-11-29 要求显示；管理员可以关掉：网络上谁都能看到，没改过密码的新账号可能被别人先登录）
SHOW_DEFAULT_PASSWORD_KEY = "show_default_password"
COLLABORATION = "collaboration_enabled"


def collaboration_enabled(db: Session, *, lock=False) -> bool:
    setting = db.get(AppSetting, COLLABORATION, with_for_update=lock, populate_existing=lock)
    return bool(setting and setting.value is True)


def default_password(db: Session) -> str:
    row = db.get(AppSetting, DEFAULT_PASSWORD_KEY)
    return row.value if row is not None and isinstance(row.value, str) and row.value else DEFAULT_PASSWORD


def show_default_password(db: Session) -> bool:
    row = db.get(AppSetting, SHOW_DEFAULT_PASSWORD_KEY)
    return row.value if row is not None and isinstance(row.value, bool) else True


def plant_for(db: Session, dept: int | None) -> int:
    if dept is None:  # 公司级页面沿用选矿厂
        return db.execute(select(Plant.id).where(Plant.code == "concentrator")).scalar_one()
    return db.execute(select(Department.plant_id).where(Department.id == dept)).scalar_one()


def copy_to_plant(db: Session, plant_id: int) -> None:
    source = db.scalar(select(Plant.id).where(Plant.code == "concentrator"))
    cfg = db.scalar(select(ShiftConfig).where(ShiftConfig.plant_id == source))
    db.add(ShiftConfig(plant_id=plant_id, day_start=cfg.day_start if cfg else time(7),
                       middle_start=cfg.middle_start if cfg else time(15), night_start=cfg.night_start if cfg else time(23)))
    for h in db.scalars(select(Holiday).where(Holiday.plant_id == source)):
        db.add(Holiday(plant_id=plant_id, day=h.day, name=h.name, kind=h.kind))
    for key, value in db.execute(select(PlantSetting.key, PlantSetting.value)
                                 .where(PlantSetting.plant_id == source, PlantSetting.key.in_(DEFAULTS))):
        db.add(PlantSetting(plant_id=plant_id, key=key, value=value))


def get_all(db: Session, plant_id: int) -> dict:
    values = db.execute(select(PlantSetting.key, PlantSetting.value)
                        .where(PlantSetting.plant_id == plant_id, PlantSetting.key.in_(DEFAULTS)))
    return dict(DEFAULTS, plant_id=plant_id) | dict(values.all())


def thresholds(db: Session) -> dict[int, dict]:
    """批量查询只取显式配置的厂。其余厂用 DEFAULTS，绝不回读旧的公司设置。"""
    out = {}
    for row in db.scalars(select(PlantSetting).where(PlantSetting.key.in_(DEFAULTS))):
        out.setdefault(row.plant_id, DEFAULTS.copy())[row.key] = row.value
    return out
