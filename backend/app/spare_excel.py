"""Spare workbooks: preview first, then apply one atomic, repeatable batch."""

import io
import hashlib
import re
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, lazyload, selectinload

from . import audit, equipment_access, permissions, spare_matching, spare_service, translation_service
from .db import begin_sqlite_write
from .models import Equipment, SpareBalance, SpareCodeHistory, SpareImportBatch, SpareMovement, SparePart, User, utcnow

LANGS = ("zh", "sr", "en")
MAX_FILE = 10 * 1024 * 1024
MAX_ROWS = 10000
MAX_UNPACKED = 50 * 1024 * 1024
HEAD = {
    "original_code": ("合并前编码", "Šifra pre spajanja", "Pre-merge code"),
    "code": ("备件编码", "Šifra rezervnog dela", "Spare code"),
    "name": ("名称", "Naziv", "Name"),
    "model": ("规格型号", "Model / tip", "Model"),
    "technical_parameters": ("主要技术参数", "Glavni tehnički parametri", "Main technical parameters"),
    "order_number": ("厂家订货号", "Kataloški broj proizvođača", "Manufacturer part number"),
    "manufacturer": ("生产厂家", "Proizvođač", "Manufacturer"),
    "unit": ("单位", "Jedinica", "Unit"),
    "minimum_qty": ("最低库存", "Minimalna zaliha", "Minimum stock"),
    "equipment_codes": ("适用设备编号", "Šifre odgovarajuće opreme", "Applicable equipment codes"),
    "note": ("备注", "Napomena", "Note"),
    "location": ("库位", "Mesto skladištenja", "Location"),
    "quantity": ("数量", "Količina", "Quantity"),
    "reserved_qty": ("待确认预留", "Rezervisano", "Reserved"),
    "available_qty": ("可用数量", "Raspoloživo", "Available"),
    "balance_id": ("库存记录ID", "ID zalihe", "Balance ID"),
    "version": ("库存版本", "Verzija zalihe", "Stock version"),
    "expected_qty": ("账面数量", "Knjigovodstvena količina", "Book quantity"),
    "count_qty": ("实盘数量", "Popisana količina", "Counted quantity"),
    "reason": ("差异原因", "Razlog razlike", "Difference reason"),
    "kind": ("操作类型", "Vrsta promene", "Movement type"),
    "before_qty": ("变动前数量", "Pre promene", "Before quantity"),
    "after_qty": ("变动后数量", "Posle promene", "After quantity"),
    "at": ("登记时间", "Vreme upisa", "Recorded at"),
    "user": ("操作人", "Upisao", "Operator"),
    "worker": ("领用人", "Preuzeo", "Recipient"),
    "task_id": ("任务编号", "Broj zadatka", "Task ID"),
    "equipment": ("设备编号", "Šifra opreme", "Equipment code"),
    "usage_id": ("用料申请编号", "Broj zahteva", "Usage request ID"),
    "movement_id": ("流水编号", "Broj promene", "Movement ID"),
}
ALIASES = {key.lower(): (key, None) for key in HEAD}
for _key, _labels in HEAD.items():
    ALIASES.update({label.casefold(): (_key, None) for label in _labels})
ALIASES.update({"编码": ("code", None), "物料编码": ("code", None), "code": ("code", None),
                "型号": ("model", None), "期初数量": ("quantity", None),
                "技术参数": ("technical_parameters", None), "technical parameters": ("technical_parameters", None),
                "main parameters": ("technical_parameters", None), "tehnički parametri": ("technical_parameters", None),
                "manufacturer order number": ("order_number", None), "订货号": ("order_number", None), "mpn": ("order_number", None), "厂家料号": ("order_number", None),
                "制造商": ("manufacturer", None), "生产厂商": ("manufacturer", None), "厂家": ("manufacturer", None),
                "opening quantity": ("quantity", None), "početna količina": ("quantity", None),
                "实盘数": ("count_qty", None), "actual quantity": ("count_qty", None),
                "expected_version": ("version", None), "expected_quantity": ("expected_qty", None)})
UNITS = {
    "piece": ("个", "kom", "pcs"), "set": ("套", "set", "set"), "device": ("台", "uređaj", "unit"),
    "m": ("米", "m", "m"), "kg": ("千克", "kg", "kg"), "l": ("升", "l", "l"),
}
UNIT_KEYS = {label.casefold(): key for key, labels in UNITS.items() for label in (key, *labels)}
UNIT_KEYS.update({"只": "piece", "件": "piece", "pcs": "piece", "pieces": "piece", "komad": "piece",
                  "komada": "piece", "piece": "piece", "kompl": "set", "komplet": "set", "uredjaj": "device", "metar": "m", "meter": "m", "litre": "l", "liter": "l", "公斤": "kg"})
