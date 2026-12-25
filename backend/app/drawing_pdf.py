"""图纸翻译里只和 PDF 打交道的部分：取文字和坐标、在原位置换成译文（用户 2026-12-24）。

不碰数据库、不联网。PyMuPDF 处理大图时会占住整个进程，所以由 drawing_translate.py 放到**单独的子进程**里跑：
    python -m app.drawing_pdf   （标准输入一段 JSON，标准输出一段 JSON）
线条、图片不动，只删掉要翻译的字再写上译文；原文件不改，另存一份。
"""

import json
import os
import re
import sys
from pathlib import Path

CJK = re.compile(r"[㐀-鿿]")
WORD = re.compile(r"[A-Za-zČĆĐŠŽčćđšž]{3,}")
FONT = Path(__file__).with_name("fonts") / "LiberationSans-Regular.ttf"
MAX_OBSTACLES = 20_000_000  # 一页的绘图指令超过这么多字节，就不再逐条看线条（太慢），只避开文字
NOTICE = {
    "en": "Machine translation - for reference only. The original drawing prevails.",
    "sr": "Mašinski prevod - samo za informaciju. Merodavan je originalni crtež.",
}


def has_words(text: str) -> bool:
    """有没有真正的外文单词。QF1、KVV-2、BM-201 这类编号不算；全大写三个字母以内的（ABB、PLC）也不算。"""
    plain = re.sub(r"\S*\d\S*", " ", text)
    return any(len(w) > 3 or not w.isupper() for w in WORD.findall(plain))


# ---------------- 取文字 ----------------
def page_items(page) -> list[dict]:
    """一页里的文字，同一行挨着的算一条：t 文字、r 外框、o 起点、s 字号、d 方向、end 结尾。调用前页面旋转要归零。"""
    import pymupdf as fitz

    items: list[dict] = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", ()):
            dx, dy = line["dir"]
            cur = None
            for span in line["spans"]:
                for ch in span["chars"]:
                    o, r = ch["origin"], fitz.Rect(ch["bbox"])
                    u = o[0] * dx + o[1] * dy
                    size = span["size"]
                    if cur and abs(u - cur["end"]) < size * 0.7:
                        cur["t"] += ch["c"]
                        cur["r"] |= r
                    else:
                        cur = {"t": ch["c"], "r": fitz.Rect(r), "o": o, "s": size, "d": (dx, dy)}
                        items.append(cur)
                    cur["end"] = u + (r.width * abs(dx) + r.height * abs(dy) if abs(dx) > 0.99 or abs(dy) > 0.99 else size)
    merged: list[dict] = []
    for it in items:
        it["t"] = it["t"].replace("\xa0", " ").replace("\xad", "-").strip()
        if not it["t"] or it["s"] < 0.5:
            continue
        last = merged[-1] if merged else None
        if last and last["d"] == it["d"] and abs(last["s"] - it["s"]) < 0.1:
            dx, dy = it["d"]
            u = it["o"][0] * dx + it["o"][1] * dy
            off = (-it["o"][0] * dy + it["o"][1] * dx) - (-last["o"][0] * dy + last["o"][1] * dx)
            if abs(off) < 0.5 and abs(u - last["end"]) < it["s"] * 0.7:
                last["t"] += (" " if u - last["end"] > it["s"] * 0.15 else "") + it["t"]
                last["r"] |= it["r"]
                last["end"] = it["end"]
                continue
        merged.append(it)
    # 同一处写了两遍的字（描粗）只留一遍参与排版
    for it in merged:
        it["near"] = ""
    foreign = [i for i in merged if not CJK.search(i["t"]) and has_words(i["t"])]
    for it in merged:
        if CJK.search(it["t"]):
            it["near"] = " | ".join(j["t"] for j in foreign if _beside(it, j))[:300]
    return merged


