"""Audits, agents, finding cards, recommendations, reports."""

from __future__ import annotations

import asyncio
import re
from datetime import date
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from audit.agents import cards, speech
from audit.agents.orchestrator import AuditError
from audit.agents.registry import AGENTS
from audit.ai.anonymizer import Anonymizer
from audit.api.deps import Auditor, Route, Svc, Viewer, act, business, owned
from audit.core.events import emit
from audit.db.models import AgentTask, Audit, Business, Document, Finding, Recommendation, Report, utcnow
from audit.db.session import session_scope
from audit.engine import taxonomy as tx
from audit.reports import export
from audit.reports.build import ai_usage, payback

router = APIRouter(prefix="/api", route_class=Route)


class AuditIn(BaseModel):
    title: str = Field("", max_length=200)
    period_from: date | None = None
    period_to: date | None = None
    branches: list[str] = []
    sources: list[str] = []
    include_unconfirmed: bool = False
    use_ai: bool = True


class Decision(BaseModel):
    decision: str = Field(pattern="^(open|confirmed|dismissed)$")
    note: str = Field("", max_length=2000)


def _audit(a: Audit) -> dict[str, Any]:
    return {"id": a.id, "business_id": a.business_id, "title": a.title, "period_from": a.period_from, "period_to": a.period_to, "branches": a.branches, "sources": a.sources, "include_unconfirmed": a.include_unconfirmed,
            "use_ai": a.use_ai, "status": a.status, "error": a.error, "created_by": a.created_by, "created_at": a.created_at, "started_at": a.started_at, "finished_at": a.finished_at}


def _task(t: AgentTask) -> dict[str, Any]:
    r = t.result or {}
    return {"id": t.id, "audit_id": t.audit_id, "key": t.key, "agent": t.agent, "title": t.title, "phase": t.phase, "depends_on": t.depends_on, "status": "pending" if t.status == "queued" else t.status, "step": t.step, "attempts": t.attempts,
            "records": t.records_done, "documents": t.documents, "findings": t.findings_count, "error": t.error, "summary": r.get("summary", ""), "ai": r.get("ai") or {}, "started_at": t.started_at, "finished_at": t.finished_at,
            "ms": round(((t.finished_at or utcnow()) - t.started_at).total_seconds() * 1000) if t.started_at else None}


def _do(fn: Any, *args: Any, **kw: Any) -> Any:
    try:
        return fn(*args, **kw)
    except AuditError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/businesses/{business_id}/audits")
def audits(business_id: int, u: Viewer) -> list[dict]:
    business(u, business_id)
    with session_scope() as db:
        n = dict(db.execute(select(Finding.audit_id, func.count()).join(Audit, Audit.id == Finding.audit_id).where(Audit.business_id == business_id).group_by(Finding.audit_id)).all())
        return [{**_audit(a), "findings": n.get(a.id, 0)} for a in db.scalars(select(Audit).where(Audit.business_id == business_id).order_by(Audit.id.desc()))]


@router.post("/businesses/{business_id}/audits")
def start(business_id: int, body: AuditIn, u: Auditor, svc: Svc) -> dict:
    business(u, business_id)
    if set(body.sources) - set(tx.SOURCES):
        raise HTTPException(422, "Неизвестный источник")
    aid = _do(svc.orch.create, business_id, u.login, **body.model_dump())
    act(u, "audit.start", business_id, id=aid)
    return {"id": aid}


@router.get("/audits/{audit_id}")
def audit(audit_id: int, u: Viewer, svc: Svc) -> dict:
    a = owned(u, Audit, audit_id)
    with session_scope() as db:
        tasks = [_task(t) for t in db.scalars(select(AgentTask).where(AgentTask.audit_id == audit_id).order_by(AgentTask.id))]
        last = db.scalar(select(Report.created_at).where(Report.audit_id == audit_id).order_by(Report.id.desc()).limit(1))
        plan = db.scalar(select(AgentTask.result).where(AgentTask.audit_id == audit_id, AgentTask.key == "plan")) or {}
    fs = cards.load(audit_id)
    ai = {"problem": svc.claude.problem(a.business_id), "photos": svc.claude.problem(a.business_id, True), **ai_usage(audit_id)}
    return {**_audit(a), "tasks": tasks, "progress": svc.orch.progress(audit_id), "totals": cards.totals(fs), "findings": len(fs), "report_at": last, "claude": ai, "focus": plan.get("focus", [])}


