"""Businesses, consent, demo, dashboard with drill-down to primary documents."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from audit import demo
from audit.agents import cards
from audit.agents.registry import AGENTS, PHASES
from audit.api.deps import Admin, Auditor, Route, Svc, Viewer, act, allowed, business
from audit.db.models import (
    AgentTask,
    ApiCall,
    Audit,
    Business,
    Connection,
    Document,
    Event,
    Finding,
    Job,
    Journal,
    Membership,
    Page,
    Recommendation,
    Record,
    RecordChange,
    Report,
    utcnow,
)
from audit.db.session import session_scope
from audit.documents.service import STAGES
from audit.documents.tabular import FIELD_LABELS
from audit.engine import ledger
from audit.engine import taxonomy as tx
from audit.engine.detectors import THRESHOLDS

router = APIRouter(prefix="/api", route_class=Route)
CONSENT_VERSION = 1


class BusinessIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = "other"
    currency: str = Field("₸", min_length=1, max_length=8)
    about: str = Field("", max_length=2000)


class BusinessPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    kind: str | None = None
    currency: str | None = Field(None, min_length=1, max_length=8)
    about: str | None = Field(None, max_length=2000)
    thresholds: dict[str, float] | None = None
    fixed_categories: list[str] | None = None
    no_cogs: bool | None = None
    sales_priority: list[str] | None = None


class Consent(BaseModel):
    data: bool
    images: bool
    person: str = Field("", max_length=200, description="кто дал согласие от имени клиента")


@router.get("/dict")
def dictionary(_: Viewer) -> dict:
    return {"kinds": tx.KINDS, "expense_categories": tx.EXPENSE_CATEGORIES, "income_categories": tx.INCOME_CATEGORIES, "doc_types": tx.DOC_TYPES, "journal_kinds": tx.JOURNAL_KINDS, "sources": tx.SOURCES,
            "payments": tx.PAYMENTS, "business_kinds": tx.BUSINESS_KINDS, "flags": tx.FLAGS, "record_statuses": tx.RECORD_STATUSES, "fields": FIELD_LABELS, "stages": STAGES, "money_kinds": sorted(tx.MONEY_KINDS),
            "categories": cards.CATEGORIES, "risks": cards.RISKS, "qc": cards.QC, "thresholds": {k: {"value": v[0], "label": v[1]} for k, v in THRESHOLDS.items()}, "fixed_default": list(tx.DEFAULT_FIXED),
            "agents": [{"id": a.id, "name": a.name, "title": a.title, "duty": a.duty} for a in AGENTS.values()], "phases": {n: {"name": p[0], "from": p[1], "to": p[2]} for n, p in PHASES.items()}}


def view(b: Business) -> dict[str, Any]:
    p = b.profile or {}
    return {"id": b.id, "name": b.name, "kind": b.kind, "currency": b.currency, "demo": b.demo, "about": p.get("about", ""), "thresholds": p.get("thresholds") or {}, "fixed_categories": p.get("fixed_categories"),
            "no_cogs": bool(p.get("no_cogs")), "sales_priority": p.get("sales_priority") or list(ledger.SALES_PRIORITY), "consent": b.consent or {}, "created_at": b.created_at}


@router.get("/businesses")
def businesses(u: Viewer) -> list[dict]:
    ids = allowed(u)
    with session_scope() as db:
        q = select(Business).order_by(Business.id)
        if ids is not None:
            q = q.where(Business.id.in_(ids))
        docs = dict(db.execute(select(Document.business_id, func.count()).where(Document.status != "rejected").group_by(Document.business_id)).all())
        return [{**view(b), "documents": docs.get(b.id, 0)} for b in db.scalars(q)]


@router.post("/businesses")
def add_business(body: BusinessIn, u: Auditor) -> dict:
    if body.kind not in tx.BUSINESS_KINDS:
        raise HTTPException(422, "Неизвестный вид бизнеса")
    with session_scope() as db:
        b = Business(name=body.name.strip(), kind=body.kind, currency=body.currency, profile={"about": body.about})
        db.add(b)
        db.flush()
        if u.role != "admin":
            db.add(Membership(user_id=u.id, business_id=b.id))
        out = view(b)
    act(u, "business.add", out["id"], name=out["name"])
    return out


@router.patch("/businesses/{business_id}")
def edit_business(business_id: int, body: BusinessPatch, u: Auditor) -> dict:
    business(u, business_id)
    if body.kind is not None and body.kind not in tx.BUSINESS_KINDS:
        raise HTTPException(422, "Неизвестный вид бизнеса")
    if body.thresholds and (bad := set(body.thresholds) - set(THRESHOLDS)):
        raise HTTPException(422, f"Неизвестный порог: {', '.join(sorted(bad))}")
    if body.thresholds and any(v < 0 or v > 1e9 for v in body.thresholds.values()):
        raise HTTPException(422, "Порог должен быть от 0")
    if body.fixed_categories and set(body.fixed_categories) - set(tx.EXPENSE_CATEGORIES):
        raise HTTPException(422, "Неизвестная статья расходов")
    if body.sales_priority and set(body.sales_priority) != set(ledger.SALES_PRIORITY):
        raise HTTPException(422, "Перечислите все источники")
    with session_scope() as db:
        b = db.get(Business, business_id)
        for f in ("name", "kind", "currency"):
            if (v := getattr(body, f)) is not None:
                setattr(b, f, v)
        p = {k: v for k in ("about", "thresholds", "fixed_categories", "no_cogs", "sales_priority") if (v := getattr(body, k)) is not None}
        b.profile = {**(b.profile or {}), **p}
        out = view(b)
    act(u, "business.edit", business_id, fields=sorted(body.model_dump(exclude_none=True)))
    return out


@router.put("/businesses/{business_id}/consent")
def consent(business_id: int, body: Consent, u: Admin) -> dict:
    """Permission of the client to send data to the external AI provider."""
    business(u, business_id)
    if (body.data or body.images) and not body.person.strip():
        raise HTTPException(422, "Укажите, кто дал согласие от имени клиента")
    if body.images and not body.data:
        raise HTTPException(422, "Передача фотографий включает передачу данных: отметьте оба согласия")
    c = {"data": body.data, "images": body.images, "person": body.person.strip(), "by": u.login, "at": utcnow().isoformat(), "text_version": CONSENT_VERSION}
    with session_scope() as db:
        db.get(Business, business_id).consent = c
    act(u, "consent", business_id, **c)
    return c


@router.post("/demo")
async def make_demo(u: Auditor, svc: Svc) -> dict:
    biz = await asyncio.to_thread(demo.load, svc.docs, u.login)
    if u.role != "admin":
        with session_scope() as db:
            db.add(Membership(user_id=u.id, business_id=biz))
    act(u, "demo", biz)
    return {"id": biz}


@router.delete("/businesses/{business_id}")
def drop_demo(business_id: int, u: Admin, svc: Svc) -> dict:
    """Only DEMO data can be deleted. Real documents are kept."""
    if not business(u, business_id).demo:
        raise HTTPException(409, "Удалить можно только DEMO-предприятие")
    with session_scope() as db:
        audits = list(db.scalars(select(Audit).where(Audit.business_id == business_id)))
        ids, docs = [a.id for a in audits], list(db.scalars(select(Document.id).where(Document.business_id == business_id)))
        busy = [a.id for a in audits if a.status in ("running", "paused")]
    for i in busy:
        svc.orch.stop(i)
    with session_scope() as db:
        tasks = list(db.scalars(select(AgentTask.id).where(AgentTask.audit_id.in_(ids))))
        db.execute(delete(Job).where(Job.kind == "document", Job.ref.in_(docs)))
        db.execute(delete(Job).where(Job.kind == "agent", Job.ref.in_(tasks)))
        db.execute(delete(RecordChange).where(RecordChange.record_id.in_(select(Record.id).where(Record.business_id == business_id))))
        for m, cond in ((Report, Report.audit_id.in_(ids)), (Recommendation, Recommendation.audit_id.in_(ids)), (Finding, Finding.audit_id.in_(ids)), (AgentTask, AgentTask.audit_id.in_(ids)),
                        (Audit, Audit.business_id == business_id), (Record, Record.business_id == business_id), (Page, Page.document_id.in_(docs)), (Document, Document.business_id == business_id),
                        (Journal, Journal.business_id == business_id), (Connection, Connection.business_id == business_id), (Event, Event.business_id == business_id),
                        (Membership, Membership.business_id == business_id), (Business, Business.id == business_id)):
            db.execute(delete(m).where(cond))
        for c in db.scalars(select(ApiCall).where(ApiCall.business_id == business_id)):  # costs stay in the log
            c.business_id = None
    act(u, "demo.delete", business_id)
    return {"ok": True}


# ---------- dashboard ----------
def scope(business_id: int, u: Viewer, date_from: Annotated[date | None, Query(alias="from")] = None, date_to: Annotated[date | None, Query(alias="to")] = None, branch: str | None = None,
          source: str | None = None, category: str | None = None, supplier: str | None = None, employee: str | None = None, unconfirmed: bool = False) -> ledger.Scope:
    business(u, business_id)
    return ledger.Scope(business_id, date_from, date_to, (branch,) if branch else (), (source,) if source else (), unconfirmed, category or None, supplier or None, employee or None)


ScopeQ = Annotated[ledger.Scope, Depends(scope)]


@router.get("/businesses/{business_id}/metrics")
def metrics(sc: ScopeQ, step: str = Query("day", pattern="^(day|week|month)$")) -> dict:
    led = ledger.load(sc)
    m = {k: v.as_dict() for k, v in led.metrics().items()}
    daily = led.daily_by_source()
    several = {d: v for d, v in daily.items() if len(v) > 1}
    return {"metrics": m, "series": led.series(step), "monthly": led.monthly(), "coverage": led.coverage(), "narrowed": bool(sc.category or sc.supplier or sc.employee),
            "breakdowns": {"costs": led.breakdown("costs", "category"), "items": led.breakdown("sale", "item"), "suppliers": led.breakdown("purchase", "counterparty"), "sales_employees": led.breakdown("sale", "employee"),
                           "branches": led.breakdown("sale", "branch"), "payments": led.breakdown("sale", "payment"), "writeoffs": led.breakdown("writeoff", "item")},
            "sources_daily": [{"date": d, **{k: float(x) for k, x in v.items()}} for d, v in sorted(several.items())][:400]}


@router.get("/businesses/{business_id}/filters")
def filters(business_id: int, u: Viewer) -> dict:
    business(u, business_id)
    with session_scope() as db:
        def values(col: Any, *cond: Any) -> list[str]:
            return [x for x in db.scalars(select(col).where(Record.business_id == business_id, Record.status != "rejected", col.is_not(None), *cond).distinct().order_by(col).limit(1000)) if x]
        lo, hi = db.execute(select(func.min(Record.date), func.max(Record.date)).where(Record.business_id == business_id, Record.status != "rejected", Record.kind != "note")).one()
        return {"branches": values(Record.branch), "sources": values(Record.source), "categories": values(Record.category), "suppliers": values(Record.counterparty, Record.kind.in_(("purchase", "receipt", "payable"))),
                "employees": values(Record.employee), "from": lo, "to": hi}


@router.get("/businesses/{business_id}/metrics/{key}")
def metric(key: str, sc: ScopeQ, offset: int = 0, limit: int = 100) -> dict:
    """The formula and every record behind a number."""
    m = ledger.load(sc).metrics().get(key)
    if not m:
        raise HTTPException(404, "Нет такого показателя")
    rows = sorted(m.rows, key=lambda r: (r.date is None, r.date or date.min, r.id))
    page = [r.id for r in rows[offset:offset + min(limit, 500)]]
    return {**m.as_dict(), "total": len(rows), "rows": cards.evidence(page, 500)}
