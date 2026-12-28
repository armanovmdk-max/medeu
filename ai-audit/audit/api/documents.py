"""Upload, recognition results next to the original, edits with history."""

from __future__ import annotations

import asyncio
import datetime as dt
import re
from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from audit.api.deps import Auditor, Route, Svc, Viewer, act, business, owned
from audit.core.events import as_dict as event_dict
from audit.core.events import emit
from audit.db.models import Connection, Document, Event, Journal, Page, Record, RecordChange
from audit.db.session import session_scope
from audit.documents import banya, paper, storage
from audit.documents.service import Duplicate, journal_period, refresh_document, register
from audit.documents.tabular import FIELD_LABELS
from audit.engine import taxonomy as tx

router = APIRouter(prefix="/api", route_class=Route)


class JournalIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: str = "mixed"
    period_from: dt.date | None = None
    period_to: dt.date | None = None
    year_hint: int | None = Field(None, ge=1990, le=2100)
    hint: str = Field("", max_length=2000)


class DocPatch(BaseModel):
    doc_type: str | None = None
    source: str | None = None
    branch: str | None = Field(None, max_length=120)
    year_hint: int | None = Field(None, ge=1990, le=2100)
    doc_date: dt.date | None = None  # for tables without dates
    rotation: int | None = None


class SheetMapping(BaseModel):
    name: str
    header_row: int = Field(ge=-1, le=10000)
    dataset: str
    columns: dict[int, str]


class RecordIn(BaseModel):
    """Editable fields. Only those present in the request are changed."""
    kind: str | None = None
    date: dt.date | None = None
    time: str | None = Field(None, max_length=8)
    amount: Decimal | None = Field(None, ge=-10**13, le=10**13)
    qty: Decimal | None = Field(None, ge=-10**12, le=10**12)
    unit: str | None = Field(None, max_length=20)
    price: Decimal | None = Field(None, ge=-10**12, le=10**12)
    cost: Decimal | None = Field(None, ge=-10**13, le=10**13)
    item: str | None = Field(None, max_length=300)
    category: str | None = Field(None, max_length=60)
    counterparty: str | None = Field(None, max_length=300)
    employee: str | None = Field(None, max_length=200)
    branch: str | None = Field(None, max_length=120)
    doc_number: str | None = Field(None, max_length=80)
    payment: str | None = Field(None, max_length=20)
    guests: int | None = Field(None, ge=0, le=10**7)
    total_scope: str | None = Field(None, max_length=20)
    text: str | None = Field(None, max_length=2000)
    status: str | None = None


class NewRecord(RecordIn):
    page_id: int | None = None


def _check(r: Record) -> None:
    if r.kind not in tx.KINDS:
        raise HTTPException(422, "Неизвестный тип записи")
    if r.status not in tx.RECORD_STATUSES:
        raise HTTPException(422, "Неизвестный статус")
    if r.status == "confirmed":
        if r.kind in tx.MONEY_KINDS and r.amount is None:
            raise HTTPException(422, "Без суммы подтвердить нельзя: введите сумму по оригиналу или отклоните запись")
        if r.date is None and r.kind not in tx.UNDATED_KINDS and r.kind != "total":
            raise HTTPException(422, "Без даты подтвердить нельзя: введите дату по оригиналу или отклоните запись")


# ---------- journals ----------
def _journal(j: Journal) -> dict[str, Any]:
    return {"id": j.id, "business_id": j.business_id, "title": j.title, "kind": j.kind, "period_from": j.period_from, "period_to": j.period_to, "year_hint": j.year_hint, "hint": j.hint}


@router.get("/businesses/{business_id}/journals")
def journals(business_id: int, u: Viewer) -> list[dict]:
    business(u, business_id)
    with session_scope() as db:
        n: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for jid, st, c in db.execute(select(Document.journal_id, Document.status, func.count()).where(Document.business_id == business_id, Document.journal_id.is_not(None)).group_by(Document.journal_id, Document.status)):
            n[jid][st] = c
        return [{**_journal(j), "pages": sum(v for k, v in n[j.id].items() if k != "rejected"), "statuses": dict(n[j.id])} for j in db.scalars(select(Journal).where(Journal.business_id == business_id).order_by(Journal.id.desc()))]


