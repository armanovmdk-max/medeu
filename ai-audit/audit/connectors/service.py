"""Connections: check, load by months, keep answers as originals."""

from __future__ import annotations

import calendar
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select

from audit.connectors.base import Connector, Pull
from audit.connectors.iiko import Iiko
from audit.connectors.onec import OneC
from audit.connectors.transport import ConnectorError, NoData, WriteForbidden
from audit.core import vault
from audit.core.events import emit
from audit.core.queue import JobQueue, TemporaryError, in_thread
from audit.db.models import Connection, Document, Record, utcnow
from audit.db.session import session_scope
from audit.documents import storage
from audit.documents.service import DocumentService, Duplicate, register_saved
from audit.engine import taxonomy as tx

SYSTEMS: dict[str, type[Connector]] = {"iiko": Iiko, "1c": OneC}
DOC_TYPE = {"inventory": "stock"}  # sections that are called differently among the documents


def months(start: date, end: date) -> list[tuple[date, date]]:
    """Whole calendar months up to today: a repeated load replaces a month, never a part of it."""
    out, d, today = [], start.replace(day=1), date.today()
    while d <= min(end, today):
        last = d.replace(day=calendar.monthrange(d.year, d.month)[1])
        out.append((d, min(last, today)))
        d = last + timedelta(days=1)
    return out


class ConnectorService:
    def __init__(self, queue: JobQueue, documents: DocumentService, factory: Callable[..., Connector] | None = None) -> None:
        self.queue, self.documents, self.factory = queue, documents, factory
        queue.register("sync", self.sync)

    def _open(self, c: Connection) -> Connector:
        pw = vault.get(c.secret_name) or ""
        if self.factory:  # tests
            return self.factory(c, pw)
        return SYSTEMS[c.system](c.base_url, c.login, pw, c.config or {})

    async def test(self, connection_id: int) -> dict[str, Any]:
        with session_scope() as db:
            c = db.get(Connection, connection_id)
        try:
            async with await in_thread(self._open, c) as x:
                text, status = await x.test(), "ok"
        except (ConnectorError, TemporaryError, WriteForbidden, vault.VaultError) as e:
            text, status = str(e), "error"
        self._mark(connection_id, status, text, checked=True)
        emit("connection.checked", f"{c.name}: {text}", business_id=c.business_id, level="success" if status == "ok" else "error")
        return {"status": status, "text": text}

    @staticmethod
    def _mark(cid: int, status: str, text: str, *, checked: bool = False, synced: bool = False) -> None:
        with session_scope() as db:
            c = db.get(Connection, cid)
            if c:
                c.status, c.status_text = status, text
                if checked:
                    c.checked_at = utcnow()
                if synced:
                    c.synced_at = utcnow()

    async def sync(self, connection_id: int, payload: dict[str, Any]) -> None:
        with session_scope() as db:
            c = db.get(Connection, connection_id)
        if not c:
            return
        start, end = date.fromisoformat(payload["from"]), date.fromisoformat(payload["to"])
        cls = SYSTEMS[c.system]
        chosen = [d for d in payload.get("datasets") or cls.datasets if d in cls.datasets]
        done, answers, problems = 0, 0, []
        self._mark(connection_id, "sync", "Идёт загрузка")
        emit("sync.started", f"{c.name}: загрузка за {start:%d.%m.%Y} — {end:%d.%m.%Y}. Только чтение", business_id=c.business_id)
        try:
            async with await in_thread(self._open, c) as x:
                for ds in chosen:
                    parts, empty = months(start, end), ""
                    for m1, m2 in parts[-1:] if ds == "recipes" else parts:
                        try:
                            async for p in x.pull(ds, m1, m2):
                                done += await in_thread(self._save, c, p, m1)
                                answers += 1
                            empty = ""
                        except NoData as e:
                            empty = str(e)
                        except ConnectorError as e:
                            problems.append(f"{cls.datasets[ds]}: {e}")
                            emit("sync.problem", f"{c.name}: {cls.datasets[ds]} — {e}", business_id=c.business_id, level="warning")
                            break  # the same section will fail for other months too
                    if empty:  # months before the start of work may be empty, the last one should not be
                        problems.append(f"{cls.datasets[ds]}: {empty}")
                        emit("sync.problem", f"{c.name}: {cls.datasets[ds]} — {empty}", business_id=c.business_id, level="warning")
        except (ConnectorError, WriteForbidden, vault.VaultError) as e:
            self._mark(connection_id, "error", str(e), checked=True)
            emit("sync.error", f"{c.name}: {e}", business_id=c.business_id, level="error")
            return
        text = f"Загружено записей: {done}" + (f". Не загружено разделов: {len(problems)}" if problems else "")
        self._mark(connection_id, "ok" if answers or not problems else "error", "\n".join([text, *problems]), checked=True, synced=True)
        emit("sync.finished", f"{c.name}: {text}", business_id=c.business_id, level="warning" if problems else "success")

    def failed(self, kind: str, ref: int, err: str) -> None:
        if kind == "sync":
            self._mark(ref, "error", err[:500], checked=True)
            with session_scope() as db:
                c = db.get(Connection, ref)
                biz, name = (c.business_id, c.name) if c else (None, "")
            emit("sync.error", f"{name}: {err[:300]}", business_id=biz, level="error")

    def _save(self, c: Connection, p: Pull, month: date) -> int:
        if not p.records:
            return 0
        key = f"{p.dataset}|{'' if p.at else p.name}|{month:%Y-%m}"
        meta = {"sync_key": key, **({"snapshot": c.base_url, "at": p.at.isoformat()} if p.at else {})}
        saved = storage.save_bytes(p.raw, p.ext)
        try:
            doc = register_saved(c.business_id, saved, f"{p.name}.{p.ext}", user=c.name, source=c.system, doc_type=DOC_TYPE.get(p.dataset, p.dataset), connection_id=c.id, meta=meta)
            fresh = True
        except Duplicate as e:
            doc, fresh = e.document_id, False
        with session_scope() as db:
            if not fresh:
                d = db.get(Document, doc)
                if d.status != "rejected" or "replaced_by" not in (d.meta or {}):
                    return 0  # nothing has changed since the last load
                # the system has returned to an earlier state: that answer is valid again
                d.connection_id, d.status, d.meta = c.id, "queued", {k: v for k, v in d.meta.items() if k != "replaced_by"}
            for old in db.scalars(select(Document).where(Document.connection_id == c.id, Document.id != doc, Document.status != "rejected")):
                if (old.meta or {}).get("sync_key") == key:
                    old.status, old.meta = "rejected", {**old.meta, "replaced_by": doc}
            rows = []
            for n, r in enumerate(p.records if fresh else [], 1):
                bad = r["kind"] in tx.MONEY_KINDS and r.get("amount") is None or (r.get("date") is None and r["kind"] not in tx.UNDATED_KINDS)
                rows.append(Record(**{"business_id": c.business_id, "document_id": doc, "row": n, "source": c.system, "text": "", "flags": (["no_amount"] if r.get("amount") is None and r["kind"] in tx.MONEY_KINDS else [])
                                      + (["no_date"] if r.get("date") is None and r["kind"] not in tx.UNDATED_KINDS else []), "status": "review" if bad else "confirmed", "confidence": 1.0, **r}))
            db.add_all(rows)
        self.documents.submit(doc)  # arithmetic, matching and conclusion go the common way
        return len(p.records)


def schedule(queue: JobQueue, connection_id: int, start: date, end: date, datasets: list[str]) -> None:
    queue.enqueue("sync", connection_id, **{"from": start.isoformat(), "to": end.isoformat(), "datasets": datasets})