ERRORS = {
    "replaced": ("该编码已更换为 {code}", "Šifra je promenjena u {code}", "This code has been replaced by {code}"),
    "merged": ("该编码已合并，请使用主编码", "Šifra je spojena, koristite glavnu šifru", "Merged code, use the primary code"),
    "code_text": ("编码必须为文本，请核对前导零或科学计数法", "Šifra mora biti tekst; proverite početne nule i naučni zapis", "Code must be text; check leading zeros and scientific notation"),
    "model": ("新增或无编码备件须填写规格型号", "Za novi deo ili deo bez šifre potreban je model", "Model required for new or uncoded spares"),
    "order_number": ("厂家订货号须为文本，最多200个字符", "Kataloški broj mora biti tekst do 200 znakova", "Manufacturer part number must be text, up to 200 characters"),
    "review": ("请选择已有备件或确认新增，再重新预览", "Izaberite deo ili potvrdite novi, pa ponovite pregled", "Select a spare or confirm a new one, then preview again"),
    "conflict": ("同一备件的多行资料冲突，请核对", "Podaci za isti deo se razlikuju", "Conflicting rows for the same spare"),
    "duplicate_location": ("本表存在重复的编码和库位", "Duplirana šifra i mesto u tabeli", "Duplicate code and location in this sheet"),
    "code_length": ("编码最多80个字符", "Šifra može imati najviše 80 znakova", "Code must be at most 80 characters"),
    "name": ("新增或无编码备件须填写名称", "Za novi deo ili deo bez šifre potreban je naziv", "Name required for new or uncoded spares"),
    "unit": ("单位不支持，请使用个、套、台、米、千克或升", "Jedinica nije podržana: kom, set, uređaj, m, kg ili l", "Unsupported unit; use pcs, set, unit, m, kg or l"),
    "unit_change": ("已有备件的单位不能通过导表修改", "Jedinica postojećeg dela ne može se menjati uvozom", "Import cannot change an existing spare's unit"),
    "quantity": ("数量须为非负数，最多3位小数", "Količina mora biti nenegativna sa najviše 3 decimale", "Quantity must be nonnegative with at most 3 decimal places"),
    "integer": ("个和套的数量必须为整数", "Količina komada i setova mora biti ceo broj", "Piece and set quantities must be whole numbers"),
    "missing_part": ("当前车间没有此备件编码", "Ova šifra ne postoji u trenutnom pogonu", "This spare code does not exist in the current workshop"),
    "equipment": ("适用设备编号不存在、不在当前车间或已停用", "Oprema ne postoji, nije u ovom pogonu ili je neaktivna", "Applicable equipment is missing, outside this workshop or inactive"),
    "location": ("请填写库位，最多120个字符", "Unesite mesto skladištenja, najviše 120 znakova", "Enter a location of at most 120 characters"),
    "initialized": ("该库位已有库存记录，不能再次初始化", "Zaliha za ovo mesto već postoji; ponovna inicijalizacija nije dozvoljena", "This location already has stock history and cannot be initialized again"),
    "balance": ("库存记录和编码、库位不一致", "Zapis zalihe ne odgovara šifri i mestu", "Balance ID does not match the code and location"),
    "version": ("盘点表缺少有效的库存版本，请重新导出", "Nedostaje verzija zalihe; ponovo izvezite popis", "A valid stock version is required; export a new count sheet"),
    "changed": ("库存已变化，请重新导出盘点表核对", "Zaliha je promenjena; ponovo izvezite popis", "Stock changed; export a new count sheet and check again"),
    "reserved": ("实盘数量不能少于待确认预留数量，请先处理用料申请", "Popisana količina ne sme biti manja od rezervisane; prvo obradite zahteve", "Counted stock cannot be below reserved stock; handle pending requests first"),
    "reason": ("请填写盘点差异原因", "Unesite razlog popisne razlike", "Enter the stock-count difference reason"),
    "formula": ("导入单元格不能包含公式，请粘贴为值", "Ćelija ne sme sadržati formulu; nalepite vrednosti", "Import cells cannot contain formulas; paste values instead"),
    "long_model": ("规格型号最多200个字符", "Model može imati najviše 200 znakova", "Model must be at most 200 characters"),
    "long_parameters": ("主要技术参数最多10000个字符", "Glavni tehnički parametri mogu imati najviše 10000 znakova", "Main technical parameters must be at most 10000 characters"),
    "long_manufacturer": ("生产厂家最多200个字符", "Proizvođač može imati najviše 200 znakova", "Manufacturer must be at most 200 characters"),
}
MOVEMENTS = {
    "initial": ("期初入库", "Početna zaliha", "Opening stock"), "receive": ("入库", "Prijem", "Receipt"),
    "in": ("入库", "Prijem", "Receipt"), "issue": ("确认出库", "Izdavanje", "Confirmed issue"),
    "return": ("退回", "Povraćaj", "Return"), "count": ("盘点", "Popis", "Stock count"),
    "transfer_out": ("移出", "Prenos sa mesta", "Transfer out"), "transfer_in": ("移入", "Prenos na mesto", "Transfer in"),
    "reverse": ("冲销", "Storno", "Reversal"), "reversal": ("冲销", "Storno", "Reversal"),
}