@router.post("/businesses/{business_id}/journals")
def add_journal(business_id: int, body: JournalIn, u: Auditor) -> dict:
    business(u, business_id)
    if body.kind not in tx.JOURNAL_KINDS:
        raise HTTPException(422, "Неизвестный вид журнала")
    with session_scope() as db:
        j = Journal(business_id=business_id, **body.model_dump())
        db.add(j)
        db.flush()
        out = _journal(j)
    act(u, "journal.add", business_id, title=body.title)
    return out


@router.patch("/journals/{journal_id}")
def edit_journal(journal_id: int, body: JournalIn, u: Auditor) -> dict:
    j = owned(u, Journal, journal_id)
    if body.kind not in tx.JOURNAL_KINDS:
        raise HTTPException(422, "Неизвестный вид журнала")
    with session_scope() as db:
        x = db.get(Journal, journal_id)
        for k, v in body.model_dump().items():
            setattr(x, k, v)
        out = _journal(x)
    act(u, "journal.edit", j.business_id, id=journal_id)
    return out


@router.get("/journals/{journal_id}")
def journal(journal_id: int, u: Viewer) -> dict:
    """All pages of a paper journal together: gaps, order, numbering, repeated pages."""
    j = owned(u, Journal, journal_id)
    with session_scope() as db:
        docs = list(db.scalars(select(Document).where(Document.journal_id == journal_id, Document.status != "rejected").order_by(Document.id)))
        recs = list(db.scalars(select(Record).where(Record.document_id.in_([d.id for d in docs]), Record.status != "rejected")))
    c = paper.journal_checks(recs) if recs else None
    names = {d.id: d.name for d in docs}
    if c:
        for a in c["arithmetic"]:
            a["document"] = names.get(a.get("document_id"))
    by: dict[str, int] = defaultdict(int)
    for r in recs:
        by[r.status] += 1
    p = journal_period(journal_id)
    return {**_journal(j), "documents": [_doc(d) for d in docs], "checks": c, "records": dict(by), "found_from": p[0], "found_to": p[1]}


# ---------- documents ----------
def _doc(d: Document) -> dict[str, Any]:
    return {"id": d.id, "business_id": d.business_id, "name": d.name, "fmt": d.fmt, "doc_type": d.doc_type, "source": d.source, "branch": d.branch, "status": d.status, "stage": d.stage, "error": d.error, "problems": d.problems,
            "record_count": d.record_count, "period_from": d.period_from, "period_to": d.period_to, "size": d.size, "journal_id": d.journal_id, "connection_id": d.connection_id, "uploaded_at": d.uploaded_at,
            "uploaded_by": d.uploaded_by, "processed_at": d.processed_at, "demo": d.demo, "rotation": d.rotation, "conclusion": (d.meta or {}).get("conclusion", ""), "manual_note": (d.meta or {}).get("demo_note", "")}


@router.get("/businesses/{business_id}/documents")
def documents(business_id: int, u: Viewer, rejected: bool = False) -> list[dict]:
    business(u, business_id)
    with session_scope() as db:
        q = select(Document).where(Document.business_id == business_id).order_by(Document.id.desc())
        if not rejected:
            q = q.where(Document.status != "rejected")
        docs = list(db.scalars(q.limit(5000)))
        review = dict(db.execute(select(Record.document_id, func.count()).where(Record.business_id == business_id, Record.status.in_(("review", "recognized"))).group_by(Record.document_id)).all())
        first = dict(db.execute(select(Page.document_id, func.min(Page.id)).join(Document, Document.id == Page.document_id).where(Document.business_id == business_id, Page.image.is_not(None)).group_by(Page.document_id)).all())
        return [{**_doc(d), "to_review": review.get(d.id, 0), "preview": first.get(d.id)} for d in docs]


