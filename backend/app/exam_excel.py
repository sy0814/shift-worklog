"""题库 Excel。只按列名和图片起始锚点解析；确认时只应用服务端保存的预检结果。"""
import base64
import io
import re
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import timedelta
from xml.etree import ElementTree

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.packaging.relationship import get_dependents, get_rels_path
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import delete, select, update

from . import audit, exam_bank as bank
from .config import get_settings
from .db import SessionLocal
from .exam_bank import LANGS
from .models import ExamImage, ExamImportBatch, ExamQuestion, utcnow

MAX_FILE = 30 * 1024 * 1024
MAX_UNPACKED = 96 * 1024 * 1024
MAX_ROWS = 10000
MAX_TOTAL_PIXELS = 160_000_000
TTL = timedelta(hours=24)
HEADERS = [
    "ID", "Category EN", "Category SR", "Category ZH", "Type", "Difficulty",
    "Question EN", "Question SR", "Question ZH", "Options EN", "Options SR", "Options ZH",
    "Answer", "Explanation EN", "Explanation SR", "Explanation ZH", "Note", "Checked", "Group", "Image",
]
TYPES = {"single choice": "single", "multiple choice": "multi", "fill in the blank": "blank",
         "true/false": "tf", "true / false": "tf"}
LEVELS = {"junior": "easy", "senior": "hard"}


def _open(content):
    if len(content) > MAX_FILE:
        raise HTTPException(400, "exam excel too large")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        files = archive.infolist()
        if len(files) > 3000 or sum(f.file_size for f in files) > MAX_UNPACKED:
            raise HTTPException(400, "exam excel too large")
        for f in files:
            if f.filename.lower().endswith((".xml", ".rels")):
                if f.file_size > MAX_FILE:
                    raise HTTPException(400, "exam excel too large")
                xml = archive.read(f)
                if b"<!DOCTYPE" in xml or b"\x00" in xml:
                    raise HTTPException(400, "exam excel invalid")
    return load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)


def _pictures(archive, sheet):
    # read_only 避免展开稀疏工作表。直接读绘图关系，防止 openpyxl 静默丢弃损坏的图。
    images = defaultdict(list)
    rels = get_rels_path(sheet._worksheet_path)
    if rels not in archive.namelist():
        return images
    for rel in get_dependents(archive, rels):
        if not rel.Type.endswith("/drawing") or rel.TargetMode == "External":
            continue
        drawing = ElementTree.fromstring(archive.read(rel.target))
        refs = {r.Id: r for r in get_dependents(archive, get_rels_path(rel.target))}
        for anchor in drawing:
            row = int(anchor.findtext("{*}from/{*}row", "-1")) + 1
            for pic in anchor.iterfind(".//{*}pic"):
                blip = pic.find(".//{*}blip")
                embed = blip.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
                ref = refs.get(embed)
                images[row].append(ref.target if ref and ref.TargetMode != "External" else None)
    return images


def _text(v):
    return str(v).strip().replace("\r\n", "\n").replace("\r", "\n") if v is not None else ""


def _header(v):
    name = _text(v).lower()
    return "type" if name.replace(" ", "") == "type(single/multi/tf/blank)" else name


def _format(headers, title):
    if title.lower() == "questions" and {"id", "type"} <= headers and headers & {"question en", "question sr", "question zh"}:
        return "standard"
    if {"question id", "question"} <= headers:
        if {"picture", "a", "b", "c", "d"} <= headers:
            return "symbol"
        if {"drawing / system", "question type", "level", "options / response"} <= headers:
            return "drawing"
        if {"category", "type", "difficulty", "options"} <= headers:
            return "original"


def _options(text, standard):
    if not text:
        return {}
    sep = r"\n" if standard else r"(?:(?:[ \t]\||;)[ \t]+|\n[ \t]*)"
    result = {}
    for part in re.split(sep + r"(?=[A-Z]\.\s)", text):
        match = re.fullmatch(r"([A-Z])\.\s+(.+)", part.strip(), re.S)
        if not match or match[1] in result:
            raise ValueError("bad_options")
        result[match[1]] = match[2].strip()
    return result