def _lang(lang):
    return lang if lang in LANGS else "zh"


def _err(key, lang):
    return ERRORS[key][LANGS.index(_lang(lang))]


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _stamp(value):
    return _aware(value).isoformat()


def _number(value, *, integer=False):
    if value is None or value == "" or isinstance(value, bool):
        raise ValueError("quantity")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("quantity") from None
    if not number.is_finite() or number < 0 or number > Decimal("999999999999.999"):
        raise ValueError("quantity")
    if number != number.quantize(Decimal("0.001")):
        raise ValueError("quantity")
    if integer and number != number.to_integral_value():
        raise ValueError("integer")
    return number


def _header(value):
    value = str(value or "").strip()
    parts = value.rsplit(None, 1)
    lang = parts[1].lower() if len(parts) == 2 and parts[1].lower() in LANGS else None
    return ALIASES.get((parts[0] if lang else value).casefold(), (None, None))[0], lang


def _text(value):
    return str(value).strip() if value is not None else ""


def code_errors(raw, lang, *, required=True):
    code = _text(raw)
    if (required and not code) or (code and (
            not isinstance(raw, str) or re.fullmatch(r"[+-]?\d+(?:\.\d+)?[eE][+-]?\d+", code))):
        yield _err("code_text", lang)
    if len(code) > 80:
        yield _err("code_length", lang)


def _stock(db, part, location):
    return db.scalar(select(SpareBalance).where(SpareBalance.spare_id == part.id, SpareBalance.location == location))


def open_book(content):
    if len(content) > MAX_FILE:
        raise HTTPException(400, "spare excel file too large")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_UNPACKED:
                raise HTTPException(400, "spare excel file too large")
        return load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "spare excel file invalid") from None


def _replay_codes(db, dept, user, lang, source_hash, parts):
    """无编码原表重放跟随原备件。兼容创建时还没记下备件 ID 的旧批次，包括换码互换。"""
    batches = select(SpareImportBatch).where(
        SpareImportBatch.department_id == dept, SpareImportBatch.user_id == user.id,
        SpareImportBatch.mode == "catalog", SpareImportBatch.lang == lang, SpareImportBatch.status == "committed",
    ).order_by(SpareImportBatch.created_at.desc()).limit(50)
    prior = next((b for b in db.scalars(batches) if b.payload.get("source_hash") == source_hash), None)
    if not prior:
        return {}
    rows = [row for row in prior.payload["rows"] if row.get("generated")]
    by_id = {p.id: p.code for p in parts.values()}
    by_id.update({m.source_id: p.code for p in parts.values() for m in p.merged_codes})
    owners = dict(prior.payload.get("created_ids", {}))
    legacy = {r["code"] for r in rows if not r.get("part_id") and r["code"] not in owners}
    if legacy:
        h = SpareCodeHistory
        for code, ident in db.execute(select(h.old_code, h.spare_id).where(
                h.department_id == dept, h.old_code.in_(legacy), h.changed_at >= prior.created_at
        ).order_by(h.changed_at, h.id)):
            owners.setdefault(code, ident)
    result = {}
    for row in rows:
        ident = row.get("part_id") or owners.get(row["code"])
        for n in row.get("source_rows", [row["row"]]):
            result[n] = by_id.get(ident) if ident else row["code"]
    return result


