"""留痕：写日志的工具函数 + 数据库层禁止修改/删除 audit_log。"""

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from .models import AuditLog, Equipment, EquipmentPart


def _norm(v: Any) -> Any:
    # SQLite 读回的时间是 naive（库里统一存 UTC），比较前补上时区
    if isinstance(v, datetime) and v.tzinfo is None:
        return v.replace(tzinfo=timezone.utc)
    return v


def _s(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False, default=str)


def log(
    db: Session,
    *,
    user_id: int | None,
    action: str,
    entity: str,
    entity_id: Any,
    field: str | None = None,
    old: Any = None,
    new: Any = None,
    extra: dict | None = None,
) -> None:
    # entity_id / field 是 String(50)：PostgreSQL 超长会报错（例如手机上很长的导入文件名），截断，完整的放进 extra
    eid = str(entity_id)
    if len(eid) > 50:
        extra = (extra or {}) | {"entity_id": eid}
        eid = eid[:49] + "…"
    if field is not None and len(field) > 50:
        extra = (extra or {}) | {"field": field}
        field = field[:49] + "…"
    db.add(
        AuditLog(
            user_id=user_id,
            action=action,
            entity=entity,
            entity_id=eid,
            field=field,
            old_value=_s(old),
            new_value=_s(new),
            extra=extra,
        )
    )


def log_changes(
    db: Session,
    obj: Any,
    changes: dict[str, Any],
    *,
    user_id: int | None,
    entity: str,
    entity_id: Any,
    action: str = "update",
    extra: dict | None = None,
) -> bool:
    """把 changes 里与 obj 当前值不同的字段写入 obj，并逐字段留痕。返回是否有改动。"""
    changed = False
    for field, new in changes.items():
        old = _norm(getattr(obj, field))
        if old == _norm(new):
            continue
        setattr(obj, field, new)
        log(db, user_id=user_id, action=action, entity=entity, entity_id=entity_id,
            field=field, old=old, new=new, extra=extra)
        changed = True
    return changed


def _ident(value):
    if isinstance(value, str) and len(value) <= 10 and value.isdecimal():
        value = int(value)
    if type(value) is int and 0 < value <= 2**31 - 1:
        return value


def _parsed(raw):
    try:
        return json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None


def _snapshot(field, raw):
    """新建时写整份快照，修改时只写单列。兼容格式不完整的旧记录。"""
    if field in ("equipment_id", "equipment_part_id"):
        return {field: raw}
    if field not in (None, "devices", "equipment_ids"):
        return {}
    data = _parsed(raw)
    snapshot = data if field is None else {field: data}
    if not isinstance(snapshot, dict):
        return {}
    for key in ("equipment_ids", "devices"):
        if key in snapshot and not isinstance(snapshot[key], list):
            snapshot[key] = []
    return snapshot


def _device_ids(row: AuditLog, restricted: bool) -> tuple[set[int], set[int]]:
    """改前、改后都算。任务历史还需核对新建快照里的设备，管理员操作记录保持原样。"""
    equipment, parts = set(), set()
    if row.field is None and not restricted:
        return equipment, parts
    for raw in (row.old_value, row.new_value):
        data = _snapshot(row.field, raw)
        equipment.add(_ident(data.get("equipment_id")))
        equipment.update(map(_ident, data.get("equipment_ids", [])))
        parts.add(_ident(data.get("equipment_part_id")))
        for item in data.get("devices", []):
            if isinstance(item, dict):
                equipment.add(_ident(item.get("equipment_id")))
                parts.add(_ident(item.get("part_id")))
    return equipment - {None}, parts - {None}


class DeviceNames:
    """按当前台账批量查设备编号、部件名，操作记录用整页，任务历史按条取。"""

    def __init__(self, db: Session, rows: list[AuditLog], lang: str, who=None):
        from . import equipment_access as access
        self.restricted = who is not None and access.view_plants(who) is not None
        self.ids = {r.id: _device_ids(r, self.restricted) for r in rows}
        equipment = {i for ids, _ in self.ids.values() for i in ids}
        parts = {i for _, ids in self.ids.values() for i in ids}
        codes = select(Equipment.id, Equipment.code).where(Equipment.id.in_(equipment))
        names = select(EquipmentPart).where(EquipmentPart.id.in_(parts))
        if who:
            codes = codes.where(access.visible(who))
            names = names.where(EquipmentPart.equipment_id.in_(access.ids(who)))
        self.codes = dict(db.execute(codes).all()) if equipment else {}
        found = db.scalars(names) if parts else []
        self.parts = {p.id: getattr(p, f"name_{lang}") or p.name_zh or p.name_sr or p.name_en or f"#{p.id}"
                      for p in found}

    def for_row(self, row: AuditLog):
        if row.field is None:
            return {"equipment_codes": {}, "part_names": {}}
        equipment, parts = self.ids[row.id]
        return {
            "equipment_codes": {i: self.codes[i] for i in equipment if i in self.codes},
            "part_names": {i: self.parts[i] for i in parts if i in self.parts},
        }

    def history_value(self, field, raw):
        """任务历史只返回可见设备的改前、改后值，库里的留痕不动。"""
        if not self.restricted or raw is None:
            return raw
        if field == "equipment_id":
            return raw if _ident(raw) in self.codes else None
        if field == "equipment_part_id":
            return raw if _ident(raw) in self.parts else None
        if field not in (None, "equipment_ids", "devices"):
            return raw
        snapshot = _snapshot(field, raw)
        if not snapshot:
            return None
        if "equipment_part_id" in snapshot and _ident(snapshot["equipment_part_id"]) not in self.parts:
            snapshot["equipment_part_id"] = None
        if "equipment_ids" in snapshot:
            snapshot["equipment_ids"] = [i for i in snapshot["equipment_ids"] if _ident(i) in self.codes]
        if "devices" in snapshot:
            snapshot["devices"] = [d for d in snapshot["devices"]
                                   if isinstance(d, dict) and _ident(d.get("equipment_id")) in self.codes]
            for item in snapshot["devices"]:
                if "part_id" in item and _ident(item["part_id"]) not in self.parts:
                    item["part_id"] = None
        if "equipment_id" in snapshot and _ident(snapshot["equipment_id"]) not in self.codes:
            snapshot["equipment_id"] = next(iter(snapshot.get("equipment_ids", [])), None)
            for key in ("equipment_part_id", "fault_category"):
                if key in snapshot:
                    snapshot[key] = None
        return _s(snapshot if field is None else snapshot[field])


_SQLITE_TRIGGERS = [
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
]

_PG_TRIGGERS = [
    """CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION 'audit_log is append-only'; END; $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log",
    """CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
       FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()""",
]


def install_append_only_guard(conn: Connection) -> None:
    stmts = _PG_TRIGGERS if conn.dialect.name == "postgresql" else _SQLITE_TRIGGERS
    for s in stmts:
        conn.execute(text(s))


@event.listens_for(AuditLog.__table__, "after_create")
def _after_create(target, conn, **kw):
    install_append_only_guard(conn)