def _answer(kind, text):
    if not text:
        return None
    if kind == "tf":
        return {"true": True, "false": False}.get(text.lower(), text)
    if kind == "multi":
        return [k.strip().upper() for k in re.split("[,;]", text) if k.strip()]
    if kind == "blank":
        return [[s.strip() for s in group.split("||")] for group in text.split("\n")]
    return text.upper()


def _parse(row, fmt, old):
    previous = old.snapshot.content if old else {}
    leak = previous.get("answer_in_options", False)
    checked = []
    if fmt == "standard":
        def tri(key):
            return {l: row[key + " " + l] for l in LANGS}

        kind = row["type"].lower()
        data = dict(code=row["id"], type=kind, difficulty=row["difficulty"].lower() or None,
                    category=tri("category"), stem=tri("question"), explanation=tri("explanation"),
                    note=row["note"], answer=_answer(kind, row["answer"]),
                    group=row["group"] if "group" in row else previous.get("group", ""))   # 旧表没有这一列：不动
        texts = tri("options")
        if kind == "blank":
            leak |= any(texts.values())
        if kind in ("single", "multi"):
            options = {l: _options(texts[l], True) for l in LANGS}
            data["options"] = [dict(key=key, **{l: options[l].get(key, "") for l in LANGS})
                               for key in sorted(set().union(*options.values()))]
        if row["checked"]:
            # Excel 下拉列表的内容不能带逗号，所以也认分号
            checked = [s.strip().lower() for s in re.split("[,;]", row["checked"]) if s.strip()]
            if len(checked) != len(set(checked)):
                raise ValueError("bad_checked")
    else:
        # 不读取 Candidate Answer。只替换原表提供的英语，译文按选项字母对应。
        drawing = fmt == "drawing"
        kind = TYPES.get(row["question type" if drawing else "type"].lower(), "")
        category = row["drawing / system" if drawing else "category"]
        level = row["level" if drawing else "difficulty"].lower()
        difficulty = LEVELS.get(level, level) or None
        text = row["options / response" if drawing else "options"]
        opts = {}
        if fmt == "symbol":
            kind, category = "single", "Symbol Identification"
            difficulty = previous.get("difficulty")
            opts = {k.upper(): row[k] for k in "abcd"}
        elif kind in ("single", "multi"):
            opts = _options(text, False)
        elif kind == "blank":
            leak = bool(text)
        translated = {o["key"]: o for o in previous.get("options", [])}
        data = dict(previous, code=row["question id"], type=kind, difficulty=difficulty,
                    category=dict(previous.get("category", {}), en=category),
                    stem=dict(previous.get("stem", {}), en=row["question"]),
                    options=[dict(translated.get(k, {}), key=k, en=v) for k, v in opts.items()])
    if kind not in ("single", "multi", "tf", "blank"):
        raise ValueError("unsupported_type")
    if not any(data["stem"].values()):
        raise ValueError("missing_stem")
    content = bank.normalize(bank.Question.model_validate(data), leak)
    langs = bank.check_review(content, [l for l in checked if l != "all"], "all" in checked) if checked else []
    return content, langs


class _Pictures:
    """共享媒体只解码一次，并限制整份工作簿的解码和暂存开销。"""
    def __init__(self, archive):
        self.archive = archive
        self.by_path = {}
        self.blobs = {}
        self.size = self.pixels = 0

    def resolve(self, refs, previous, errors):
        if not refs:
            return previous
        if len(refs) > 1:
            errors.append("image_anchor")
            return None
        path = refs[0]
        if not path or path not in self.archive.NameToInfo:
            errors.append("bad_image")
            return None
        if path not in self.by_path:
            try:
                digest, blob = bank.picture(self.archive.read(path))
            except HTTPException:
                errors.append("bad_image")
                return None
            self.by_path[path] = digest
            with Image.open(io.BytesIO(blob)) as im:
                self.pixels += im.width * im.height
            if self.pixels > MAX_TOTAL_PIXELS:
                raise HTTPException(400, "exam excel too large")
            if digest not in self.blobs:
                self.size += len(blob)
                if self.size > MAX_UNPACKED:
                    raise HTTPException(400, "exam excel too large")
                self.blobs[digest] = base64.b64encode(blob).decode("ascii")
        return self.by_path[path]