def preview(db: Session, user: User, dept: int, content: bytes, mode: str, lang: str,
            choices=None, equipment_mode="append"):
    lang = _lang(lang)
    if mode not in ("catalog", "initial", "count"):
        raise HTTPException(400, "spare import mode invalid")
    wb = open_book(content)
    source_hash = hashlib.sha256(content).hexdigest()
    try:
        ws = wb.active
        rows = ws.iter_rows()
        columns = [_header(c.value) for c in next(rows, ())]
        keys = {key for key, _ in columns if key}
        needed = {"quantity"} if mode == "initial" else {"count_qty", "version"} if mode == "count" else set()
        if not keys or not needed <= keys or (mode != "catalog" and not {"code", "location"} <= keys):
            raise HTTPException(400, "spare excel headers invalid")
        if mode == "catalog" and not keys & {"code", "name"}:
            raise HTTPException(400, "spare excel headers invalid")
        # 替换预览只能列出本人可见的增减项。确认时重新读取完整关联并保留隐藏项。
        visible = equipment_access.visible(permissions.who(db, user))
        catalog = (select(SparePart).where(SparePart.department_id == dept)
                   .options(selectinload(SparePart.equipment.and_(visible))))
        parts = {p.code: p for p in db.scalars(catalog)}
        archived = {m.source_code for p in parts.values() for m in p.merged_codes}
        parts = {code: p for code, p in parts.items() if code not in archived}
        previous = spare_service.previous_owners(db, dept)
        equipment = {e.code: e for e in db.scalars(select(Equipment).where(
            equipment_access.code_scope(dept), (Equipment.department_id == dept) | Equipment.company_shared,
            Equipment.is_active.is_(True), visible))}
        seen = set()
        payload, public = [], []
        for row_no, cells in enumerate(rows, 2):
            if not any(c.value is not None and c.value != "" for c in cells):
                continue
            if len(payload) >= MAX_ROWS:
                raise HTTPException(400, "spare excel too many rows")
            values, errors, names, notes = {}, [], {}, {}
            for (key, text_lang), cell in zip(columns, cells):
                if key is None:
                    continue
                if cell.data_type == "f":
                    errors.append(_err("formula", lang))
                if key == "name":
                    if _text(cell.value):
                        names[text_lang or lang] = _text(cell.value)
                elif key == "note":
                    if _text(cell.value):
                        notes[text_lang or lang] = _text(cell.value)
                else:
                    values[key] = cell.value
            raw_code = values.get("code")
            code = _text(raw_code)
            generated = not code and mode == "catalog"
            errors.extend(code_errors(raw_code, lang, required=mode != "catalog"))
            if code in archived:
                errors.append(_err("merged", lang))
            elif code not in parts and code in previous:
                errors.append(_err("replaced", lang).format(code=previous[code][1]))
            part = parts.get(code)
            action = "update" if part and mode == "catalog" else "create" if mode == "catalog" else mode
            normalized = {"row": row_no, "code": code, "part_id": part.id if part else None,
                          "generated": generated, "part_stamp": _stamp(part.updated_at) if part else None,
                          "data": {"code": code, "lang": lang}}
            location = _text(values.get("location"))
            if mode != "catalog":
                if (code, location) in seen:
                    errors.append(_err("duplicate_location", lang))
                seen.add((code, location))
            if mode == "catalog":
                if not part and not _text(values.get("model")):
                    errors.append(_err("model", lang))
                order = _text(values.get("order_number"))
                if order:
                    if not isinstance(values["order_number"], str) or len(order) > 200:
                        errors.append(_err("order_number", lang))
                    normalized["data"]["order_number"] = order
                if not part and not names:
                    errors.append(_err("name", lang))
                if names:
                    normalized["data"]["name"] = names
                if notes:
                    normalized["data"]["note"] = notes
                if _text(values.get("model")):
                    normalized["data"]["model"] = _text(values["model"])
                    if len(normalized["data"]["model"]) > 200:
                        errors.append(_err("long_model", lang))
                for field, limit, error_key in (("technical_parameters", 10000, "long_parameters"),
                                                 ("manufacturer", 200, "long_manufacturer")):
                    value = values.get(field)
                    if value is not None and str(value).strip():
                        # Preserve technical notation and line breaks, without
                        # interpreting an empty cell as an instruction to erase.
                        normalized["data"][field] = str(value)
                        if len(str(value)) > limit:
                            errors.append(_err(error_key, lang))
                raw_unit = _text(values.get("unit"))
                if raw_unit:
                    unit = UNIT_KEYS.get(raw_unit.casefold())
                    if unit is None:
                        errors.append(_err("unit", lang))
                    else:
                        normalized["data"]["unit"] = unit
                if values.get("minimum_qty") not in (None, ""):
                    try:
                        normalized["data"]["minimum_qty"] = str(_number(values["minimum_qty"]))
                    except ValueError as error:
                        errors.append(_err(str(error), lang))
                codes = [c.strip() for c in re.split(r"[,;，；\n]+", _text(values.get("equipment_codes"))) if c.strip()]
                if codes:
                    if any(c not in equipment for c in codes):
                        errors.append(_err("equipment", lang))
                    else:
                        normalized["data"]["equipment_ids"] = list(dict.fromkeys(equipment[c].id for c in codes))
            else:
                if part is None:
                    errors.append(_err("missing_part", lang))
                if not location or len(location) > 120:
                    errors.append(_err("location", lang))
                normalized["location"] = location
                balance = _stock(db, part, location) if part else None
                normalized["balance_id"] = balance.id if balance else None
                normalized["version"] = balance.version if balance else None
                try:
                    quantity = _number(values.get("quantity" if mode == "initial" else "count_qty"), integer=bool(part and part.unit in spare_service.INTEGER_UNITS))
                    normalized["quantity"] = str(quantity)
                except ValueError as error:
                    errors.append(_err(str(error), lang))
                    quantity = None
                if mode == "initial":
                    used = balance and (balance.initialized or db.scalar(select(SpareMovement.id).where(SpareMovement.balance_id == balance.id).limit(1)) is not None)
                    if used:
                        errors.append(_err("initialized", lang))
                    normalized["note"] = next(iter(notes.values()), "")
                else:
                    try:
                        supplied_version = int(_number(values.get("version"), integer=True))
                    except ValueError:
                        supplied_version = None
                        errors.append(_err("version", lang))
                    if balance is None or (values.get("balance_id") not in (None, "") and _text(values["balance_id"]) not in (str(balance.id), str(float(balance.id)))):
                        errors.append(_err("balance", lang))
                    elif supplied_version != balance.version:
                        errors.append(_err("changed", lang))
                    if balance and values.get("expected_qty") not in (None, ""):
                        try:
                            if _number(values["expected_qty"]) != Decimal(str(balance.quantity)):
                                errors.append(_err("changed", lang))
                        except ValueError:
                            errors.append(_err("quantity", lang))
                    if balance and quantity is not None and quantity < Decimal(str(balance.reserved_qty)):
                        errors.append(_err("reserved", lang))
                    normalized["version"] = supplied_version
                    normalized["note"] = _text(values.get("reason")) or next(iter(notes.values()), "")
                    if not normalized["note"]:
                        errors.append(_err("reason", lang))
            normalized["errors"] = list(dict.fromkeys(errors))
            payload.append(normalized)
            public.append({"row": row_no, "code": code, "action": action, "location": location,
                           "generated_code": generated, "errors": normalized["errors"]})
        if not payload:
            raise HTTPException(400, "spare excel empty")
    finally:
        wb.close()
    scope = None
    if mode == "catalog":
        generated_codes = (_replay_codes(db, dept, user, lang, source_hash, parts)
                           if any(r["generated"] for r in payload) else {})
        payload, scope = spare_matching.plan(
            payload, public, parts, equipment, generated_codes, choices or {}, equipment_mode == "replace",
            lambda key: _err(key, lang), _stamp,
        )
    token = str(uuid.uuid4())
    errors = [{"row": row["row"], "code": row["code"], "message": message} for row in public for message in row["errors"]]
    summary = {"created": sum(row["action"] in ("create", "initial") for row in public),
               "updated": sum(row["action"] in ("update", "count") for row in public)}
    result = {"token": token, "mode": mode, "total": len(public), "valid": not errors,
              "rows": public, "errors": errors, "summary": summary}
    db.add(SpareImportBatch(id=token, department_id=dept, user_id=user.id, mode=mode, lang=lang,
                            payload={"rows": payload, "valid": not errors, "summary": summary,
                                     "source_hash": source_hash, "scope": scope, "total": len(public),
                                     "equipment_mode": equipment_mode}, status="draft"))
    audit.log(db, user_id=user.id, action="import_preview", entity="spare_import", entity_id=token,
              new={"mode": mode, "rows": len(public), "valid": not errors})
    db.commit()
    return result