@router.post("/businesses/{business_id}/documents")
async def upload(business_id: int, u: Auditor, svc: Svc, files: Annotated[list[UploadFile], File()], journal_id: Annotated[int | None, Form()] = None, source: Annotated[str, Form()] = "",
                 doc_type: Annotated[str, Form()] = "", branch: Annotated[str, Form()] = "", year_hint: Annotated[int | None, Form()] = None, doc_date: Annotated[dt.date | None, Form()] = None) -> dict:
    b = business(u, business_id)
    if source and source not in tx.SOURCES or doc_type and doc_type not in tx.DOC_TYPES:
        raise HTTPException(422, "Неизвестный источник или тип документа")
    done, failed = [], []
    for f in files:
        name = (f.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip() or "document"
        try:
            if name.lower().endswith(".json"):
                data = await f.read(300 * 1024 * 1024)
                doc = await asyncio.to_thread(banya.load, business_id, data, name, u.login)
            else:
                doc = await asyncio.to_thread(register, business_id, f.file, name, user=u.login, journal_id=journal_id, source=source or None, doc_type=doc_type or None, branch=branch or None, demo=b.demo,
                                              meta={k: v for k, v in (("year_hint", year_hint), ("doc_date", doc_date.isoformat() if doc_date else None)) if v} or None)
            svc.docs.submit(doc)
            done.append({"id": doc, "name": name})
        except Duplicate as e:
            failed.append({"name": name, "error": str(e), "document_id": e.document_id})
        except storage.UploadRejected as e:
            failed.append({"name": name, "error": str(e)})
    if done:
        act(u, "document.upload", business_id, files=[x["name"] for x in done])
    return {"accepted": done, "rejected": failed}


def _related(db: Any, d: Document) -> list[dict[str, Any]]:
    """Other documents of the same journal, with the same document numbers or the same days."""
    out: dict[int, set[str]] = defaultdict(set)
    if d.journal_id:
        for i in db.scalars(select(Document.id).where(Document.journal_id == d.journal_id, Document.id != d.id)):
            out[i].add("тот же журнал")
    nums = set(db.scalars(select(Record.doc_number).where(Record.document_id == d.id, Record.doc_number.is_not(None), Record.kind.in_(("purchase", "receipt", "expense", "payable", "bank_out"))).distinct().limit(300)))
    if nums:
        for i, c in db.execute(select(Record.document_id, func.count(func.distinct(Record.doc_number))).where(Record.business_id == d.business_id, Record.document_id != d.id, Record.doc_number.in_(nums)).group_by(Record.document_id)):
            out[i].add(f"общие номера документов: {c}")
    for x in (d.meta or {}).get("similar", []):
        out[x].add("похожая страница")
    if d.period_from and (d.meta or {}).get("checks", {}).get("cross_days"):
        kinds = set(db.scalars(select(Record.kind).where(Record.document_id == d.id).distinct())) & {"sale", "purchase", "expense", "payroll"}
        q = select(Record.document_id).where(Record.business_id == d.business_id, Record.source != d.source, Record.kind.in_(kinds), Record.date >= d.period_from, Record.date <= d.period_to).distinct()
        for i in db.scalars(q):
            out[i].add("те же даты в другом источнике")
    names = {x.id: x for x in db.scalars(select(Document).where(Document.id.in_(list(out)), Document.status != "rejected"))}
    return [{"id": i, "name": names[i].name, "source": names[i].source, "why": sorted(w)} for i, w in out.items() if i in names]


@router.get("/documents/{document_id}")
def document(document_id: int, u: Viewer) -> dict:
    owned(u, Document, document_id)
    with session_scope() as db:
        d = db.get(Document, document_id)
        st: dict[int | None, dict[str, int]] = defaultdict(dict)
        for p, s, n in db.execute(select(Record.page_id, Record.status, func.count()).where(Record.document_id == d.id).group_by(Record.page_id, Record.status)):
            st[p][s] = n
        meta = d.meta or {}
        return {**_doc(d), "sha256": d.sha256, "checks": meta.get("checks"), "sheets": meta.get("sheets", []), "year_hint": meta.get("year_hint"), "doc_date": meta.get("doc_date"), "journal": _journal(db.get(Journal, d.journal_id)) if d.journal_id else None,
                "connection": db.get(Connection, d.connection_id).name if d.connection_id else None,
                "pages": [{"id": p.id, "number": p.number, "label": p.label, "image": bool(p.image), "transcription": p.transcription, "notes": p.notes, "confidence": p.confidence, "status": p.status, "records": st[p.id]} for p in d.pages],
                "records": {k: sum(x.get(k, 0) for x in st.values()) for k in tx.RECORD_STATUSES}, "related": _related(db, d),
                "events": [event_dict(e) for e in db.scalars(select(Event).where(Event.document_id == d.id).order_by(Event.id.desc()).limit(40))][::-1]}


@router.get("/documents/{document_id}/file")
def original(document_id: int, u: Viewer) -> FileResponse:
    d = owned(u, Document, document_id)
    path = storage.original_path(d.stored_as)
    if not path.exists():
        raise HTTPException(410, "Оригинал не найден на диске. Восстановите его из резервной копии")
    name = d.name if d.name.lower().endswith(f".{d.fmt}") else f"{d.name}.{d.fmt}" if d.connection_id else d.name
    return FileResponse(path, media_type=storage.MEDIA.get(d.fmt, "application/octet-stream"), headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Content-Security-Policy": "sandbox"})


@router.get("/documents/{document_id}/verify")
def verify(document_id: int, u: Viewer) -> dict:
    """The stored original still has the checksum of the uploaded file."""
    d = owned(u, Document, document_id)
    ok = storage.verify(d.stored_as, d.sha256)
    return {"ok": ok, "sha256": d.sha256, "text": "Оригинал не изменён с момента загрузки" if ok else "Файл отсутствует или повреждён. Восстановите его из резервной копии"}


@router.get("/pages/{page_id}/image")
def page_image(page_id: int, u: Viewer) -> FileResponse:
    p = owned(u, Page, page_id)
    path = storage.derived_path(p.image) if p.image else None
    if not path or not path.exists():
        raise HTTPException(404, "У страницы нет изображения")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.patch("/documents/{document_id}")
def edit_document(document_id: int, body: DocPatch, u: Auditor, svc: Svc) -> dict:
    """Changes the description of the document in this system. The original file stays as it is."""
    d0 = owned(u, Document, document_id)
    if d0.status in ("queued", "processing"):
        raise HTTPException(409, "Документ обрабатывается. Подождите")
    ch = body.model_dump(exclude_unset=True)
    if ch.get("doc_type") and ch["doc_type"] not in tx.DOC_TYPES or ch.get("source") and ch["source"] not in tx.SOURCES or ch.get("rotation") not in (None, 0, 90, 180, 270):
        raise HTTPException(422, "Неизвестное значение")
    again = False
    with session_scope() as db:
        d = db.get(Document, document_id)
        for k, v in ch.items():
            if k == "year_hint":
                d.meta = {**(d.meta or {}), "year_hint": v}
                again = True
            elif k == "doc_date":
                d.meta = {**(d.meta or {}), "doc_date": v.isoformat() if v else None}
                again = True
            elif v is not None or k == "branch":
                again |= k in ("rotation", "doc_type") and getattr(d, k) != v
                setattr(d, k, v or None if k == "branch" else v)
                if k in ("source", "branch"):
                    for r in db.scalars(select(Record).where(Record.document_id == d.id)):
                        setattr(r, k, v or None if k == "branch" else v)
        if ch.get("doc_type"):  # the type chosen by a person replaces the detected one
            d.meta = {**(d.meta or {}), "sheets": [s for s in (d.meta or {}).get("sheets", []) if s.get("manual")]}
        biz, imported = d.business_id, d.fmt in ("json", "xml")
    act(u, "document.edit", biz, id=document_id, **ch)
    if again and not imported:
        svc.docs.submit(document_id)
    return document(document_id, u)


@router.put("/documents/{document_id}/mapping")
def mapping(document_id: int, body: SheetMapping, u: Auditor, svc: Svc) -> dict:
    d0 = owned(u, Document, document_id)
    if d0.status in ("queued", "processing"):
        raise HTTPException(409, "Документ обрабатывается. Подождите")
    if body.dataset not in tx.DOC_TYPES or set(body.columns.values()) - set(FIELD_LABELS):
        raise HTTPException(422, "Неизвестный тип данных или столбец")
    with session_scope() as db:
        d = db.get(Document, document_id)
        sheets = [dict(s) for s in (d.meta or {}).get("sheets", [])]
        s = next((x for x in sheets if x["name"] == body.name), None)
        if not s:
            raise HTTPException(404, "Лист не найден")
        s.update(header_row=body.header_row, dataset=body.dataset, columns={str(k): v for k, v in body.columns.items() if v != "skip"}, manual=True)
        d.meta = {**d.meta, "sheets": sheets}
        if len(sheets) == 1:
            d.doc_type = body.dataset
        biz = d.business_id
    act(u, "document.mapping", biz, id=document_id, sheet=body.name, dataset=body.dataset)
    svc.docs.submit(document_id)
    return {"ok": True}


# ---------- records ----------
def _record(r: Record, changes: int = 0) -> dict[str, Any]:
    return {**{k: getattr(r, k) for k in ("id", "document_id", "page_id", "row", "source", "kind", "date", "date_raw", "time", "amount", "amount_raw", "qty", "unit", "price", "cost", "item", "parent_item", "category", "counterparty",
                                          "employee", "branch", "doc_number", "payment", "guests", "due_date", "total_scope", "text", "uncertain", "confidence", "flags", "status", "manual")}, "changes": changes}


@router.get("/documents/{document_id}/records")
def records(document_id: int, u: Viewer, page_id: int | None = None, status: str = "", q: str = "", offset: int = 0, limit: int = 200) -> dict:
    owned(u, Document, document_id)
    with session_scope() as db:
        s = select(Record).where(Record.document_id == document_id)
        if page_id is not None:
            s = s.where(Record.page_id == page_id)
        if status:
            s = s.where(Record.status.in_(status.split(",")))
        if q.strip():
            like = "%" + re.sub(r"([%_\\])", r"\\\1", q.strip()) + "%"
            s = s.where(or_(*(c.ilike(like, escape="\\") for c in (Record.item, Record.counterparty, Record.employee, Record.text, Record.doc_number))))
        total = db.scalar(select(func.count()).select_from(s.subquery()))
        rows = list(db.scalars(s.order_by(Record.page_id, Record.row, Record.id).offset(offset).limit(min(limit, 1000))))
        n = dict(db.execute(select(RecordChange.record_id, func.count()).where(RecordChange.record_id.in_([r.id for r in rows])).group_by(RecordChange.record_id)).all())
        return {"total": total, "rows": [_record(r, n.get(r.id, 0)) for r in rows]}


@router.get("/records/{record_id}")
def record(record_id: int, u: Viewer) -> dict:
    r = owned(u, Record, record_id)
    with session_scope() as db:
        h = [{"field": c.field, "old": c.old, "new": c.new, "user": c.user, "at": c.at} for c in db.scalars(select(RecordChange).where(RecordChange.record_id == record_id).order_by(RecordChange.id))]
        d, p = db.get(Document, r.document_id), db.get(Page, r.page_id) if r.page_id else None
        return {**_record(r, len(h)), "history": h, "document": d.name, "page": (p.label or f"стр. {p.number}") if p else "", "has_image": bool(p and p.image)}


@router.post("/documents/{document_id}/records")
def add_record(document_id: int, body: NewRecord, u: Auditor) -> dict:
    d = owned(u, Document, document_id)
    v = body.model_dump(exclude_unset=True, exclude={"page_id"})
    with session_scope() as db:
        if body.page_id is not None and ((p := db.get(Page, body.page_id)) is None or p.document_id != document_id):
            raise HTTPException(422, "Страница другого документа")
        last = db.scalar(select(func.max(Record.row)).where(Record.document_id == document_id, Record.page_id == body.page_id)) or 0
        r = Record(**{"kind": "note", "status": "review", "text": "", "branch": d.branch, **{k: x for k, x in v.items() if x is not None}}, business_id=d.business_id, document_id=document_id, page_id=body.page_id, row=last + 1, source=d.source,
                   manual=True, flags=[])
        _check(r)
        db.add(r)
        db.flush()
        db.add(RecordChange(record_id=r.id, field="создано", old=None, new="вручную", user=u.login))
        out = _record(r, 1)
    refresh_document(document_id)
    act(u, "record.add", d.business_id, id=out["id"], document=document_id)
    return out


@router.patch("/records/{record_id}")
def edit_record(record_id: int, body: RecordIn, u: Auditor) -> dict:
    """A correction is written next to the old value; the photo or file is not touched."""
    r0 = owned(u, Record, record_id)
    ch = body.model_dump(exclude_unset=True)
    with session_scope() as db:
        r = db.get(Record, record_id)
        changed = []
        for k, v in ch.items():
            if k in ("kind", "status") and v is None:
                continue
            v = v if k != "text" else v or ""
            old = getattr(r, k)
            if old == v:
                continue
            db.add(RecordChange(record_id=r.id, field=k, old=None if old is None else str(old), new=None if v is None else str(v), user=u.login))
            setattr(r, k, v)
            changed.append(k)
        if set(changed) - {"status"}:
            drop = {"no_amount", "illegible", "amount_mismatch", "bad_number"} if "amount" in changed and r.amount is not None else set()
            drop |= {"no_date", "bad_date", "date_inferred", "future_date"} if "date" in changed and r.date else set()
            r.flags = [f for f in r.flags or [] if f not in drop and f != "edited"] + ["edited"]
        _check(r)
        db.flush()
        out = _record(r)
    if changed:
        refresh_document(r0.document_id)
        act(u, "record.edit", r0.business_id, id=record_id, fields=changed)
    return out


# last: the pattern would also match the more specific paths above
@router.post("/documents/{document_id}/{action}")
def document_action(document_id: int, action: str, u: Auditor, svc: Svc) -> dict:
    d0 = owned(u, Document, document_id)
    n = 0
    if action == "process":
        if d0.fmt in ("json", "xml"):
            raise HTTPException(409, "Ответ внешней системы обновляется повторной загрузкой в разделе «Источники»")
        if d0.status in ("queued", "processing"):
            raise HTTPException(409, "Документ уже обрабатывается")
        svc.docs.submit(document_id)
    elif action == "reject":  # hidden from calculations, the original stays
        with session_scope() as db:
            db.get(Document, document_id).status = "rejected"
        emit("document.rejected", f"Документ «{d0.name}» исключён из расчётов. Оригинал сохранён", business_id=d0.business_id, document_id=document_id, level="warning")
    elif action == "restore":
        with session_scope() as db:
            db.get(Document, document_id).status = "review"
        refresh_document(document_id)
    elif action == "confirm":
        with session_scope() as db:
            for r in db.scalars(select(Record).where(Record.document_id == document_id, Record.status == "recognized")):
                if (r.kind in tx.MONEY_KINDS and r.amount is None) or (r.date is None and r.kind not in tx.UNDATED_KINDS and r.kind != "total"):
                    continue
                db.add(RecordChange(record_id=r.id, field="status", old=r.status, new="confirmed", user=u.login))
                r.status = "confirmed"
                n += 1
        refresh_document(document_id)
        emit("record.confirmed", f"Подтверждено записей: {n} — «{d0.name}»", business_id=d0.business_id, document_id=document_id, level="success")
    else:
        raise HTTPException(404, "Неизвестное действие")
    act(u, f"document.{action}", d0.business_id, id=document_id, count=n)
    return {"ok": True, "count": n}