def _sheets(wb):
    # 标准文件里即使另附了原表做对比，也只处理 Questions。
    originals = []
    for ws in wb.worksheets:
        ws.reset_dimensions()
        headers = [_header(v) for v in next(ws.iter_rows(values_only=True), ())]
        fmt = _format(set(headers), ws.title)
        if fmt == "standard":
            return [(ws, headers, fmt)]
        if fmt:
            originals.append((ws, headers, fmt))
    return originals


def _read(wb, existing):
    rows, plans = [], []
    pictures = _Pictures(wb._archive)
    seen = set()
    chars = 0
    for ws, headers, fmt in _sheets(wb):
        values = ws.iter_rows(min_row=2, values_only=True)
        images = _pictures(wb._archive, ws)
        key = "id" if fmt == "standard" else "question id"
        for n, values_row in enumerate(values, 2):
            if n > MAX_ROWS + 1 or len(rows) >= MAX_ROWS:
                raise HTTPException(400, "exam excel too large")
            row = defaultdict(str, ((h, _text(v)) for h, v in zip(headers, values_row) if h))
            # 同一个 shared string 可被重复引用，不能只按压缩包大小估算内存。
            chars += sum(map(len, row.values()))
            if chars > MAX_FILE:
                raise HTTPException(400, "exam excel too large")
            if not any(row[h] for h in (key, "question", "question en", "question sr", "question zh", "type", "question type")):
                continue
            code = row[key]
            old = existing.get(code)
            image = old.snapshot.image if old else None
            errors = []
            refs = images.pop(n, [])
            if not code or len(code) > 100:
                errors.append("missing_code")
            elif code in seen:
                errors.append("duplicate_code")
            seen.add(code)
            image = pictures.resolve(refs, image, errors)
            item = dict(sheet=ws.title, row=n, code=code, action="error", errors=errors, warnings=[],
                        type=row["type"] or row["question type"], stem=row["question en"] or row["question"],
                        has_image=bool(image or refs))
            rows.append(item)
            try:
                data, langs = _parse(row, fmt, old)
            except ValidationError:
                errors.append("bad_difficulty")
                continue
            except ValueError as exc:
                errors.append(str(exc))
                continue
            except HTTPException as exc:
                if not errors:
                    errors.append({"exam options invalid": "bad_options", "exam answer required": "bad_answer",
                                   "exam question invalid": "missing_stem"}.get(exc.detail, "bad_checked"))
                continue
            item.update(type=data["type"], stem=next(t for t in data["stem"].values() if t),
                        warnings=bank.warnings(data, image))
            if errors:
                continue
            action = "create" if not old else "update"
            if old and old.snapshot.content == data and old.snapshot.image == image:
                # 内容没变、只在 Checked 里填了核对过的语言：也要变成已核对。停用的题不自动恢复。
                approved = old.review.approved_langs if old.review else []
                if old.question.status == "disabled" or not langs or langs == approved:
                    action, langs = "unchanged", []
            item["action"] = action
            plans.append(dict(action=action, code=code, data=data if action != "unchanged" else None,
                              expect=[old.question.id, old.question.revision] if old else None,
                              image=image, langs=langs))
        for n in sorted(images):
            rows.append(dict(sheet=ws.title, row=n, code="", action="error", type="", stem="",
                             has_image=True, errors=["image_anchor"], warnings=[]))
    if not rows:
        raise HTTPException(400, "exam excel invalid")
    return rows, plans, pictures.blobs