def claim_batch(db, user, dept, token, who, *, recode=False):
    begin_sqlite_write(db)
    batch = db.scalar(select(SpareImportBatch).where(SpareImportBatch.id == token,
        SpareImportBatch.mode == "recode" if recode else SpareImportBatch.mode.in_(("catalog", "initial", "count")),
        SpareImportBatch.department_id == dept, SpareImportBatch.user_id == user.id).with_for_update())
    if batch is None:
        raise HTTPException(404, "spare import batch not found")
    permissions.require(who.dept_ok("spare.import", dept))
    permissions.require(who.dept_ok("spare.manage" if batch.mode in ("catalog", "recode") else "spare.adjust", dept))
    if batch.mode == "initial":
        permissions.require(who.dept_ok("spare.receive", dept))
    if batch.status == "committed":
        return batch
    if _aware(batch.created_at) + timedelta(hours=24) < utcnow():
        raise HTTPException(409, "spare import preview expired")
    if not batch.payload.get("valid"):
        raise HTTPException(400, "spare import has errors")
    claimed = db.execute(update(SpareImportBatch).where(SpareImportBatch.id == token,
        SpareImportBatch.status == "draft").values(status="applying"), execution_options={"synchronize_session": False}).rowcount
    if not claimed:
        db.expire(batch)
        if batch.status == "committed":
            return batch
        raise HTTPException(409, "spare import busy")
    return batch


