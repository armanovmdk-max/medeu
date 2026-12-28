"""Readers: every format becomes a list of sheets, text pages or page images."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from audit.documents.tabular import MAX_ROWS, Sheet

MAX_UNPACKED = 800 * 1024 * 1024
MAX_PDF_PAGES = 300


class UnreadableDocument(ValueError):
    """The file is damaged, protected or not what its extension says."""


def _check_zip(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise UnreadableDocument("Файл распаковывается в слишком большой объём и не обрабатывается")
    except zipfile.BadZipFile as e:
        raise UnreadableDocument("Файл повреждён или защищён паролем") from e


def read_xlsx(path: Path) -> list[Sheet]:
    import openpyxl

    _check_zip(path)
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - openpyxl raises many types on broken files
        raise UnreadableDocument(f"Excel-файл не читается: {type(e).__name__}") from e
    try:
        out = []
        for i, ws in enumerate(wb.worksheets, 1):
            if ws.sheet_state != "visible":
                continue
            ws.reset_dimensions()
            rows = []
            for r in ws.iter_rows(values_only=True):
                rows.append(list(r))
                if len(rows) > MAX_ROWS + 50:
                    break
            if any(any(c is not None for c in r) for r in rows):
                out.append(Sheet(ws.title, rows, i, _outline(path, getattr(ws, "_worksheet_path", ""), len(rows))))
        return out
    finally:
        wb.close()


def _outline(path: Path, part: str, n: int) -> list[int] | None:
    """Outline levels of the rows. Reports of 1C are grouped this way: the sums of a group repeat its rows."""
    levels: dict[int, int] = {}
    try:
        with zipfile.ZipFile(path) as z, z.open(part.lstrip("/")) as f:
            tail, row = b"", 0
            while chunk := f.read(1 << 20):
                buf = tail + chunk
                cut = buf.rfind(b"<")
                buf, tail = (buf[:cut], buf[cut:]) if cut > 0 else (buf, b"")
                for m in re.finditer(rb"<(?:\w+:)?row\b([^>]*)>", buf):
                    no, lv = re.search(rb'\br="(\d+)"', m[1]), re.search(rb'outlineLevel="(\d+)"', m[1])
                    row = int(no[1]) if no else row + 1
                    if lv:
                        levels[row] = int(lv[1])
    except (KeyError, OSError, zipfile.BadZipFile):
        return None
    return [levels.get(i, 0) for i in range(1, n + 1)] if levels else None


class _TableReader(HTMLParser):
    """Tables of a web page and of the old "XML table" format: many programs save both with the .xls extension."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sheets: list[Sheet] = []
        self.names: list[str] = []
        self.stack: list[list[list]] = []
        self.cell: list[str] | None = None
        self.span = 1
        self.number = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.split(":")[-1]: v or "" for k, v in attrs}
        tag = tag.split(":")[-1]
        if tag == "worksheet":
            self.names.append(a.get("name", ""))
        elif tag == "table":
            self.stack.append([])
        elif tag in ("tr", "row") and self.stack:
            self._close_cell()
            while a.get("index", "").isdigit() and len(self.stack[-1]) < min(int(a["index"]) - 1, MAX_ROWS):
                self.stack[-1].append([])
            self.stack[-1].append([])
        elif tag in ("td", "th", "cell") and self.stack and self.stack[-1]:
            self._close_cell()
            while a.get("index", "").isdigit() and len(self.stack[-1][-1]) < min(int(a["index"]) - 1, 500):
                self.stack[-1][-1].append(None)
            span = a.get("colspan") or str(int(a["mergeacross"]) + 1 if a.get("mergeacross", "").isdigit() else 1)
            self.cell, self.span, self.number = [], min(int(span) if span.isdigit() else 1, 200), False
        elif tag == "data":
            self.number = a.get("type", "").lower() == "number"
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.split(":")[-1]
        if tag in ("td", "th", "cell", "tr", "row"):
            self._close_cell()
        elif tag == "table" and self.stack:
            self._close_cell()
            rows = self.stack.pop()
            if len(rows) > 1 and max(map(len, rows)) > 1:
                n = len(self.sheets) + 1
                self.sheets.append(Sheet(self.names[-1] if self.names else f"Таблица {n}", rows, n))

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def _close_cell(self) -> None:
        if self.cell is None or not self.stack or not self.stack[-1]:
            self.cell = None
            return
        text = re.sub(r"\s+", " ", "".join(self.cell)).strip()
        value = float(text) if self.number and re.fullmatch(r"-?\d+(\.\d+)?([eE][+-]?\d+)?", text) else text or None
        self.stack[-1][-1] += [value] + [None] * (self.span - 1)
        self.cell = None


