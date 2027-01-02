"""在内网解析变量表。只返回字符串，不执行公式、不跟随外部链接。"""

from copy import copy
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from openpyxl import load_workbook
from openpyxl.cell.read_only import EMPTY_CELL
from openpyxl.xml.constants import XLSX

MAX_FILE = 10 * 1024 * 1024
MAX_UNPACKED = 50 * 1024 * 1024
MAX_SHEETS = 20
MAX_ROWS = 10_000
MAX_COLUMNS = 30
MAX_TEXT = 10 * 1024 * 1024


class TooLarge(ValueError):
    pass


class TooManyRows(ValueError):
    pass


def _check_archive(stream):
    with ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > 3000 or sum(e.file_size for e in entries) > MAX_UNPACKED:
            raise TooLarge
        if len({e.filename for e in entries}) != len(entries):
            raise ValueError
        workbook = None
        for entry in entries:
            if entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ValueError
            # ZipExtFile 默认按声明的大小截断。多读一个字节，核对实际长度和 CRC。
            probe = copy(entry)
            probe.file_size += 1
            with archive.open(probe) as part:
                data = part.read(probe.file_size)
            if len(data) != entry.file_size:
                raise ValueError
            if entry.filename.lower().endswith((".xml", ".rels")) and (b"<!DOCTYPE" in data or b"\x00" in data):
                raise ValueError
            if entry.filename == "[Content_Types].xml":
                types = ElementTree.fromstring(data)
                workbook = next((item.get("PartName") for item in types if item.get("ContentType") == XLSX), None)
        if not workbook:
            raise ValueError
        # openpyxl 遇到缺失的工作表文件会悄悄跳过。提前数清单，读完再核一次。
        with archive.open(workbook.lstrip("/")) as part:
            count = 0
            for _, element in ElementTree.iterparse(part):
                if element.tag.endswith("}sheet"):
                    count += 1
                    if count > MAX_SHEETS:
                        raise TooLarge
                element.clear()
        return count


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _sheets(book):
    sheets = []
    count = size = 0
    for ws in book.worksheets:
        # 不信工作表声明的范围。限定列数，另限行号，避免稀疏表补出无限空行。
        ws.reset_dimensions()
        rows = []
        width = 0
        for n, cells in enumerate(ws.iter_rows(max_col=MAX_COLUMNS), 1):
            if n > MAX_ROWS:
                raise TooManyRows
            # 空公式也是实际列，只有 openpyxl 补出的末尾空格子可去掉。
            end = len(cells)
            while end and cells[end - 1] is EMPTY_CELL:
                end -= 1
            row = [_cell(c.value) for c in cells[:end]]
            # 同一共享字符串可被引用多次，另限展开后的文本量。
            size += sum(map(len, row))
            if size > MAX_TEXT:
                raise TooLarge
            if not any(v.strip() for v in row):
                continue
            count += 1
            if count > MAX_ROWS:
                raise TooManyRows
            width = max(width, end)
            rows.append(row)
        # 保留中间和表尾的空格子，既不让列错位，也不一律补齐 30 列。
        for row in rows:
            row.extend([""] * (width - len(row)))
        sheets.append({"name": ws.title, "rows": rows})
    return sheets


def read(content):
    if len(content) > MAX_FILE:
        raise TooLarge
    try:
        with BytesIO(content) as stream:
            count = _check_archive(stream)
            book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
            try:
                if not book.worksheets or len(book.sheetnames) != count:
                    raise ValueError
                return _sheets(book)
            finally:
                book.close()
    except (TooLarge, TooManyRows):
        raise
    except Exception:  # noqa: BLE001
        # 解析器异常可能带有原始单元格内容。
        raise ValueError from None