def _beside(a: dict, b: dict) -> bool:
    """b 是不是紧挨着 a（正上、正下或同一行旁边）：中英分两行、分两处写时，用来判断有没有现成的译文。"""
    if a["d"] != b["d"]:
        return False
    (au0, av0, au1, av1), (bu0, bv0, bu1, bv1) = local(a["r"], a["d"]), local(b["r"], b["d"])
    s = max(a["s"], b["s"])
    gap_u, gap_v = max(au0, bu0) - min(au1, bu1), max(av0, bv0) - min(av1, bv1)
    return (gap_u < 0 and gap_v < s * 1.2) or (gap_v < -s * 0.3 and gap_u < s * 3)


def local(r, d) -> tuple[float, float, float, float]:
    """外框换到「沿文字方向」的坐标里（u 沿文字、v 往下），横着、竖着的字用同一套排版。"""
    dx, dy = d
    pts = [(x * dx + y * dy, -x * dy + y * dx) for x in (r[0], r[2]) for y in (r[1], r[3])]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def extract(path: str, max_pages: int) -> dict:
    import pymupdf as fitz

    with fitz.open(path) as doc:
        if doc.needs_pass:
            return {"error": "locked"}
        if doc.page_count > max_pages:
            return {"error": "tooManyPages", "pages": doc.page_count}
        pages = []
        for page in doc:
            page.set_rotation(0)
            pages.append([[i["t"], i["near"]] for i in page_items(page)])
        return {"pages": pages}


def read_text(path: str, max_pages: int | None, max_chars: int) -> dict:
    """给资料搜索、AI 问答用的整页文字（knowledge.extract）。批注、表单里的字也要：CAD 导出的 PDF 常把 SHX 字放在批注里。"""
    import pymupdf as fitz

    with fitz.open(path) as doc:
        if doc.needs_pass:
            return {"error": "locked"}
        pages, total = [], 0
        for page in doc:
            if (max_pages and page.number >= max_pages) or total >= max_chars:  # 字够多了，后面的页不再读
                break
            parts = []
            try:
                parts.append(page.get_text(clip=fitz.INFINITE_RECT()))  # 伸出页面边界的字也要
                parts += [a.info.get("content") or "" for a in page.annots() or ()]
                parts += [str(w.field_value or "") for w in page.widgets() or ()]
            except Exception as e:  # noqa: BLE001  个别页坏了，能读多少算多少
                print(f"page {page.number + 1}: {e}", file=sys.stderr)
            text = "\n".join(p for p in parts if p.strip()).encode("utf-8", "ignore").decode()
            if text:
                pages.append([page.number + 1, text])
                total += len(text)
        return {"pages": pages, "count": doc.page_count}