def read_web_tables(raw: bytes) -> list[Sheet]:
    m = re.search(rb"(?:charset|encoding)\s*=\s*[\"']?([\w-]+)", raw[:2000], re.I)
    try:
        text = raw.decode(m[1].decode("ascii")) if m else decode(raw)
    except (LookupError, UnicodeDecodeError):
        text = decode(raw)
    r = _TableReader()
    r.feed(text)
    r.close()
    for s in r.sheets:
        del s.rows[MAX_ROWS + 50:]
    return r.sheets


def read_xls(path: Path) -> list[Sheet]:
    import xlrd

    with path.open("rb") as f:
        head = f.read(4096).lstrip(b"\xef\xbb\xbf\r\n\t ").lower()
    if head.startswith(b"<") or head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        if sheets := read_web_tables(path.read_bytes()):
            return sheets
        raise UnreadableDocument("Это веб-страница с расширением .xls, таблиц в ней не найдено")
    try:
        try:
            wb = xlrd.open_workbook(path, formatting_info=True)  # outline levels are stored with the formatting
        except (NotImplementedError, xlrd.XLRDError, AssertionError, IndexError, KeyError, ValueError):
            wb = xlrd.open_workbook(path)
    except Exception as e:  # noqa: BLE001
        raise UnreadableDocument(f"Файл XLS не читается: {type(e).__name__}") from e
    out = []
    for i, ws in enumerate(wb.sheets(), 1):
        rows = []
        for r in range(ws.nrows):
            row = []
            for c in ws.row(r):
                if c.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate_as_datetime(c.value, wb.datemode))
                elif c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    row.append(None)
                else:
                    row.append(c.value)
            rows.append(row)
        if rows:
            levels = [ws.rowinfo_map[r].outline_level if r in ws.rowinfo_map else 0 for r in range(ws.nrows)]
            out.append(Sheet(ws.name, rows, i, levels if any(levels) else None))
    return out


def decode(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def read_csv(path: Path) -> list[Sheet]:
    text = decode(path.read_bytes())
    sample = text[:20000].splitlines()[:30]
    delim = max(";\t,|", key=lambda d: sum(min(line.count(d), 30) for line in sample))
    rows: list[list] = []
    for r in csv.reader(io.StringIO(text), delimiter=delim):
        rows.append(list(r))
        if len(rows) > MAX_ROWS + 50:
            break
    return [Sheet("CSV", rows)] if rows else []


def read_docx(path: Path) -> tuple[list[Sheet], str]:
    import docx

    _check_zip(path)
    try:
        d = docx.Document(str(path))
    except Exception as e:  # noqa: BLE001
        raise UnreadableDocument(f"DOCX не читается: {type(e).__name__}") from e
    sheets = [Sheet(f"Таблица {i}", [[c.text for c in r.cells] for r in t.rows], i) for i, t in enumerate(d.tables, 1)]
    return sheets, "\n".join(p.text for p in d.paragraphs if p.text.strip())


def read_pdf(path: Path) -> list[dict]:
    """[{number, text, tables}]. A page without a text layer has text == ''."""
    import pdfplumber

    pages = []
    try:
        with pdfplumber.open(path) as pdf:
            if len(pdf.pages) > MAX_PDF_PAGES:
                raise UnreadableDocument(f"В PDF {len(pdf.pages)} страниц; предел {MAX_PDF_PAGES}. Разделите файл на части")
            for p in pdf.pages:
                text = p.extract_text() or ""
                tables = p.extract_tables() if len(text) > 20 else []
                pages.append({"number": p.page_number, "text": text if len(text.strip()) > 20 else "", "tables": tables})
                p.close()
    except UnreadableDocument:
        raise
    except Exception as e:  # noqa: BLE001
        raise UnreadableDocument(f"PDF не читается (повреждён или защищён паролем): {type(e).__name__}") from e
    return pages


def render_pdf_page(path: Path, number: int, out: Path) -> None:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        img = pdf[number - 1].render(scale=200 / 72).to_pil().convert("RGB")
        img.save(out, "JPEG", quality=90)
    finally:
        pdf.close()