def preview(db, user, dept, content):
    existing = {q.code: bank.Entry(q, v, r, name) for q, v, r, name in db.execute(bank.current(dept))}
    try:
        wb = _open(content)
        try:
            rows, plans, blobs = _read(wb, existing)
        finally:
            wb.close()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "exam excel invalid") from None
    actions = Counter(r["action"] for r in rows)
    summary = dict(create=actions["create"], update=actions["update"], unchanged=actions["unchanged"],
                   errors=actions["error"], warnings=sum(bool(r["warnings"]) for r in rows),
                   approve=sum(bool(p["langs"]) for p in plans),
                   no_answer=sum("no_answer" in r["warnings"] for r in rows),
                   images=sum(r["has_image"] for r in rows))
    token = str(uuid.uuid4())
    valid = not summary["errors"]
    needed = {p["image"] for p in plans if p["action"] != "unchanged"}
    payload = {"rows": plans, "images": {k: v for k, v in blobs.items() if k in needed}} if valid else {}
    db.add(ExamImportBatch(id=token, department_id=dept, user_id=user.id, payload=payload))
    audit.log(db, user_id=user.id, action="import_preview", entity="exam_import", entity_id=token, extra=summary)
    db.commit()
    return dict(token=token, valid=valid, total=len(rows), rows=rows, summary=summary)


def commit(db, user, dept, token):
    b = ExamImportBatch
    scope = (b.id == token, b.user_id == user.id, b.department_id == dept)
    # SQLite 忽略 FOR UPDATE。先锁定本批次，等候中的重复请求会读到已提交的 result。
    db.execute(update(b).where(*scope, b.result.is_(None)).values(id=token))
    batch = db.scalar(select(b).where(*scope, b.created_at > utcnow() - TTL))
    if not batch:
        raise HTTPException(404, "exam not found")
    if batch.result is not None:
        return batch.result
    if not batch.payload:
        raise HTTPException(400, "exam import has errors")
    plans = batch.payload["rows"]
    codes = [p["code"] for p in plans]
    stmt = bank.current(dept).where(ExamQuestion.code.in_(codes)).with_for_update(of=ExamQuestion)
    existing = {q.code: bank.Entry(q, v, r, name) for q, v, r, name in db.execute(stmt)}
    for plan in plans:
        entry = existing.get(plan["code"])
        actual = [entry.question.id, entry.question.revision] if entry else None
        if plan["expect"] != actual:
            raise HTTPException(409, "exam import changed")
    result = dict(created=0, updated=0, unchanged=0, approved=0)
    for plan in plans:
        if plan["action"] == "unchanged":
            result["unchanged"] += 1
            continue
        image = plan["image"]
        encoded = batch.payload["images"].pop(image, None)
        if encoded:
            bank.store_image(db, image, base64.b64decode(encoded))
        bank.save(db, user, dept, existing.get(plan["code"]), plan["data"], image,
                  action="approve" if plan["langs"] else "update", langs=plan["langs"], imported=True)
        result[plan["action"] + "d"] += 1
        result["approved"] += int(bool(plan["langs"]))
    batch.result = result
    batch.payload = None
    audit.log(db, user_id=user.id, action="import", entity="exam_import", entity_id=token, extra=result)
    db.commit()
    return result


def cleanup():
    with SessionLocal() as db:
        count = db.execute(delete(ExamImportBatch).where(ExamImportBatch.created_at <= utcnow() - TTL)).rowcount
        if count:
            audit.log(db, user_id=None, action="delete", entity="exam_import", entity_id="expired", extra={"count": count})
        db.commit()


def _text_cell(cell):
    cell.data_type = "s"
    cell.number_format = "@"
    cell.alignment = Alignment(vertical="top", wrap_text=True)


