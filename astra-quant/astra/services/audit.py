"""Audit trail: every significant operation is written to the database and
to the JSON log. Audit failures never crash the caller."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from astra.core.logging import get_logger
from astra.db.models import AuditLog
from astra.db.session import session_scope

log = get_logger("audit")


def audit(action: str, actor: str = "system", entity: str | None = None,
          entity_id: str | int | None = None, level: str = "info",
          details: dict[str, Any] | None = None) -> None:
    details = details or {}
    log.log(
        {"info": 20, "warning": 30, "error": 40, "critical": 50}.get(level, 20),
        action,
        extra={"ctx": {"actor": actor, "entity": entity, "entity_id": entity_id, **details}},
    )
    try:
        with session_scope() as s:
            s.add(AuditLog(actor=actor, action=action, entity=entity,
                           entity_id=None if entity_id is None else str(entity_id),
                           level=level, details=details))
    except Exception:  # pragma: no cover - logged, never raised
        log.exception("audit write failed")


def recent(limit: int = 100) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
        return [
            {"id": r.id, "ts": r.ts.isoformat(), "actor": r.actor, "action": r.action,
             "entity": r.entity, "entity_id": r.entity_id, "level": r.level, "details": r.details}
            for r in rows
        ]