def commit(db: Session, user: User, dept: int, token: str):
    who = permissions.who(db, user)
    batch = claim_batch(db, user, dept, token, who)
    if batch.status == "committed":
        return batch.result
    if batch.mode == "catalog":
        from . import equipment_codes
        equipment_codes.lock(db)
        # Serialize catalog imports per workshop before validating the candidate set.
        spare_service.lock_catalog(db, dept)
        scope = batch.payload.get("scope")
        if scope is None:
            raise HTTPException(409, "spare import changed; preview again")
        if scope["models"]:
            parts = db.scalars(select(SparePart).where(SparePart.department_id == dept, spare_service.current_catalog()).options(lazyload("*")))
            if spare_matching.fingerprint(parts, scope["models"], scope["orders"]) != scope["digest"]:
                raise HTTPException(409, "spare import changed; preview again")
    translated_ids = []
    created_ids = {}
    for row in batch.payload["rows"]:
        part = db.scalar(select(SparePart).where(SparePart.department_id == dept, SparePart.code == row["code"], spare_service.current_catalog()).with_for_update())
        if batch.mode == "catalog":
            if (part.id if part else None) != row["part_id"] or (part and _stamp(part.updated_at) != row["part_stamp"]):
                raise HTTPException(409, "spare import changed; preview again")
            if row["action"] == "unchanged":
                continue
            data = dict(row["data"])
            if "equipment_ids" in data:
                current = {e.id for e in part.equipment} if part else set()
                target = set(data["equipment_ids"])
                hidden = equipment_access.hidden_ids(db, who, current | target)
                if target & hidden or sorted(current - hidden) != row.get("equipment_before"):
                    raise HTTPException(409, "spare import changed; preview again")
            if part is not None:
                for field in ("name", "note"):
                    if field in data:
                        data[field] = {l: getattr(part, f"{field}_{l}") or "" for l in LANGS} | data[field]
            saved = spare_service.save_part(db, user, dept, data, part=part, who=who)
            if part is None and row.get("generated"):
                created_ids[row["code"]] = saved.id
            translated_ids.append(saved.id)
        else:
            if part is None or part.id != row["part_id"]:
                raise HTTPException(409, "spare import changed; preview again")
            balance = _stock(db, part, row["location"])
            if batch.mode == "initial":
                if (balance.id if balance else None) != row["balance_id"] or (balance and balance.version != row["version"]):
                    raise HTTPException(409, "spare import changed; preview again")
                spare_service.receive(db, user, part, f"{token}:{row['row']}", row["location"], row["quantity"], row["note"], initial=True)
            else:
                if balance is None or balance.id != row["balance_id"] or balance.version != row["version"]:
                    raise HTTPException(409, "spare import changed; preview again")
                spare_service.count_stock(db, user, part, f"{token}:{row['row']}", balance.id,
                    row["quantity"], row["version"], row["note"])
    summary = batch.payload["summary"]
    result = {"token": token, "applied": True, "mode": batch.mode, "total": batch.payload.get("total", len(batch.payload["rows"])),
              **summary, "summary": summary}
    batch.status, batch.result = "committed", result
    if created_ids:
        batch.payload = {**batch.payload, "created_ids": created_ids}
    audit.log(db, user_id=user.id, action="import", entity="spare_import", entity_id=token,
              new={"mode": batch.mode, "rows": result["total"], **summary})
    db.commit()
    for part_id in dict.fromkeys(translated_ids):
        translation_service.enqueue_spare(part_id)
    return result


