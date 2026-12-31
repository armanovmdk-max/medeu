"""Deleting everything about one business: records, originals, pictures, passwords and, on request, old backups."""

from __future__ import annotations

import contextlib
from typing import Any

from sqlalchemy import delete, func, select

from audit.core import backup, vault
from audit.db import session
from audit.db.models import (
    ActionLog,
    AgentTask,
    AiCache,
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
)
from audit.db.session import session_scope
from audit.documents import storage


def running(business_id: int) -> str | None:
    """Why the business cannot be deleted right now."""
    with session_scope() as db:
        if db.scalar(select(func.count()).select_from(Connection).where(Connection.business_id == business_id, Connection.status == "sync")):
            return "Идёт загрузка из внешней системы. Дождитесь её окончания"
        if db.scalar(select(func.count()).select_from(Document).where(Document.business_id == business_id, Document.status == "processing")):
            return "Документы ещё обрабатываются. Дождитесь окончания"
    return None


def business(business_id: int) -> dict[str, int]:
    """Audits must be stopped before. Files that belong to another business too are kept."""
    with session_scope() as db:
        docs = {d.id: d.stored_as for d in db.scalars(select(Document).where(Document.business_id == business_id))}
        pages = [p for p in db.scalars(select(Page.image).where(Page.document_id.in_(docs))) if p]
        audits = list(db.scalars(select(Audit.id).where(Audit.business_id == business_id)))
        tasks = list(db.scalars(select(AgentTask.id).where(AgentTask.audit_id.in_(audits))))
        conns = list(db.scalars(select(Connection).where(Connection.business_id == business_id)))
        secrets = [c.secret_name for c in conns]
        records = db.scalar(select(func.count()).select_from(Record).where(Record.business_id == business_id))
        for kind, refs in (("document", list(docs)), ("agent", tasks), ("sync", [c.id for c in conns])):
            db.execute(delete(Job).where(Job.kind == kind, Job.ref.in_(refs)))
        db.execute(delete(RecordChange).where(RecordChange.record_id.in_(select(Record.id).where(Record.business_id == business_id))))
        for m, cond in ((Report, Report.audit_id.in_(audits)), (Recommendation, Recommendation.audit_id.in_(audits)), (Finding, Finding.audit_id.in_(audits)), (AgentTask, AgentTask.audit_id.in_(audits)),
                        (Audit, Audit.business_id == business_id), (Record, Record.business_id == business_id), (Page, Page.document_id.in_(docs)), (Document, Document.business_id == business_id),
                        (Journal, Journal.business_id == business_id), (Connection, Connection.business_id == business_id), (Event, Event.business_id == business_id),
                        (Membership, Membership.business_id == business_id), (Business, Business.id == business_id)):
            db.execute(delete(m).where(cond))
        for c in db.scalars(select(ApiCall).where(ApiCall.business_id == business_id)):  # costs stay in the log
            c.business_id = None
        for a in db.scalars(select(ActionLog).where(ActionLog.business_id == business_id)):  # who did what stays, names of files do not
            a.details = {}
        db.execute(delete(AiCache))  # answers do not know whose they are; without them a repeated check only costs a little more
    for name in secrets:
        vault.delete(name)
    with session_scope() as db:
        used = set(db.scalars(select(Document.stored_as).where(Document.stored_as.in_(docs.values()))))
        seen = set(db.scalars(select(Page.image).where(Page.image.in_(pages))))
    for name in set(docs.values()) - used:
        backup.storage_free(storage.original_path(name))
    for name in set(pages) - seen:
        backup.storage_free(storage.derived_path(name))
    with contextlib.suppress(Exception):  # somebody is reading: the deleted data is overwritten anyway
        session.compact()
    return {"documents": len(docs), "records": records or 0, "audits": len(audits)}


def with_copies(business_id: int, copies: bool) -> dict[str, Any]:
    r = business(business_id)
    return {**r, "backup": backup.start_over()["name"] if copies else None}
