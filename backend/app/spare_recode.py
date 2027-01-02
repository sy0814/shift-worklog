"""按车间换备件编码。预检保存确认过的映射，提交只改编码和修改人、修改时间。"""

import hashlib
import json
from collections import Counter, defaultdict
from itertools import islice
from uuid import uuid4

from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import lazyload

from . import audit, spare_excel as excel, spare_service as service
from .models import Department, SpareEquipment, SpareImportBatch, SpareMerge, SparePart, utcnow


HEAD = {
    "old_code": ("旧编码", "Stara šifra", "Old code"),
    "new_code": ("新编码", "Nova šifra", "New code"),
    "confirm": ("确认", "Potvrda", "Confirm"),
    "name": excel.HEAD["name"],
    "model": ("型号", "Model / tip", "Model"),
}
ALIASES = {
    "old_code": (*HEAD["old_code"], *excel.HEAD["code"], "原编码", "Original code", "Old spare code",
                 "Stara sifra", "Prethodna šifra", "Šifra dela"),
    "new_code": (*HEAD["new_code"], "公司物料代码", "物料代码", "Material code", "Company material code",
                 "New spare code", "Nova sifra", "Šifra materijala", "Šifra materijala kompanije"),
    "confirm": (*HEAD["confirm"], "是否确认", "Confirmed", "Confirmation", "Potvrdi", "Potvrđeno"),
}
COLUMNS = {label.casefold(): key for key, names in ALIASES.items() for label in (key, *names)}
YES = {"是", "yes", "da", "y", "1", "true", "√"}
ERRORS = {
    "old_code": ("请填写旧编码", "Unesite staru šifru", "Enter the old code"),
    "new_code": ("请填写新编码", "Unesite novu šifru", "Enter the new code"),
    "duplicate": ("同一旧编码出现多次", "Stara šifra se ponavlja", "Duplicate old code"),
    "combine": ("多个旧编码对应同一新编码，请先「核对合并」",
                "Više starih šifara ima istu novu šifru. Prvo proverite i spojite delove.",
                "Multiple old codes have the same new code. Review and merge the spares first."),
    "occupied": ("新编码已被备件 {part} 占用", "Novu šifru već koristi deo {part}",
                 "New code is already used by spare {part}"),
    "inactive": ("已停用", "neaktivan", "inactive"),
    "history": ("新编码是备件 {part} 的旧编码", "Nova šifra je prethodna šifra dela {part}",
                "New code was previously used by spare {part}"),
}


def _name(part, lang):
    names = service.tri(part, "name")
    return names.get(lang) or names.get(part.source_lang) or next(filter(None, names.values()), "")


def template(db, dept, lang):
    wb = Workbook()
    wb.remove(wb.active)
    title = ("更换备件编码", "Promena šifara", "Change spare codes")[excel.LANGS.index(lang)]
    ws = excel._sheet(wb, title, [(key, None) for key in HEAD], lang, HEAD)
    for column in "ABCDE":
        ws.column_dimensions[column].number_format = "@"
    parts = (select(SparePart).where(SparePart.department_id == dept, SparePart.is_active.is_(True),
                                     service.current_catalog()).options(lazyload("*")).order_by(SparePart.code))
    for number, part in enumerate(db.scalars(parts), 2):
        for col, value in enumerate((part.code, "", "", _name(part, lang), part.model), 1):
            cell = ws.cell(number, col, value)
            cell.data_type, cell.number_format = "s", "@"
    return excel._bytes(wb)


def _sheet_rows(wb):
    for sheet in wb.worksheets:
        rows = enumerate(sheet.iter_rows(), 1)
        for _, cells in islice(rows, 10):
            keys = [COLUMNS.get(excel._text(c.value).casefold()) for c in cells]
            if "old_code" not in keys or "new_code" not in keys:
                continue
            if any(keys.count(key) > 1 for key in ALIASES):
                raise HTTPException(400, "spare excel headers invalid")
            return rows, {key: i for i, key in enumerate(keys) if key}
    raise HTTPException(400, "spare excel headers invalid")


def _read(content, lang):
    wb = excel.open_book(content)
    result = []
    try:
        rows, columns = _sheet_rows(wb)
        for number, cells in rows:
            fields = {k: cells[i] for k, i in columns.items() if i < len(cells)}
            if not any(excel._text(c.value) for c in fields.values()):
                continue
            if len(result) >= excel.MAX_ROWS:
                raise HTTPException(400, "spare excel too many rows")
            values = {k: cell.value for k, cell in fields.items()}
            confirmed = "confirm" not in columns or excel._text(values.get("confirm")).casefold() in YES
            errors = []
            if confirmed:
                for key in ("old_code", "new_code"):
                    cell = fields.get(key)
                    if cell and cell.data_type == "f":
                        errors.append(excel._err("formula", lang))
                    elif cell and cell.data_type == "e":
                        errors.append(excel._err("code_text", lang))
                    elif not excel._text(values.get(key)):
                        errors.append(ERRORS[key][excel.LANGS.index(lang)])
                    else:
                        errors.extend(excel.code_errors(values.get(key), lang))
            result.append({"row": number, "old_code": excel._text(values.get("old_code")),
                           "new_code": excel._text(values.get("new_code")), "spare_id": None,
                           "name": dict.fromkeys(excel.LANGS), "model": "",
                           "action": "change" if confirmed else "skip", "errors": list(dict.fromkeys(errors))})
    except HTTPException:
        raise
    except Exception:
        # read_only 模式下各工作表的 XML 到迭代时才解析。
        raise HTTPException(400, "spare excel file invalid") from None
    finally:
        wb.close()
    if not result:
        raise HTTPException(400, "spare excel empty")
    return result