def _sheet(wb, title, columns, lang, headers=HEAD):
    ws = wb.create_sheet(title)
    index = LANGS.index(_lang(lang))
    ws.append([headers[key][index] + (f" {text_lang}" if text_lang else "") for key, text_lang in columns])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="284B63")
    ws.freeze_panes = "A2"
    for number, (key, _) in enumerate(columns, 1):
        ws.column_dimensions[ws.cell(1, number).column_letter].width = 50 if key == "technical_parameters" else 30 if key in ("name", "model", "manufacturer", "note", "equipment_codes", "reason") else 21
        if key in ("code", "name", "model", "technical_parameters", "manufacturer", "order_number", "unit", "equipment_codes", "note", "location", "reason"):
            ws.column_dimensions[ws.cell(1, number).column_letter].number_format = "@"
    return ws


def _append(ws, values):
    ws.append([float(value) if isinstance(value, Decimal) else value for value in values])
    for cell, value in zip(ws[ws.max_row], values):
        if isinstance(value, str):
            cell.data_type = "s"
            cell.number_format = "@"
            if ws.cell(1, cell.column).value in HEAD["technical_parameters"]:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        elif isinstance(value, (Decimal, float)):
            cell.number_format = "0.###"


def _bytes(wb):
    for ws in wb:
        ws.auto_filter.ref = ws.dimensions
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def template(db: Session, dept: int, mode: str, lang: str):
    if mode == "count":
        return count_sheet(db, dept, lang)
    wb = Workbook()
    wb.remove(wb.active)
    keys = ("code", "name", "model", "technical_parameters", "manufacturer", "order_number", "unit", "minimum_qty", "equipment_codes", "note") if mode == "catalog" else ("code", "location", "quantity", "note")
    ws = _sheet(wb, {"zh": "备件资料" if mode == "catalog" else "期初库存", "sr": "Podaci" if mode == "catalog" else "Početna zaliha", "en": "Spare data" if mode == "catalog" else "Opening stock"}[_lang(lang)], [(key, None) for key in keys], lang)
    for column, key in enumerate(keys, 1):
        if key in ("code", "name", "model", "technical_parameters", "manufacturer", "order_number", "unit", "equipment_codes", "note", "location"):
            for row in range(2, 1002):
                ws.cell(row, column).number_format = "@"
    return _bytes(wb)


def inventory_export(db: Session, dept: int, lang: str, q="", equipment_id=None, include_inactive=False, stock_status="all", incomplete="all", *, who=None):
    wb = Workbook()
    wb.remove(wb.active)
    columns = [("code", None)] + [("name", l) for l in LANGS] + [(key, None) for key in ("model", "technical_parameters", "manufacturer", "order_number", "unit", "minimum_qty", "equipment_codes")] + [("note", l) for l in LANGS] + [(key, None) for key in ("quantity", "reserved_qty", "available_qty")]
    ws = _sheet(wb, {"zh": "备件汇总", "sr": "Pregled delova", "en": "Spare summary"}[_lang(lang)], columns, lang)
    detail = _sheet(wb, {"zh": "库位库存", "sr": "Zalihe po mestu", "en": "Stock by location"}[_lang(lang)], [(key, None) for key in ("code", "model", "technical_parameters", "manufacturer", "location", "quantity", "reserved_qty", "available_qty", "balance_id", "version")], lang)
    unit_index = LANGS.index(_lang(lang))
    query = select(SparePart).where(SparePart.department_id == dept, spare_service.current_catalog())
    if not include_inactive:
        query = query.where(SparePart.is_active.is_(True))
    if q.strip():
        pattern = "%" + q.strip() + "%"
        query = query.where(or_(SparePart.code.ilike(pattern), spare_service.alias_matches(pattern), SparePart.model.ilike(pattern),
                                SparePart.technical_parameters.ilike(pattern), SparePart.manufacturer.ilike(pattern), SparePart.order_number.ilike(pattern),
                                *[getattr(SparePart, "name_" + l).ilike(pattern) for l in LANGS]))
    if equipment_id is not None:
        query = query.where(SparePart.equipment.any(id=equipment_id))
    from .spare_service import incomplete_filter
    query = incomplete_filter(query, incomplete)
    rows = db.scalars(query.order_by(SparePart.code)).all()
    visible = spare_service.visible_machines(db, rows, who) if who else None
    for part in rows:
        quantity = sum((Decimal(str(b.quantity)) for b in part.balances), Decimal(0))
        reserved = sum((Decimal(str(b.reserved_qty)) for b in part.balances), Decimal(0))
        available = quantity - reserved
        if stock_status == "in_stock" and available <= 0:
            continue
        if stock_status == "low" and available >= Decimal(str(part.minimum_qty)):
            continue
        values = [part.code, *[getattr(part, f"name_{l}") or "" for l in LANGS], part.model, part.technical_parameters, part.manufacturer, part.order_number,
                  UNITS.get(part.unit, (part.unit,) * 3)[unit_index], part.minimum_qty,
                  "; ".join(e.code for e in part.equipment if visible is None or e.id in visible), *[getattr(part, f"note_{l}") or "" for l in LANGS], quantity, reserved, quantity - reserved]
        _append(ws, values)
        for balance in sorted(part.balances, key=lambda b: b.location):
            _append(detail, [part.code, part.model, part.technical_parameters, part.manufacturer,
                             balance.location, balance.quantity, balance.reserved_qty,
                             Decimal(str(balance.quantity)) - Decimal(str(balance.reserved_qty)), balance.id, balance.version])
    return _bytes(wb)


