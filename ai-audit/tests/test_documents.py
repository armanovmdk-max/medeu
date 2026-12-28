"""Files of every format, photo recognition through the emulator, doubts, duplicates, repeated recognition."""

import asyncio
import io
from datetime import date

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import func, select

from audit.db.models import Document, Journal, Page, Record, RecordChange
from audit.db.session import session_scope
from audit.documents import storage
from audit.documents.service import Duplicate, register
from audit.engine import taxonomy as tx
from tests.claude_emulator import Emulator
from tests.conftest import settle, xlsx

T = (("Дата", "Номер накладной", "Поставщик", "Наименование", "Количество", "Цена", "Сумма"), ("03.10.2026", "11", "ТОО Мясо", "Говядина", 10, 3000, 30000), ("04.10.2026", "12", "ИП Овощи", "Лук", 20, 200, 4000))


def photo(seed=0, size=(900, 1200)):
    im = Image.new("RGB", size, "#f4efe2")
    d = ImageDraw.Draw(im)
    for i in range(12):
        d.line((40, 80 + i * 90, 860, 80 + i * 90 + (seed * i) % 40), fill="#335", width=3 + (seed + i) % 5)
        d.rectangle((60 + (seed * 37 + i * 53) % 600, 100 + i * 85, 160 + (seed * 37 + i * 53) % 600, 130 + i * 85), fill="#123")
    b = io.BytesIO()
    im.save(b, "JPEG")
    b.seek(0)
    return b


def docx_file():
    import docx
    d = docx.Document()
    t = d.add_table(rows=0, cols=len(T[0]))
    for r in T:
        for c, v in zip(t.add_row().cells, r, strict=True):
            c.text = str(v)
    b = io.BytesIO()
    d.save(b)
    b.seek(0)
    return b


def pdf_file():
    from pathlib import Path

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
    pdfmetrics.registerFont(TTFont("DV", str(Path(tx.__file__).parents[1] / "assets/fonts/DejaVuSans.ttf")))
    b = io.BytesIO()
    SimpleDocTemplate(b, pagesize=A4).build([Table([[str(c) for c in r] for r in T], style=TableStyle([("FONT", (0, 0), (-1, -1), "DV", 7), ("GRID", (0, 0), (-1, -1), 0.5, "black")]))])
    b.seek(0)
    return b


def xls_file():
    import xlwt
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Накладные")
    for i, r in enumerate(T):
        for j, v in enumerate(r):
            ws.write(i, j, v)
    b = io.BytesIO()
    wb.save(b)
    b.seek(0)
    return b


def recs(doc=None, **kw):
    with session_scope() as db:
        q = select(Record).order_by(Record.id)
        if doc:
            q = q.where(Record.document_id == doc)
        return [r for r in db.scalars(q) if all(getattr(r, k) == v for k, v in kw.items())]


def doc(i):
    with session_scope() as db:
        return db.get(Document, i)


@pytest.mark.parametrize("name,make", [("накладные.xlsx", lambda: xlsx(*T)), ("накладные.xls", xls_file), ("накладные.docx", docx_file), ("накладные.pdf", pdf_file),
                                       ("накладные.csv", lambda: io.BytesIO("\n".join(";".join(map(str, r)) for r in T).encode("cp1251")))])
async def test_every_table_format(system, biz, name, make):
    s = system()
    i = register(biz, make(), name)
    s.docs.submit(i)
    await settle(s)
    d, rs = doc(i), recs(i, kind="purchase")
    assert d.doc_type == "purchases", d.problems
    assert [(r.date, r.doc_number, r.counterparty, r.item, r.qty, r.price, r.amount) for r in rs] == [(date(2026, 10, 3), "11", "ТОО Мясо", "Говядина", 10, 3000, 30000), (date(2026, 10, 4), "12", "ИП Овощи", "Лук", 20, 200, 4000)]
    assert all(r.page_id and r.row for r in rs) and storage.verify(d.stored_as, d.sha256)
    # Excel and CSV cells are exact; text taken from a page layout has to be confirmed by a person
    assert {r.status for r in rs} == ({"confirmed"} if d.fmt in ("xlsx", "xls", "csv") else {"recognized"})


def row(n, day, amount, conf=0.97, kind="sale", **k):
    base = {f: None for f in ("category", "doc_number", "item", "counterparty", "employee", "qty", "unit", "price", "guests", "total_scope")}
    return {**base, "line": n, "date": day, "date_raw": day or "", "date_inferred": False, "text": f"{day} {amount}", "kind": kind, "amount": amount, "amount_raw": str(amount or ""), "legible": conf > 0.5, "uncertain": "",
            "confidence": conf, **k}


def page(rows):
    return {"json": {"page_number": "1", "page_date": None, "transcription": "текст страницы", "notes": "", "rows": rows}}


