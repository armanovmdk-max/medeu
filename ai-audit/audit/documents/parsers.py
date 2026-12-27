"""Readers: every format becomes a list of sheets, text pages or page images."""

from __future__ import annotations

import csv
import io
import zipfile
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
                out.append(Sheet(ws.title, rows, i))
        return out
    finally:
        wb.close()


def read_xls(path: Path) -> list[Sheet]:
    import xlrd

    try:
        wb = xlrd.open_workbook(path)
    except Exception as e:  # noqa: BLE001
        head = path.read_bytes()[:400].lower()
        if b"<html" in head or b"<table" in head or b"<?xml" in head:
            raise UnreadableDocument("Это веб-страница с расширением .xls. Откройте её в Excel и сохраните как .xlsx") from e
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
            out.append(Sheet(ws.name, rows, i))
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