def count_sheet(db: Session, dept: int, lang: str):
    wb = Workbook()
    wb.remove(wb.active)
    ws = _sheet(wb, {"zh": "盘点表", "sr": "Popis", "en": "Stock count"}[_lang(lang)], [(key, None) for key in
        ("code", "model", "technical_parameters", "manufacturer", "location", "unit", "balance_id", "version", "expected_qty", "count_qty", "reason")], lang)
    unit_index = LANGS.index(_lang(lang))
    for part in db.scalars(select(SparePart).where(SparePart.department_id == dept, SparePart.is_active.is_(True)).order_by(SparePart.code)):
        for balance in sorted(part.balances, key=lambda b: b.location):
            _append(ws, [part.code, part.model, part.technical_parameters, part.manufacturer,
                         balance.location, UNITS.get(part.unit, (part.unit,) * 3)[unit_index],
                         balance.id, balance.version, balance.quantity, None, ""])
    return _bytes(wb)


def movement_export(db: Session, dept: int, lang: str, spare_id=None, task_ids=None, start=None, end=None, *, who=None):
    from .config import get_settings
    from .models import Worker

    wb = Workbook()
    wb.remove(wb.active)
    ws = _sheet(wb, {"zh": "出入库记录", "sr": "Promene zaliha", "en": "Stock movements"}[_lang(lang)], [(key, None) for key in
        ("movement_id", "at", "kind", "code", "original_code", "model", "technical_parameters", "manufacturer", "location", "quantity", "before_qty", "after_qty", "user", "worker", "task_id", "equipment", "usage_id", "note")], lang)
    query = select(SpareMovement).where(SpareMovement.department_id == dept)
    if spare_id is not None:
        query = query.where(SpareMovement.spare_id == spare_id)
    if task_ids is not None:
        query = query.where(SpareMovement.task_id.in_(task_ids))
    if start is not None:
        query = query.where(SpareMovement.at >= start)
    if end is not None:
        query = query.where(SpareMovement.at <= end)
    index = LANGS.index(_lang(lang))
    codes = select(Equipment.id, Equipment.code).where(Equipment.id.in_(query.with_only_columns(SpareMovement.equipment_id)))
    if who:
        codes = codes.where(equipment_access.visible(who))
    equipment_codes = dict(db.execute(codes).all())
    for movement in db.scalars(query.order_by(SpareMovement.id)):
        part = db.get(SparePart, movement.spare_id)
        balance = db.get(SpareBalance, movement.balance_id)
        actor = db.get(User, movement.user_id)
        worker = db.get(Worker, movement.worker_id) if movement.worker_id else None
        _append(ws, [movement.id, _aware(movement.at).astimezone(get_settings().tz).strftime("%Y-%m-%d %H:%M"),
                     MOVEMENTS.get(movement.kind, (movement.kind,) * 3)[index], part.code, movement.original_code, part.model,
                     part.technical_parameters, part.manufacturer,
                     balance.location, movement.quantity, movement.before_qty, movement.after_qty,
                     actor.full_name if actor else "", worker.name if worker else "", movement.task_id,
                     equipment_codes.get(movement.equipment_id, ""), movement.usage_id, movement.note])
    return _bytes(wb)