# ---------------- 换字 ----------------
class Obstacles:
    """线条和文字的外框，按格子存，排版时只看附近的。"""

    CELL = 40

    def __init__(self):
        self.cells: dict[tuple[int, int], list[int]] = {}
        self.boxes: list[tuple[float, float, float, float]] = []

    def add(self, box) -> None:
        n = len(self.boxes)
        self.boxes.append(tuple(box))
        c = self.CELL
        for x in range(int(box[0] // c), int(box[2] // c) + 1):
            for y in range(int(box[1] // c), int(box[3] // c) + 1):
                self.cells.setdefault((x, y), []).append(n)

    def near(self, box) -> list[tuple[float, float, float, float]]:
        c, found = self.CELL, set()
        for x in range(int(box[0] // c), int(box[2] // c) + 1):
            for y in range(int(box[1] // c), int(box[3] // c) + 1):
                found.update(self.cells.get((x, y), ()))
        return [self.boxes[n] for n in found]


def _line_boxes(page, limit) -> Obstacles:
    out = Obstacles()
    if len(page.read_contents()) > MAX_OBSTACLES:
        return out

    def seg(a, b):
        box = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
        if box[2] >= 0 and box[3] >= 0 and box[0] <= limit[0] and box[1] <= limit[1]:
            out.add((max(box[0], 0), max(box[1], 0), min(box[2], limit[0]), min(box[3], limit[1])))

    for g in page.get_cdrawings():
        for it in g["items"]:
            if it[0] == "l":
                seg(it[1], it[2])
            elif it[0] == "c":
                seg(it[1], it[4])
            elif it[0] == "re":
                x0, y0, x1, y1 = it[1]
                if g.get("fill") and not g.get("color") and min(x1 - x0, y1 - y0) > 2:
                    continue  # 底色块不是障碍
                for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
                    seg(a, b)
            elif it[0] == "qu":
                q = it[1]
                for a, b in ((0, 1), (1, 3), (3, 2), (2, 0)):
                    seg(q[a], q[b])
    return out


def _wrap(font, text, width, size):
    out = [""]
    for word in text.split():
        trial = (out[-1] + " " + word).strip()
        if font.text_length(trial, size) <= width or not out[-1]:
            out[-1] = trial
        else:
            out.append(word)
    return out if max(font.text_length(x, size) for x in out) <= width else None


def _place(font, it, full, short, lines: Obstacles, others: Obstacles):
    """给一条译文找位置：能放原字号就放；不行换行、压窄、缩小。放不下返回 None。"""
    d, s = it["d"], it["s"]
    u0, v0, u1, v1 = local(it["r"], d)
    base = -it["o"][0] * d[1] + it["o"][1] * d[0]
    top, bot = base - s * 0.8, base + s * 0.2
    reach = max(450, (u1 - u0) * 2)
    corners = [(u * d[0] - v * d[1], u * d[1] + v * d[0]) for u in (u0 - reach, u1 + reach) for v in (top - 6 * s, bot + 6 * s)]
    area = (min(c[0] for c in corners), min(c[1] for c in corners), max(c[0] for c in corners), max(c[1] for c in corners))
    # 原来就压在这行字上的线、字不算障碍
    core = (u0 + s * 0.3, top + s * 0.25, u1 - s * 0.3, bot - s * 0.25)

    def clear(b):
        return b[2] <= core[0] or b[0] >= core[2] or b[3] <= core[1] or b[1] >= core[3]

    segs = [b for b in (local(b, d) for b in lines.near(area)) if clear(b)]
    texts = [b for b in (local(b, d) for b in others.near(area)) if clear(b)]
    obs = segs + texts
    pad = s * 0.25

    def room(t, b):
        lo, hi = u0 - reach, u1 + reach
        for a0, b0, a1, b1 in obs:
            if b1 <= t + 0.3 or b0 >= b - 0.3:
                continue
            if a0 >= u1 - s * 0.4:
                hi = min(hi, a0)
            elif a1 <= u0 + s * 0.4:
                lo = max(lo, a1)
            else:
                return None
        return lo + pad, hi - pad

    # 表格、标题栏的格子里原来居中的，译文也居中；单独的大标题按原来的中心放；其他的左对齐
    side = [a0 for a0, b0, a1, b1 in segs if a1 - a0 < 1 and b0 < top and b1 > bot]
    left = max((a for a in side if a <= u0 + s * 0.4), default=None)
    right = min((a for a in side if a >= u1 - s * 0.4), default=None)
    centered = False
    if left is not None and right is not None and abs((u0 - left) - (right - u1)) < s * 0.8:
        flat = [b0 for a0, b0, a1, b1 in segs if b1 - b0 < 1 and a0 <= left + 2 and a1 >= right - 2]
        centered = any(y <= top + s * 0.3 for y in flat) and any(y >= bot - s * 0.3 for y in flat)
    mid = None
    here = room(top, bot)
    if not centered and here and it["title"]:
        mid = (u0 + u1) / 2
        centered = min(mid - here[0], here[1] - mid) > (u1 - u0) / 2
        mid = mid if centered else None
    best = None
    for text, worth in ((full, 1.0), (short, 0.86)):
        for count in (1, 2, 3):
            for step in range(20, 9, -1):
                size = s * step / 20
                if best and size / s * worth <= best[0]:
                    break
                height = size * 1.12 * (count - 1)
                for shift in ((0,) if count == 1 else (-height / 2, 0, -height)):
                    space = room(top + shift + (s - size) * 0.4, base + shift + height + size * 0.2)
                    if not space:
                        continue
                    if mid is not None:
                        half = min(mid - space[0], space[1] - mid)
                        space = mid - half, mid + half
                    width = space[1] - space[0] if centered else space[1] - u0
                    for squeeze in (1, 0.9, 0.8, 0.7):
                        score = size / s * (0.6 + 0.4 * squeeze) * worth * (1, 0.9, 0.82)[count - 1]
                        if best and score <= best[0] + 1e-6:
                            continue
                        rows = _wrap(font, text, width / squeeze, size)
                        if rows and len(rows) == count:
                            best = score, rows, size, squeeze, shift, space
    if not best:
        return None
    _, rows, size, squeeze, shift, space = best
    out = []
    for k, row in enumerate(rows):
        w = font.text_length(row, size) * squeeze
        u = (space[0] + space[1] - w) / 2 if centered else u0
        out.append((row, u, base + shift + k * size * 1.12, w, size, squeeze))
    return out


def render(source: str, target: str, lang: str, texts: list, skip_pages: list[int]) -> dict:
    """texts：[[原文, 旁边的外文, 译文, 短译文]]，没列出来的保留原文。"""
    import pymupdf as fitz

    font = fitz.Font(fontfile=str(FONT))
    table = {(t, near): (full, short or full) for t, near, full, short in texts}
    done = listed = 0
    notes: list[str] = []
    with fitz.open(source) as doc:
        total = doc.page_count
        for page in doc:
            if page.number in skip_pages:
                continue
            turn = page.rotation
            page.set_rotation(0)
            if not page.is_wrapped:
                page.wrap_contents()
            items = page_items(page)
            work = [i for i in items if (i["t"], i["near"]) in table]
            if work:
                sizes = sorted(i["s"] for i in items)
                usual = sizes[len(sizes) // 2]
                size = page.cropbox.width, page.cropbox.height
                lines = _line_boxes(page, (page.rect.width, page.rect.height))
                for it in work:
                    r, s = it["r"], it["s"]
                    it["title"] = s > usual * 1.35
                    if max(abs(it["d"][0]), abs(it["d"][1])) > 0.999:
                        cut = s * 0.12
                        box = fitz.Rect(r.x0 + 0.3, r.y0 + 0.3, r.x1 - 0.3, r.y1 - 0.3)
                        box = box + ((0, cut, 0, -cut) if abs(it["d"][0]) > 0.5 else (cut, 0, -cut, 0))
                        page.add_redact_annot(box if not box.is_empty and box.is_valid else r, fill=False)
                    else:  # 斜着的字外框很大，会误删旁边的字：沿着字一小块一小块地删
                        u, n = it["o"][0] * it["d"][0] + it["o"][1] * it["d"][1], max(2, len(it["t"]) * 2)
                        for k in range(n + 1):
                            along = (it["end"] - u) * k / n
                            x = it["o"][0] + it["d"][0] * along + it["d"][1] * s * 0.3
                            y = it["o"][1] + it["d"][1] * along - it["d"][0] * s * 0.3
                            page.add_redact_annot(fitz.Rect(x - s * 0.1, y - s * 0.1, x + s * 0.1, y + s * 0.1), fill=False)
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                      text=fitz.PDF_REDACT_TEXT_REMOVE)
                waiting = {id(i) for i in work}
                kept = Obstacles()
                for i in items:
                    if id(i) not in waiting:
                        kept.add(i["r"])
                # 译文比原文长得最多的后放：先放的占地方少
                work.sort(key=lambda i: len(table[i["t"], i["near"]][1]) / len(i["t"]))
                for n, it in enumerate(work):
                    full, short = table[it["t"], it["near"]]
                    others = Obstacles()
                    others.cells, others.boxes = kept.cells, kept.boxes
                    later = Obstacles()
                    reach = fitz.Rect(it["r"]) + (-600, -600, 600, 600)
                    for j in work[n + 1:]:
                        if reach.intersects(j["r"]):
                            later.add(j["r"])
                    rows = _place(font, it, full, short, lines, _Both(others, later))
                    if rows is None:
                        notes.append(f"[{len(notes) + 1}] {full}" + (f"  (p. {page.number + 1})" if total > 1 else ""))
                        u = it["o"][0] * it["d"][0] + it["o"][1] * it["d"][1]
                        v = -it["o"][0] * it["d"][1] + it["o"][1] * it["d"][0]
                        mark = f"[{len(notes)}]"
                        rows = [(mark, u, v, font.text_length(mark, it["s"] * 0.8), it["s"] * 0.8, 1)]
                        listed += 1
                    dx, dy = it["d"]
                    pts = []
                    for text, u, v, w, fs, squeeze in rows:
                        p = fitz.Point(u * dx - v * dy, u * dy + v * dx)
                        page.insert_text(p, text, fontname="drtr", fontfile=str(FONT), fontsize=fs, color=(0, 0.2, 0.75),
                                         morph=(p, fitz.Matrix(squeeze, 0, 0, 1, 0, 0) * fitz.Matrix(dx, -dy, dy, dx, 0, 0)))
                        pts += [(a * dx - b * dy, a * dy + b * dx) for a, b in ((u, v - fs * 0.9), (u + w, v + fs * 0.25))]
                    kept.add((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
                    done += 1
            page.set_rotation(turn)
            if work:
                _notice(page, fitz, NOTICE[lang], size)
        if notes:
            _notes_page(doc, fitz, font, notes)
        doc.subset_fonts()
        doc.save(target, garbage=3, deflate=True)
    return {"replaced": done, "listed": listed}


class _Both:
    def __init__(self, *parts):
        self.parts = parts

    def near(self, box):
        return [b for p in self.parts for b in p.near(box)]


def _notice(page, fitz, text, size) -> None:
    """页面最下边一行小红字：机器翻译，以原图为准。按看到的方向写（页面可能是转过的）。"""
    fs = max(6, min(page.rect.width, page.rect.height) / 110)
    p = fitz.Point(fs * 1.5, page.rect.height - fs * 0.5) * page.derotation_matrix
    page.insert_text(p, text, fontname="drtr", fontfile=str(FONT), fontsize=fs, color=(0.8, 0, 0), rotate=page.rotation)


def _notes_page(doc, fitz, font, notes) -> None:
    """图上实在放不下的，原处写编号，译文列在最后加的一页。"""
    w, h, fs, margin = 595, 842, 10, 40
    page, y = None, h
    for note in notes:
        for row in _wrap(font, note, w - 2 * margin, fs) or [note]:
            if y > h - margin:
                page, y = doc.new_page(width=w, height=h), margin + fs
            page.insert_text((margin, y), row, fontname="drtr", fontfile=str(FONT), fontsize=fs)
            y += fs * 1.5


def main() -> None:
    # PDF 稍有损坏时 MuPDF 会往标准输出写提示，混进结果里就读不出来了：那些都改走标准错误
    result = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    job = json.load(sys.stdin)
    if job["do"] == "extract":
        out = extract(job["path"], job["max_pages"])
    elif job["do"] == "text":
        out = read_text(job["path"], job["first"], job["max_chars"])
    else:
        out = render(job["path"], job["target"], job["lang"], job["texts"], job["skip_pages"])
    result.write(json.dumps(out))
    result.close()


if __name__ == "__main__":
    main()