def _catalog(db, dept, rows, *, lock=False):
    """只复核确认行涉及的编码，包括空位、合并和历史归属。库存变化不影响换码。"""
    plant = (service.lock_catalog(db, dept) if lock else
             db.scalar(select(Department.plant_id).where(Department.id == dept)))
    codes = {r[key] for r in rows for key in ("old_code", "new_code") if len(r[key]) <= 80}
    query = (select(SparePart).where(SparePart.department_id == dept, SparePart.code.in_(codes))
             .options(lazyload("*")).order_by(SparePart.id))
    parts = {p.code: p for p in db.scalars(query.with_for_update() if lock else query)}
    merged = dict(db.execute(select(SpareMerge.source_code, SparePart.code)
                  .join(SparePart, SpareMerge.target_id == SparePart.id)
                  .where(SparePart.department_id == dept, SpareMerge.source_code.in_(codes))).all())
    history = service.previous_owners(db, dept, codes)
    ids = [p.id for p in parts.values()]
    links = db.execute(select(SpareEquipment.spare_id, SpareEquipment.equipment_id)
                       .where(SpareEquipment.spare_id.in_(ids)))
    # 自动补的译名和图片也可能没有改 updated_at。快照只保存摘要。
    details = [[getattr(p, c.key) for c in SparePart.__table__.columns] for p in parts.values()]
    state = [plant, details, sorted(tuple(link) for link in links), merged, history]
    digest = hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()
    return parts, merged, history, digest


def _validate(rows, parts, merged, history, lang):
    def message(key):
        return ERRORS[key][excel.LANGS.index(lang)]

    old_counts = Counter(r["old_code"] for r in rows)
    targets = defaultdict(set)
    moving = set()
    for row in rows:
        old, new = row["old_code"], row["new_code"]
        targets[new].add(old)
        if old in parts and old not in merged and old != new and new and not row["errors"]:
            moving.add(old)

    for row in rows:
        old, new, errors = row["old_code"], row["new_code"], row["errors"]
        part = parts.get(old)
        if part and old not in merged:
            row.update(spare_id=part.id, name=service.tri(part, "name"), model=part.model)
        if old and old_counts[old] > 1:
            errors.append(message("duplicate"))
        if new and len(targets[new]) > 1:
            errors.append(message("combine"))
        for code in dict.fromkeys((old, new)):
            if code in merged:
                errors.append(f"{code} — {excel._err('merged', lang)} {merged[code]}")
        if old and old not in merged and not part:
            errors.append(excel._err("replaced", lang).format(code=history[old][1])
                          if old in history else excel._err("missing_part", lang))
        if new != old and new not in merged:
            owner = parts.get(new)
            if owner and new not in moving:
                label = " · ".join(filter(None, (new, _name(owner, lang), owner.model,
                                                  message("inactive") if not owner.is_active else "")))
                errors.append(message("occupied").format(part=label))
            elif not owner and new in history and history[new][0] != row["spare_id"]:
                errors.append(message("history").format(part=history[new][1]))
        row["action"] = "error" if errors else "same" if old == new else "change"


def preview(db, user, dept, content, lang):
    rows = _read(content, lang)
    selected = [r for r in rows if r["action"] != "skip"]
    parts, merged, history, digest = _catalog(db, dept, selected)
    _validate(selected, parts, merged, history, lang)
    totals = Counter(r["action"] for r in rows)
    counts = {key: totals[key] for key in ("change", "same", "skip", "error")}
    valid = counts["error"] == 0 and counts["change"] > 0
    token = str(uuid4())
    plan = [{k: r[k] for k in ("old_code", "new_code", "spare_id")} for r in selected] if valid else []
    db.add(SpareImportBatch(id=token, user_id=user.id, department_id=dept, mode="recode", lang=lang,
                            payload={"rows": plan, "valid": valid, "digest": digest}))
    audit.log(db, user_id=user.id, entity="spare_import", entity_id=token, action="import_preview",
              new={"mode": "recode", "rows": len(rows), "valid": valid})
    db.commit()
    return {"token": token, "rows": rows, "counts": counts, "can_commit": valid}


def commit(db, user, dept, token, who):
    batch = excel.claim_batch(db, user, dept, token, who, recode=True)
    if batch.status == "committed":
        return batch.result
    rows = batch.payload["rows"]
    parts, _, _, digest = _catalog(db, dept, rows, lock=True)
    if digest != batch.payload["digest"]:
        raise HTTPException(409, "spare import changed; preview again")
    changes = [r for r in rows if r["old_code"] != r["new_code"]]
    # 两次 flush、一次提交。先腾出整批编码，避免 SQLite 和 PostgreSQL 逐行检查唯一约束。
    prefix = uuid4().hex
    for row in changes:
        part = parts[row["old_code"]]
        service.remember_code(db, part, user, token)
        part.code = f"~{prefix}-{part.id}"
    db.flush()
    now = utcnow()
    for row in changes:
        part = parts[row["old_code"]]
        part.code, part.updated_by, part.updated_at = row["new_code"], user.id, now
        audit.log(db, user_id=user.id, entity="spare_part", entity_id=part.id, action="update",
                  field="code", old=row["old_code"], new=part.code, extra={"batch": token})
    result = {"changed": len(changes)}
    batch.status, batch.result = "committed", result
    audit.log(db, user_id=user.id, entity="spare_import", entity_id=token, action="import",
              new={"mode": "recode", "rows": len(rows), "updated": len(changes)})
    db.commit()
    return result