async def test_photo_becomes_a_table_with_doubts(system, biz):
    rows = [row(1, "2026-10-01", 1000), row(2, "2026-10-02", None, 0.3, uncertain="сумма смазана"), row(3, "2026-10-03", 3000, 0.6), row(4, None, 9000, kind="total", total_scope="sale")]
    e = Emulator(lambda b: page(rows))
    s = system(e)
    with session_scope() as db:
        j = Journal(business_id=biz, title="Касса", kind="sales", year_hint=2026)
        db.add(j)
        db.flush()
        jid = j.id
    i = register(biz, photo(), "стр1.jpg", journal_id=jid)
    s.docs.submit(i)
    await settle(s)
    d = doc(i)
    assert d.status == "review" and d.source == "paper"
    assert any(b["type"] == "image" for b in e.requests[0]["messages"][0]["content"])
    r = recs(i)
    assert r[0].status in ("recognized", "review") and r[1].amount is None and r[1].status == "review", "an illegible sum stays empty"
    assert r[2].status == "review" and not any(x.status == "confirmed" for x in r), "only a person confirms handwriting"
    assert any("не сходится" in p for p in d.problems)
    # a person corrects one row and the page is recognised again
    with session_scope() as db:
        x = db.get(Record, r[1].id)
        x.amount, x.status = 5000, "confirmed"
        db.add(RecordChange(record_id=x.id, field="amount", old=None, new="5000", user="me"))
        p = db.scalar(select(Page).where(Page.document_id == i))
        assert p.image and p.transcription
    s.docs.submit(i)
    await settle(s)
    assert [float(x.amount) for x in recs(i, kind="sale") if x.row == 2] == [5000]
    assert len(recs(i)) == 4


async def test_photo_without_claude_waits(system, biz):
    s = system()
    i = register(biz, photo(), "стр1.jpg")
    s.docs.submit(i)
    await settle(s)
    assert doc(i).status == "waiting_ai" and recs(i) == []


async def test_duplicates(system, biz):
    s = system()
    i = register(biz, photo(1), "а.jpg")
    with pytest.raises(Duplicate):
        register(biz, photo(1), "б.jpg")
    near = Image.open(photo(1)).resize((880, 1180))
    b = io.BytesIO()
    near.save(b, "JPEG", quality=70)
    b.seek(0)
    k = register(biz, b, "повтор.jpg")
    other = register(biz, photo(23), "другая.jpg")
    for x in (i, k, other):
        s.docs.submit(x)
        await settle(s)
    assert doc(k).meta["similar"] == [i] and any("похоже" in p for p in doc(k).problems) and doc(other).meta["similar"] == []


async def test_broken_files_explain_themselves(system, biz):
    s = system()
    for name, data in (("a.xlsx", b"PK\x03\x04broken"), ("b.pdf", b"%PDF-1.4 broken"), ("c.jpg", b"\xff\xd8\xff broken")):
        i = register(biz, io.BytesIO(data), name)
        s.docs.submit(i)
        await settle(s)
        assert doc(i).status == "error" and doc(i).error and "Traceback" not in doc(i).error, name
    with pytest.raises(storage.UploadRejected):
        register(biz, io.BytesIO(b"PK\x03\x04"), "x.jpg")
    with pytest.raises(storage.UploadRejected, match="пуст"):
        register(biz, io.BytesIO(b""), "x.csv")
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(Record)) == 0


async def test_temporary_error_is_retried(system, biz, monkeypatch):
    from audit.core import queue
    monkeypatch.setattr(queue, "backoff", lambda *a, **k: 0.01)
    e = Emulator(lambda b: {"status": 529, "type": "overloaded_error", "headers": {"retry-after": "0"}} if len(e.requests) < 8 else page([row(1, "2026-10-01", 1000)]))
    s = system(e)
    i = register(biz, photo(), "стр1.jpg")
    s.docs.submit(i)
    await settle(s)
    assert doc(i).status == "review" and len(recs(i)) == 1


async def test_large_table_is_fast(system, biz):
    rows = [("Дата", "Товар", "Количество", "Сумма")] + [(f"{1 + n % 28:02d}.10.2026", f"Товар {n % 90}", 1, 100 + n % 7) for n in range(30_000)]
    s = system()
    i = register(biz, io.BytesIO("\n".join(";".join(map(str, r)) for r in rows).encode()), "продажи.csv")
    s.docs.submit(i)
    t0 = asyncio.get_running_loop().time()
    await settle(s)
    assert doc(i).record_count == 30_000 and asyncio.get_running_loop().time() - t0 < 40


@pytest.mark.parametrize("text, kinds", [
    ("Дата;Выручка\n01.10.2026;1000\n02.10.2026;2000", {"sale": 3000}),
    ("Дата;Выручка;Расход\n01.10.2026;1000;400\n02.10.2026;2000;", {"sale": 3000, "expense": 400}),
    ("Дата;Сумма расхода;Комментарий\n01.10.2026;700;аренда", {"expense": 700}),
])
def test_smallest_tables_need_no_mapping(text, kinds):
    from audit.documents.tabular import Sheet, detect, import_sheet

    sheet = Sheet("CSV", [line.split(";") for line in text.split("\n")])
    got: dict[str, int] = {}
    for r in import_sheet(sheet, detect(sheet, "файл.csv")).records:
        got[r["kind"]] = got.get(r["kind"], 0) + int(r["amount"])
    assert got == kinds


def test_unnamed_sum_is_not_guessed():
    from audit.documents.tabular import Sheet, detect

    assert detect(Sheet("CSV", [["Дата", "Сумма"], ["01.10.2026", "1000"]]), "файл.csv").dataset == "unknown"
