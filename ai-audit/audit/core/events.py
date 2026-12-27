"""Event journal: every event is stored first, then pushed to open browsers.

The live screen shows only these events; nothing is simulated.
"""

from __future__ import annotations

import asyncio
from typing import Any

from audit.core.logging import get_logger
from audit.db.models import Event
from audit.db.session import session_scope

log = get_logger("events")


def as_dict(e: Event) -> dict[str, Any]:
    return {"id": e.id, "business_id": e.business_id, "audit_id": e.audit_id, "document_id": e.document_id,
            "agent": e.agent, "type": e.type, "level": e.level, "message": e.message, "data": e.data or {},
            "at": e.at.isoformat()}


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subs: set[asyncio.Queue[dict]] = set()

    def bind(self, loop: asyncio.AbstractEventLoop | None) -> None:
        self._loop = loop

    def emit(self, type: str, message: str, *, level: str = "info", business_id: int | None = None,
             audit_id: int | None = None, document_id: int | None = None, agent: str | None = None,
             store: bool = True, **data: Any) -> None:
        """Callable from any thread. store=False is for progress ticks that need no history."""
        e = Event(type=type, message=message, level=level, business_id=business_id, audit_id=audit_id,
                  document_id=document_id, agent=agent, data=data)
        if store:
            with session_scope() as db:
                db.add(e)
                db.flush()
                payload = as_dict(e)
        else:
            from audit.db.models import utcnow

            e.id, e.at = 0, utcnow()
            payload = as_dict(e)
        if self._loop and self._subs and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._push, payload)

    def _push(self, payload: dict) -> None:
        for q in list(self._subs):
            if q.full():  # a stalled browser reconnects and reads the missed part from the database
                self._subs.discard(q)
                q.get_nowait()
                q.put_nowait({"type": "_overflow"})
            else:
                q.put_nowait(payload)

    def subscribe(self) -> asyncio.Queue[dict]:
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict]) -> None:
        self._subs.discard(q)


bus = EventBus()
emit = bus.emit
