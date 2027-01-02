"""设备资料库：图纸、说明书（用户 2026-12-15）。

- 文件存 upload_dir/docs/<设备 id>/<uuid>.<扩展名>，跟照片一起备份
- PDF / Word(.docx) / 文本：上传时抽出文字，按页分段（每段 ≤ CHUNK 字）存 equipment_doc_chunks，给 AI 问答按关键词查
- CAD 图纸：浏览器读出原文，服务器按已有短语拼译文
- 图片、扫描版 PDF：只存文件（text_status = none），AI 读不了里面的内容（不做 OCR：服务器没有显卡，太慢）
"""

import hashlib
import logging
import re
import subprocess
import threading
import time
import unicodedata
import uuid
from itertools import chain, groupby
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .models import DrawingTranslation, Equipment, EquipmentDoc, EquipmentDocChunk

log = logging.getLogger(__name__)

MAX_BYTES = 200 * 1024 * 1024  # 一个文件最多 200 MB
CHUNK = 1500
MAX_CHARS = 2_000_000  # 一个文件最多存 200 万字文字（约 1000 页）
CAD_TYPES = ("application/acad", "application/dxf")
KINDS = ("manual", "drawing", "other")
# 能上传的文件；能抽文字的是 pdf / docx / txt
EXTS = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".txt": "text/plain",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".dwg": "application/acad",
    ".dxf": "application/dxf",
    ".zip": "application/zip",
}


class DocError(ValueError):
    pass


def root() -> Path:
    return Path(get_settings().upload_dir)


def ext_of(filename: str) -> str:
    return Path(filename or "").suffix.lower()


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r", "\n")
    text = re.sub(r"[ \t　]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def extract(src: Path, ext: str, *, max_pages: int | None = None,
            timeout: float | None = None) -> tuple[list[tuple[int | None, str]], int | None]:
    """抽文字（从硬盘上的文件读，大文件不整个放进内存）：返回 ([(页码, 文字)], 页数)。读不出文字返回 ([], 页数)。出错抛异常。"""
    if ext == ".pdf":
        from .drawing_translate import _pdf  # 在子进程里读：大文件不卡网站

        got = _pdf(do="text", path=str(Path(src).resolve()), first=max_pages, max_chars=MAX_CHARS, timeout=timeout)
        if "error" in got:
            raise DocError(got["error"])
        pages = [(n, t) for n, raw in got["pages"] if (t := _clean(raw))]
        return pages, got["count"]
    if ext == ".docx":
        import docx

        d = docx.Document(str(src))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        t = _clean("\n".join(parts))
        return ([(None, t)] if t else []), None
    if ext == ".txt":
        with open(src, "rb") as f:
            data = f.read(MAX_CHARS * 4)
        for enc in ("utf-8-sig", "gb18030", "cp1250", "latin-1"):
            try:
                t = _clean(data.decode(enc))
                break
            except UnicodeDecodeError:
                continue
        return ([(None, t)] if t else []), None
    return [], None


