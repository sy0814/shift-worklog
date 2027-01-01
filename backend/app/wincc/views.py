"""每厂一份显示设置，车间可另设。车间限制只作用于画面。"""

from sqlalchemy import select, text

from .. import audit, departments
from ..db import begin_sqlite_write
from ..models import AppSetting, Department, Plant, PlantSetting, WinccScreen, Worker, Workshop
from . import texts

REV = "wincc_view_rev"


def revision(db, key, *, lock=False, plant_id=None):
    # 整份替换必须锁同一行，空列表首次并发创建也不能同时通过版本检查。
    if lock:
        begin_sqlite_write(db)
        if plant_id is None:
            db.execute(text("INSERT INTO app_settings (key, value) VALUES (:key, '0') ON CONFLICT DO NOTHING"),
                       {"key": key})
        else:
            db.execute(text("INSERT INTO plant_settings (plant_id, key, value) VALUES (:p, :key, '0') "
                            "ON CONFLICT DO NOTHING"), {"p": plant_id, "key": key})
    row = (db.get(AppSetting, key, with_for_update=lock) if plant_id is None else
           db.get(PlantSetting, (plant_id, key), with_for_update=lock))
    return row.value if row else 0


def items(db, pid):
    row = db.get(PlantSetting, (pid, "wincc_view"))
    return row.value if row else {}


def shop_info(shop):
    return {k: getattr(shop, k) for k in ("id", "name_zh", "name_sr", "name_en")}


def effective(db, w, pid=None):
    if pid is None:
        pid = departments.legacy_plant(db)
    if w.dept_id:
        shop = db.scalar(select(Workshop).join(Department).where(Department.id == w.dept_id))
    else:  # 车间直属人员（0090）不属于任何单位，直接记着车间
        worker = db.get(Worker, w.worker_id) if w.worker_id else None
        shop = db.get(Workshop, worker.workshop_id) if worker and worker.workshop_id else None
    if shop and shop.plant != db.get(Plant, pid).code:
        shop = None
    saved = items(db, pid)
    settings = saved.get("default", {}) | (saved.get(str(shop.id), {}) if shop else {})
    return dict(shop=shop_info(shop) if shop else None, settings=settings)


def screen_ids(db, w, pid):
    query = select(WinccScreen.id).where(WinccScreen.plant_id == pid)
    if not w.plant_ok("wincc.edit", pid):
        ids = effective(db, w, pid)["settings"].get("screens")
        if ids is not None:
            query = query.where(WinccScreen.id.in_(ids))
    return query


def text_scope(db, w, pid):
    # 单厂且能看全部画面时保留原译文表（包括已删除画面的旧译文）。
    if departments.single_plant(db) == pid and (
            w.plant_ok("wincc.edit", pid) or effective(db, w, pid)["settings"].get("screens") is None):
        return None
    screens = db.scalars(select(WinccScreen).where(WinccScreen.id.in_(screen_ids(db, w, pid))))
    return {t for screen in screens for t in texts.collect(screen)}


def save(db, uid, pid, rev, new):
    audit.log(db, user_id=uid, entity="wincc_view", entity_id=0, action="update",
              old=items(db, pid), new=new, extra={"plant_id": pid})
    db.merge(PlantSetting(plant_id=pid, key="wincc_view", value=new))
    db.merge(PlantSetting(plant_id=pid, key=REV, value=rev + 1))


def discard(db, uid, pid, *, screen=None, shop=None):
    # 随删除一起清理，防止 SQLite 重用刚删掉的最大编号时新画面继承可见性。
    rev = revision(db, REV, lock=True, plant_id=pid)
    old = items(db, pid)
    new = {}
    for key, entry in old.items():
        if shop is not None and key == str(shop):
            continue
        if screen is not None and screen in (entry.get("screens") or []):
            entry = entry | {"screens": [i for i in entry["screens"] if i != screen]}
        new[key] = entry
    if old != new:
        save(db, uid, pid, rev, new)
