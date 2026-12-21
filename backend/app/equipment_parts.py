"""Shared equipment-part queries and localized classification labels."""

from sqlalchemy import select

from .models import EquipmentPart
from .schemas import Trilingual

LANGS = ("zh", "sr", "en")
PART_LABEL = ("部件", "Delovi", "Parts")
CATEGORY_LABEL = ("故障类别", "Kategorija kvara", "Fault category")
UNCLASSIFIED = ("未归类", "Nerazvrstano", "Unclassified")
RESULT_LABEL = ("检查结果", "Rezultat provere", "Check result")
# 任务里每台设备的检查结果（task_equipment.result），和前端 i18n.js 的 devres 一致
RESULTS = {
    "normal": ("正常", "Ispravno", "OK"),
    "fixed": ("问题已处理", "Problem otklonjen", "Problem fixed"),
    "pending": ("问题待处理", "Problem nije otklonjen", "Problem not fixed"),
}
CATEGORIES = {
    "electrical": ("电气", "Električni", "Electrical"),
    "mechanical": ("机械", "Mehanički", "Mechanical"),
    "hydraulic": ("液压", "Hidraulični", "Hydraulic"),
    "lubrication": ("润滑", "Podmazivanje", "Lubrication"),
    "instrument": ("仪表", "Instrumenti", "Instrumentation"),
    "other": ("其他", "Ostalo", "Other"),
}


def parts_query():
    return select(EquipmentPart).order_by(EquipmentPart.sort_order, EquipmentPart.id)


def names(part):
    return {lang: getattr(part, f"name_{lang}") for lang in LANGS}


def name(part, lang):
    values = names(part)
    return values[lang] or next((v for v in values.values() if v), "")


def brief(part):
    return Trilingual(**names(part))


def briefs(db, ids):
    if not ids:
        return {}
    return {p.id: brief(p) for p in db.scalars(select(EquipmentPart).where(EquipmentPart.id.in_(ids)))}