@router.get("/tasks/{task_id}")
def task(task_id: int, u: Viewer) -> dict:
    """What the agent received, did and handed over."""
    t = owned(u, AgentTask, task_id)
    with session_scope() as db:
        docs = [{"id": d.id, "name": d.name, "source": d.source, "status": d.status, "records": d.record_count} for d in db.scalars(select(Document).where(Document.id.in_(t.documents or [])).order_by(Document.id))]
        by_key = {x.key: x for x in db.scalars(select(AgentTask).where(AgentTask.audit_id == t.audit_id))}
        b = db.get(Business, db.get(Audit, t.audit_id).business_id)
    a, found = AGENTS[t.agent], cards.load(t.audit_id)
    said = speech.full(t.key, t.status, t.step, t.result or {}, t.records_done or 0, Anonymizer.for_business(b.id))
    if t.key == "report" and t.status in ("done", "review"):
        said += " " + speech.outcome(cards.totals(found), len(found), b.currency)
    r = {k: v for k, v in (t.result or {}).items() if k not in ("summary", "ai")}
    return {**_task(t), "say": said, "result": r, "duty": a.duty, "name": a.name, "agent_title": a.title, "kinds": [tx.label(k) for k in a.kinds], "document_list": docs,
            "received_from": [{"agent": by_key[k].agent, "title": AGENTS[by_key[k].agent].title, "status": by_key[k].status} for k in t.depends_on if k in by_key],
            "handed_to": [{"agent": x.agent, "title": AGENTS[x.agent].title} for x in by_key.values() if t.key in x.depends_on and x.agent != t.agent],
            "cards": [{"id": f["id"], "number": f["number"], "title": f["title"], "category": f["category"], "amount": f["amount"], "qc": f["qc"]} for f in found if f["agent"] == t.agent]}


@router.post("/audits/{audit_id}/{action}")
def audit_action(audit_id: int, action: str, u: Auditor, svc: Svc) -> dict:
    a = owned(u, Audit, audit_id)
    if action == "report":
        with session_scope() as db:
            tid = db.scalar(select(AgentTask.id).where(AgentTask.audit_id == audit_id, AgentTask.key == "report"))
        if a.status != "done":
            raise HTTPException(409, "Отчёт формируется после завершения аудита")
        _do(svc.orch.retry, audit_id, tid)
    elif fn := {"pause": svc.orch.pause, "resume": svc.orch.resume, "stop": svc.orch.stop, "retry": svc.orch.retry}.get(action):
        _do(fn, audit_id)
    else:
        raise HTTPException(404, "Неизвестное действие")
    act(u, f"audit.{action}", a.business_id, id=audit_id)
    return {"ok": True}


@router.post("/tasks/{task_id}/{action}")
def task_action(task_id: int, action: str, u: Auditor, svc: Svc) -> dict:
    t = owned(u, AgentTask, task_id)
    if action == "stop":
        _do(svc.orch.stop_task, task_id)
        svc.orch.advance(t.audit_id)
    elif action == "retry":
        _do(svc.orch.retry, t.audit_id, task_id)
    else:
        raise HTTPException(404, "Неизвестное действие")
    act(u, f"task.{action}", id=task_id, agent=t.agent)
    return {"ok": True}


# ---------- finding cards ----------
@router.get("/audits/{audit_id}/findings")
def findings(audit_id: int, u: Viewer) -> dict:
    owned(u, Audit, audit_id)
    fs = cards.load(audit_id)
    return {"items": [{k: v for k, v in f.items() if k not in ("terms", "details")} | {"records": f["record_count"]} for f in fs], "totals": cards.totals(fs)}


@router.get("/findings/{finding_id}")
def finding(finding_id: int, u: Viewer) -> dict:
    f0 = owned(u, Finding, finding_id)
    f = cards.as_dict(f0)
    with session_scope() as db:
        docs = [{"id": d.id, "name": d.name, "source": d.source, "fmt": d.fmt} for d in db.scalars(select(Document).where(Document.id.in_(f["documents"] or [])))]
        recs = [{"id": r.id, "rule": r.rule, "title": r.title} for r in db.scalars(select(Recommendation).where(Recommendation.audit_id == f0.audit_id)) if finding_id in (r.finding_ids or [])]
        rel = {x.number: x.id for x in db.scalars(select(Finding).where(Finding.audit_id == f0.audit_id))}
    return {**f, "agent_title": AGENTS[f["agent"]].title, "evidence": cards.evidence(f["records"], 300), "total_records": f["record_count"], "document_list": docs, "recommendations": recs,
            "overlap_ids": {n: rel[n] for n in f["overlaps"] if n in rel}}