def chunks(pages: list[tuple[int | None, str]]) -> list[tuple[int | None, str]]:
    """按页再切成 ≤ CHUNK 字的段，尽量在换行处断开。"""
    out, total = [], 0
    for page, text in pages:
        start = 0  # 大图的文字都在一页，避免每切一段就复制整个余下的字符串
        while start < len(text) and total < MAX_CHARS:
            end = start + CHUNK
            if end < len(text):
                cut = text.rfind("\n", start + CHUNK // 2, end)
                if cut > 0:
                    end = cut
            piece = text[start:end]
            start = end
            while start < len(text) and text[start].isspace():
                start += 1
            out.append((page, piece))
            total += len(piece)
    return out


# 同大小文件串行到提交为止，避免并发上传创建两份。生产环境另加跨进程事务锁。
_upload_locks = [threading.Lock() for _ in range(64)]
_index_lock = threading.Lock()


def upload_lock(size: int | None):
    return _upload_locks[hash(size) % len(_upload_locks)]


def file_digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _existing(db: Session, size: int, digest: str, eid: int) -> tuple[EquipmentDoc | None, str | None]:
    # 升级前没有摘要的记录只检查相同大小的文件。软删除的记录也可复用原文件。
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text
        db.execute(text("SELECT pg_advisory_xact_lock(7391, :size)"), {"size": size})
    rows = db.scalars(select(EquipmentDoc).where(
        EquipmentDoc.size == size, or_(EquipmentDoc.sha256 == digest, EquipmentDoc.sha256.is_(None))
    ).order_by(EquipmentDoc.id))
    shared = None
    for row in rows:
        path = file_path(row)
        if not path.is_file() or path.stat().st_size != size:
            continue
        if row.sha256 is None:
            row.sha256 = file_digest(path)
        if row.sha256 == digest:
            if row.equipment_id == eid and row.is_active:
                return row, row.path
            shared = shared or row.path
    return None, shared


def _extract(db: Session, doc: EquipmentDoc) -> None:
    had = doc.text_chars or 0  # 以前读过（重新读一遍，或者 OCR 识别的）
    try:
        texts, pages = extract(file_path(doc), ext_of(doc.filename))
        parts = chunks(texts)
    except Exception:  # 损坏或加密的文档也允许下载
        doc.text_status = "ok" if had else "failed"
        return
    if had and sum(len(t) for _, t in parts) * 2 < had:  # 扫描件的 OCR 文字比文件里的多：留着原来的
        doc.text_status = "ok"
        return
    doc.pages = pages
    _add_chunks(db, doc, parts)


def _add_chunks(db, doc, parts):
    if doc.text_chars:
        clear_chunks(db, doc.id, None)
    doc.text_status = "ok" if parts else "none"
    doc.text_chars = sum(len(t) for _, t in parts)
    _store_chunks(db, doc.id, None, parts)


def clear_chunks(db: Session, doc_id: int, lang: str | None) -> None:
    db.execute(delete(EquipmentDocChunk).where(EquipmentDocChunk.doc_id == doc_id, EquipmentDocChunk.lang == lang))


def _store_chunks(db, doc_id, lang, parts):
    for i, (page, text) in enumerate(parts):
        db.add(EquipmentDocChunk(doc_id=doc_id, lang=lang, page=page, seq=i, text=text))


def index_cad(db: Session, doc: EquipmentDoc, items: list[tuple[str, str]]) -> list[str]:
    """原文只收一次。以后同一张图再打开时可以补齐译文，或更新重新翻译的文字。"""
    from . import drawing_translate as dt

    saved = {}
    c = EquipmentDocChunk
    for lang, text in db.execute(select(c.lang, c.text).where(c.doc_id == doc.id).order_by(c.seq)):
        saved.setdefault(lang, []).append((None, text))
    db.commit()  # 读完就还连接，拼全文、切段时不占事务
    original = chunks([(None, _clean("\n".join(t for t, _ in items)))])
    if doc.text_status != "unread" and original != saved.get(None, []):
        return sorted(lang for lang in saved if lang)

    # 太长的不会拿去翻译，译文里保留原文，不用等它
    chinese = [item for item in items if len(item[0]) <= dt.MAX_TEXT and dt.CJK.search(item[0])]
    updates = {}
    for lang in dt.LANGS:
        rows = dt.fetch(db, lang, chinese)
        db.commit()
        if len(rows) != len(chinese) or any(r.status == "pending" for r in rows.values()):
            continue
        if not any(r.status == "ok" for r in rows.values()):
            continue
        lines = []
        for item in items:
            row = rows.get(item)
            if row and row.status == "ok":
                lines.append(row.full)
                if row.short and row.short != row.full:
                    lines.append(row.short)
            else:
                lines.append(item[0])
        parts = chunks([(None, _clean("\n".join(lines)))])
        if parts and parts != saved.get(lang):
            updates[lang] = parts

    if doc.text_status == "unread":
        _add_chunks(db, doc, original)
    for lang, parts in updates.items():
        clear_chunks(db, doc.id, lang)
        _store_chunks(db, doc.id, lang, parts)
    return [lang for lang in dt.LANGS if lang in saved or lang in updates]


# Windows 不让删正在读的 PDF。值为 True 表示读完后还要删掉已被替换的文件。
_reading_translations: dict[str, bool] = {}


def remove_translation_file(path: str) -> None:
    """调用者持有翻译队列锁。"""
    if path in _reading_translations:
        _reading_translations[path] = True
        return
    try:
        (root() / path).unlink(missing_ok=True)
    except OSError:
        log.warning("无法删除旧译文 %s", path, exc_info=True)


def index_translation(tid: int | None = None, *, until: float | None = None, first: bool = False) -> bool:
    """翻译线程读刚做好的文件，定时任务补一份旧译文。只在领文件、写回时锁队列。"""
    from .drawing_translate import queue_lock

    t = DrawingTranslation
    with queue_lock, SessionLocal() as db:
        query = select(t.id, t.path).join(EquipmentDoc).where(
            EquipmentDoc.is_active.is_(True), t.status == "done", t.path.is_not(None),
            t.indexed_path.is_distinct_from(t.path), t.path.not_in(list(_reading_translations)))
        if tid is not None:
            query = query.where(t.id == tid)
        job = db.execute(query.order_by(t.id).limit(1)).first()
        if not job:
            return False
        tid, path = job
        timeout = until - time.monotonic() if until is not None else None
        if timeout is not None and timeout < 1:
            return False
        _reading_translations[path] = False
    try:
        try:
            pages, _ = extract(root() / path, ".pdf", timeout=timeout)
            parts = chunks(pages)
        except Exception as exc:
            # 只剩一部分时间时超时，留到下一轮。给足一轮还读不了的文件不反复试。
            if isinstance(exc, subprocess.TimeoutExpired) and until is not None and not first:
                return False
            log.warning("无法读取译文 %s 的文字：%s", path, exc)
            parts = []
        with queue_lock, SessionLocal() as db:
            row = db.get(t, tid)
            # 每次重译都有新文件名。读旧文件期间可能已换版，甚至已删掉译文。
            if row and row.path == path and row.status == "done" and row.indexed_path != path:
                clear_chunks(db, row.doc_id, row.lang)
                _store_chunks(db, row.doc_id, row.lang, parts)
                row.indexed_path = path
                db.commit()
        return True
    finally:
        with queue_lock:
            if _reading_translations.pop(path):
                remove_translation_file(path)


def index_pending(doc_id: int | None = None) -> None:
    """后台串行提取，重启后定时任务接续未完成的文件。定时的一次最多做 45 秒，剩下的下一分钟接着。"""
    until = time.monotonic() + 45
    # 先给一份译文完整的时间，避免大文件每次都只分到几秒、永远补不完。
    backfill = doc_id is None and index_translation(until=until, first=True)
    while doc_id is not None or time.monotonic() < until:
        with _index_lock, SessionLocal() as db:
            query = select(EquipmentDoc).where(EquipmentDoc.is_active.is_(True), EquipmentDoc.text_status == "pending")
            if doc_id is not None:
                query = query.where(EquipmentDoc.id == doc_id)
            doc = db.scalar(query.order_by(EquipmentDoc.id.desc()).limit(1).with_for_update())  # 新上传的先做
            if doc is not None:
                _extract(db, doc)
                db.commit()
        if doc_id is not None or time.monotonic() >= until:
            return
        if doc is None:
            break
    while backfill and time.monotonic() < until:
        backfill = index_translation(until=until)


def save(db: Session, equipment: Equipment, *, title: str, kind: str, filename: str, stream: BinaryIO,
         user_id: int, ocr_pages: list[str] | None = None) -> tuple[EquipmentDoc, bool]:
    """返回资料和是否重复。调用者持有 upload_lock 到事务完成。"""
    ext = ext_of(filename)
    if ext not in EXTS:
        raise DocError("unsupported file type")
    if kind not in KINDS:
        kind = "other"
    rel = Path("docs") / str(equipment.id) / f"{uuid.uuid4().hex}{ext}"
    path = root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    hasher = hashlib.sha256()
    try:
        with open(path, "xb") as out:
            while block := stream.read(1024 * 1024):
                size += len(block)
                if size > MAX_BYTES:
                    raise DocError("file too large")
                hasher.update(block)
                out.write(block)
        if not size:
            raise DocError("empty file")
        digest = hasher.hexdigest()
        existing, shared = _existing(db, size, digest, equipment.id)
        if shared:
            path.unlink()
        if existing:
            return existing, True
        status = "unread" if EXTS[ext] in CAD_TYPES else "pending"
        doc = EquipmentDoc(equipment_id=equipment.id, title=(title or Path(filename).stem)[:200], kind=kind,
                           filename=Path(filename).name[:255], path=shared or rel.as_posix(), content_type=EXTS[ext],
                           size=size, sha256=digest, text_status=status, created_by=user_id)
        db.add(doc)
        db.flush()
        if status == "unread":
            return doc, False
        if ocr_pages:
            doc.pages = len(ocr_pages)
            _add_chunks(db, doc, chunks(list(enumerate(ocr_pages, 1))))
        elif size < 1024 * 1024 or ext not in {".pdf", ".docx", ".txt"}:
            _extract(db, doc)
        return doc, False
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def file_path(doc: EquipmentDoc) -> Path:
    return root() / doc.path


# ---------------- 资料抽屉：逐页按字面查，和 AI 问答的分词、打分分开 ----------------
_HAN_SPACE = re.compile(r"(?<=[㐀-鿿])\s+(?=[㐀-鿿])")
_ACCENTS = re.compile(r"[\u0300-\u036f]")


# PDF 里的连字符有好几种写法，看着都是「-」：KVV-1 要都能搜到（前端 docSearch.js 一样）
_DASHES = dict.fromkeys(map(ord, "\u00ad\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")


def _fold(text: str) -> str:
    return _ACCENTS.sub("", unicodedata.normalize("NFKD", text)).lower().replace("đ", "d").translate(_DASHES)


def _original_spans(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    # 连字可能展开，音标可能消失。只记录命中首尾的位置，不为整份 TXT 建下标表。
    wanted = {i for a, b in spans for i in (a, b - 1)}
    at, pos = {}, 0
    for n, ch in enumerate(text):
        for _ in _fold(ch):
            if pos in wanted:
                at[pos] = n
            pos += 1
        if len(at) == len(wanted):
            break
    return [(at[a], at[b - 1] + 1) for a, b in spans]


def _snippet(text: str, terms: list[str]) -> str | None:
    text = unicodedata.normalize("NFC", " ".join(text.split())).replace("\u00ad", "-")  # 软连字符网页上不显示
    if " " in text and not text.isascii():
        text = _HAN_SPACE.sub("", text)
    low = _fold(text)
    spans = []
    for term in terms:
        pos = low.find(term)
        if pos < 0:
            return None
        spans.append((pos, pos + len(term)))
    if len(text) <= 200:
        return text
    if not text.isascii() and low != text.lower():
        spans = _original_spans(text, spans)
    # 词相隔很远时也都留在片段里，剩下的长度平分给上下文，重叠的合并。
    space = 200 - sum(b - a for a, b in spans) - len(spans) + 1
    pad = max(0, space // (2 * len(spans)))
    parts = []
    for start, end in sorted(spans):
        start, end = max(0, start - pad), min(len(text), end + pad)
        if parts and start <= parts[-1][1]:
            parts[-1] = (parts[-1][0], max(parts[-1][1], end))
        else:
            parts.append((start, end))
    return "…".join(text[a:b] for a, b in parts)[:200]


def search_docs(db: Session, eid: int, query: str, doc_id: int | None = None,
                lang: str | None = None) -> dict:
    terms = list(dict.fromkeys(filter(None, map(_fold, query.split()))))
    if not terms:
        return {"items": [], "truncated": False}
    limit = 500 if doc_id is not None else 5
    d, c = EquipmentDoc, EquipmentDocChunk
    join = c.doc_id == d.id
    if lang is not None:
        join &= c.lang.is_(None) if lang == "original" else c.lang == lang
    stmt = (select(d.id, d.title, d.title_zh, d.title_en, d.title_sr, d.filename, c.lang, c.page, c.text)
            .outerjoin(c, join).where(d.equipment_id == eid, d.is_active.is_(True))
            .order_by(d.id, c.lang.nulls_first(), c.page, c.seq))
    if doc_id is not None:
        stmt = stmt.where(d.id == doc_id)
    items, truncated = [], False
    rows = db.execute(stmt.execution_options(yield_per=100))
    for did, chunks_for_doc in groupby(rows, key=lambda r: r.id):
        first = next(chunks_for_doc)
        titles = (first.title, first.title_zh, first.title_en, first.title_sr, first.filename)
        names = " ".join(_HAN_SPACE.sub("", t) for t in titles if t)
        names = _fold(unicodedata.normalize("NFC", names))
        name_match = all(t in names for t in terms)
        hits, count = [], 0
        # 原文先到，只记这一份资料命中的原文页码。超过展示上限的页也要参与去重。
        originals = set()
        for (code, page), pieces in groupby(chain([first], chunks_for_doc), key=lambda r: (r.lang, r.page)):
            if page in originals:
                continue
            snippet = _snippet("".join(p.text or "" for p in pieces), terms)
            if snippet is not None:
                if code is None:
                    originals.add(page)
                count += 1
                if len(hits) < limit:
                    hits.append({"lang": code, "page": page, "snippet": snippet})
                else:
                    truncated = True
        if name_match or count:
            if len(items) == 50:
                truncated = True
                break
            items.append({"doc_id": did, "name_match": name_match, "total_pages_matched": count, "hits": hits})
    rows.close()
    return {"items": items, "truncated": truncated}


# ---------------- 检索（AI 问答用） ----------------
def terms_of(query: str) -> list[str]:
    """把问题拆成关键词：按空格 / 标点切；中文长词再拆成两字词（「变频器过流」→ 变频、频器、器过、过流）。"""
    words = [w for w in re.split(r"[\s,，。；;:：、/()（）\"'“”?？!！]+", query or "") if w]
    out = []
    for w in words:
        out.append(w)
        if re.fullmatch(r"[一-鿿]{3,}", w):
            out += [w[i:i + 2] for i in range(len(w) - 1)]
    seen, res = set(), []
    for w in out:
        k = w.lower()
        if len(k) >= 2 and k not in seen:
            seen.add(k)
            res.append(w)
    return res[:12]


def search(db: Session, query: str, equipment_ids: list[int] | None, limit: int = 5, lang: str = "zh", *, mask=None) -> list[dict]:
    """按关键词找资料里的段落：命中的关键词越多越靠前。equipment_ids = None 不限设备（调用方已按车间限好）。"""
    terms = terms_of(query)
    if not terms:
        return []
    q = (select(EquipmentDocChunk, EquipmentDoc).join(EquipmentDoc, EquipmentDoc.id == EquipmentDocChunk.doc_id)
         .where(EquipmentDoc.is_active.is_(True), EquipmentDocChunk.lang.is_(None),
                or_(*(EquipmentDocChunk.text.icontains(t, autoescape=True) if mask
                      else EquipmentDocChunk.text.ilike(f"%{t}%") for t in terms))))
    if equipment_ids is not None:
        q = q.where(EquipmentDoc.equipment_id.in_(equipment_ids or [-1]))
    scored = []
    for chunk, doc in db.execute(q.limit(400)).all():
        low = chunk.text.lower()
        hits = [t for t in terms if t.lower() in low]
        if not hits:  # ILIKE 把 _、% 当通配符，选中的不一定真有
            continue
        scored.append((len(hits) + sum(low.count(t.lower()) for t in hits) * 0.1, chunk, doc, hits))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, chunk, doc, hits in scored[:limit]:  # 保留正文命中的页码
        low = chunk.text.lower()
        pos = min(low.find(h.lower()) for h in hits)
        start = max(0, pos - 300)
        out.append({"doc_id": doc.id, "doc": getattr(doc, f"title_{lang}", None) or doc.title,
                    "filename": doc.filename, "equipment_id": doc.equipment_id, "page": chunk.page,
                    "text": mask.excerpt(chunk.text, start, 900) if mask else chunk.text[start:start + 900]})
    # 图纸、扫描件可能没有正文。只补充未命中的文件，避免丢失已有的页码引用。
    meta = select(EquipmentDoc).where(EquipmentDoc.is_active.is_(True), or_(*[
        col.icontains(term, autoescape=True)
        for col in (EquipmentDoc.title, EquipmentDoc.title_zh, EquipmentDoc.title_en, EquipmentDoc.title_sr, EquipmentDoc.filename)
        for term in terms]))
    if equipment_ids is not None:
        meta = meta.where(EquipmentDoc.equipment_id.in_(equipment_ids))
    seen = {h["doc_id"] for h in out}
    matches = []
    for doc in db.scalars(meta.order_by(EquipmentDoc.id.desc()).limit(200)):
        if doc.id in seen:
            continue
        name = f"{doc.title} {doc.title_zh or ''} {doc.title_en or ''} {doc.title_sr or ''} {doc.filename}".lower()
        matches.append((sum(len(t) for t in terms if t.lower() in name), doc))
    matches.sort(key=lambda pair: -pair[0])
    return out + [_file_row(d, lang, "Filename/title match only. No matching passage.") for _, d in matches[:limit]]


def _file_row(d: EquipmentDoc, lang: str, text: str) -> dict:
    """没有正文段落的一条结果，字段和正文命中的一样。"""
    return {"doc_id": d.id, "doc": getattr(d, f"title_{lang}", None) or d.title,
            "filename": d.filename, "equipment_id": d.equipment_id, "page": None, "text": text}


def list_docs(db: Session, equipment_ids: list[int], limit: int = 20, lang: str = "zh") -> tuple[list[dict], int]:
    """这些设备的有效资料，新的在前，不看关键词。返回（最多 limit 条，总数）。"""
    where = (EquipmentDoc.is_active.is_(True), EquipmentDoc.equipment_id.in_(equipment_ids or [-1]))
    total = db.scalar(select(func.count()).select_from(EquipmentDoc).where(*where))
    docs = db.scalars(select(EquipmentDoc).where(*where).order_by(EquipmentDoc.id.desc()).limit(limit))
    return [_file_row(d, lang, "Listed only, not a keyword match.") for d in docs], total