def export(db, entries):
    book = Workbook()
    sheet = book.active
    sheet.title = "Questions"
    sheet.freeze_panes = "B2"
    sheet.append(HEADERS)
    for i, cell in enumerate(sheet[1], 1):
        cell.font = Font(bold=True)
        sheet.column_dimensions[get_column_letter(i)].width = 45 if cell.value.startswith(("Question", "Options", "Explanation")) else 24
    for n, entry in enumerate(entries, 2):
        v = entry.snapshot
        data = v.content
        checked = [l.upper() for l in entry.review.approved_langs] if entry.review else []
        if checked and bank.all_correct(data):
            checked.append("ALL")
        sheet.append([data["code"], *(data["category"][l] for l in LANGS), data["type"], data["difficulty"],
                      *(data["stem"][l] for l in LANGS), *(bank.options_text(data, l) for l in LANGS),
                      bank.answer_text(data), *(data["explanation"][l] for l in LANGS),
                      data["note"], ",".join(checked), data.get("group", ""), ""])
        for col in range(1, len(HEADERS) + 1):
            _text_cell(sheet.cell(n, col))
        if v.image:
            pic = ExcelImage(io.BytesIO(db.get(ExamImage, v.image).data))
            scale = min(150 / pic.width, 120 / pic.height, 1)
            pic.width, pic.height = pic.width * scale, pic.height * scale
            sheet.add_image(pic, f"{get_column_letter(len(HEADERS))}{n}")
            sheet.row_dimensions[n].height = 95
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def results(data, lang):
    book = Workbook(write_only=True)
    tz = get_settings().tz

    def tr(zh, sr, en):
        return {"zh": zh, "sr": sr, "en": en}[lang]

    def local(v):
        return (v.get(lang) or v.get("en") or v.get("sr") or v.get("zh")) if v else ""

    def time(value):
        return value.astimezone(tz).replace(tzinfo=None, microsecond=0) if value else None

    def table(title, headers, widths):
        sheet = book.create_sheet(title)
        sheet.freeze_panes = "B2"
        row = []
        for i, (label, width) in enumerate(zip(headers, widths), 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
            cell = WriteOnlyCell(sheet, label)
            cell.font = Font(bold=True)
            row.append(cell)
        sheet.append(row)
        return sheet

    def append(sheet, values):
        # 姓名、评语、题干都可能以等号开头，显式写文本。
        row = []
        for value in values:
            if isinstance(value, str):
                value = WriteOnlyCell(sheet, re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", value))
                _text_cell(value)
            row.append(value)
        sheet.append(row)

    name, team = tr("姓名", "Ime", "Name"), tr("班组", "Ekipa", "Team")
    category = tr("分类", "Kategorija", "Category")
    correct, total = tr("答对", "Tačno", "Correct"), tr("总题", "Ukupno", "Total")
    pending = tr("待复核", "Za proveru", "Pending")
    people = table(tr("成绩", "Rezultati", "Results"),
                   [name, team, tr("状态", "Status", "Status"), tr("开始", "Početak", "Started"),
                    tr("交卷", "Predato", "Submitted"), correct, total, tr("得分%", "Rezultat %", "Score %"),
                    tr("是否及格", "Položeno", "Passed"), pending, tr("评语", "Komentar", "Comment")],
                   [24, 22, 18, 22, 22, 12, 12, 14, 15, 15, 65])
    groups = table(tr("分类得分", "Po kategoriji", "By category"), [name, team, category, correct, total, pending],
                   [24, 22, 32, 12, 12, 15])
    items = table(tr("题目正确率", "Tačnost po pitanju", "Question accuracy"),
                  [tr("题号", "Šifra", "Code"), category, tr("题干", "Pitanje", "Question"),
                   tr("作废", "Poništeno", "Cancelled"), tr("已答", "Odgovoreno", "Answered"), correct,
                   tr("答错", "Netačno", "Wrong"), pending, tr("正确率%", "Tačnost %", "Accuracy %")],
                  [16, 28, 60, 16, 16, 12, 12, 15, 16])
    status = dict(assigned=tr("未开始", "Nije započeto", "Not started"),
                  in_progress=tr("进行中", "U toku", "In progress"),
                  submitted=tr("已交卷", "Predato", "Submitted"), absent=tr("缺考", "Odsutan", "Absent"))
    yes_no = {True: tr("是", "Da", "Yes"), False: tr("否", "Ne", "No"), None: pending}
    for p in data["people"]:
        s = p["score"]
        score = [s["correct"], s["total"], s["percent"], yes_no[s["passed"]], s["pending"]] if s else [None] * 5
        person = [p["name"], local(p["team"])]
        append(people, [*person, status[p["status"]], time(p["started_at"]), time(p["submitted_at"]),
                        *score, local(p["comment"])])
        for group in p["by_category"]:
            append(groups, [*person, local(group["category"]), group["correct"], group["total"], group["pending"]])
    for item in data["items"]:
        n = item["correct"] + item["wrong"]
        append(items, [item["code"], local(item["category"]), local(item["stem"]), yes_no[item["void"]],
                       item["answered"], item["correct"], item["wrong"], item["pending"],
                       item["correct"] * 100 // n if n else None])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