@router.post("/findings/{finding_id}/decision")
def decide(finding_id: int, body: Decision, u: Auditor) -> dict:
    """Only a person confirms or dismisses a card."""
    f0 = owned(u, Finding, finding_id)
    if body.decision == "dismissed" and not body.note.strip():
        raise HTTPException(422, "Напишите причину: она попадёт в отчёт")
    with session_scope() as db:
        f = db.get(Finding, finding_id)
        f.decision, f.decision_note, f.decided_by = body.decision, body.note.strip(), u.login if body.decision != "open" else ""
        biz, number = db.get(Audit, f.audit_id).business_id, f.number
    label = {"open": "возвращена на проверку", "confirmed": "подтверждена человеком", "dismissed": "снята человеком"}[body.decision]
    emit("finding.decision", f"Карточка {number} {label}", business_id=biz, audit_id=f0.audit_id, agent=f0.agent, finding_id=finding_id)
    act(u, "finding.decision", biz, id=finding_id, number=number, decision=body.decision)
    return {"ok": True}


@router.get("/audits/{audit_id}/recommendations")
def recommendations(audit_id: int, u: Viewer) -> list[dict]:
    owned(u, Audit, audit_id)
    with session_scope() as db:
        nums = {f.id: f.number for f in db.scalars(select(Finding).where(Finding.audit_id == audit_id))}
        names = dict(db.execute(select(Document.id, Document.name)).all())
        return [{"id": r.id, "rule": r.rule, "title": r.title, "problem": r.problem, "cause": r.cause, "solution": r.solution, "saving_kind": r.saving_kind, "saving_month": r.saving_month, "profit_month": r.profit_month,
                 "once": r.once, "formula": r.formula, "days": r.days, "cost": r.cost, "payback": payback(r), "priority": r.priority, "ai_comment": r.ai_comment, "details": r.details or [],
                 "documents": [{"id": i, "name": names[i]} for i in r.documents or [] if i in names], "findings": [{"id": i, "number": nums[i]} for i in r.finding_ids or [] if i in nums]}
                for r in db.scalars(select(Recommendation).where(Recommendation.audit_id == audit_id).order_by(Recommendation.priority, Recommendation.id))]


@router.patch("/recommendations/{rec_id}")
def set_cost(rec_id: int, body: dict[str, float | None], u: Auditor) -> dict:
    """The owner knows what the change costs; the payback is then calculated."""
    with session_scope() as db:
        r = db.get(Recommendation, rec_id)
    if not r:
        raise HTTPException(404, "Не найдено")
    owned(u, Audit, r.audit_id)
    cost = body.get("cost")
    if cost is not None and not 0 <= cost <= 1e13:
        raise HTTPException(422, "Стоимость должна быть от 0")
    with session_scope() as db:
        r = db.get(Recommendation, rec_id)
        r.cost = cost
        db.flush()
        db.refresh(r)
        return {"cost": r.cost, "payback": payback(r)}


# ---------- reports ----------
def _report(audit_id: int) -> dict[str, Any]:
    with session_scope() as db:
        r = db.scalar(select(Report).where(Report.audit_id == audit_id).order_by(Report.id.desc()).limit(1))
    if not r:
        raise HTTPException(404, "Отчёта пока нет: он появится после завершения аудита")
    return {**r.data, "report_id": r.id, "created_at": r.created_at.isoformat()}


@router.get("/audits/{audit_id}/report")
def report(audit_id: int, u: Viewer) -> dict:
    owned(u, Audit, audit_id)
    return _report(audit_id)


@router.get("/audits/{audit_id}/report/{fmt}")
async def download(audit_id: int, fmt: str, u: Viewer) -> Response:
    a = await asyncio.to_thread(owned, u, Audit, audit_id)
    if fmt not in export.EXPORT:
        raise HTTPException(404, "Формат не поддерживается")
    d = await asyncio.to_thread(_report, audit_id)
    data = await asyncio.to_thread(export.EXPORT[fmt], d)
    act(u, "report.export", a.business_id, id=audit_id, format=fmt)
    name = re.sub(r"[^\w\-. ]+", "", f"{d['head']['title']}", flags=re.U).strip() or "audit"
    return Response(data, media_type=export.MIME[fmt], headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.{fmt}"})

