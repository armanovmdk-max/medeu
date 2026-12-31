"""Connections: check, load by months or on schedule, keep answers as originals."""

from __future__ import annotations

import asyncio
import calendar
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from audit.connectors import folder
from audit.connectors.base import USE, Connector, Pull
from audit.connectors.iiko import Iiko
from audit.connectors.onec import OneC
from audit.connectors.transport import ConnectorError, NoData, WriteForbidden
from audit.core import vault
from audit.core.events import emit
from audit.core.logging import get_logger
from audit.core.queue import JobQueue, TemporaryError, in_thread
from audit.db.models import Connection, Document, Plan, Record, utcnow
from audit.db.session import session_scope
from audit.documents import storage
from audit.documents.service import DocumentService, Duplicate, guess_source, register_saved
from audit.engine import taxonomy as tx
from audit.engine.values import plural

log = get_logger("connectors")
SYSTEMS: dict[str, type[Connector]] = {"iiko": Iiko, "1c": OneC, "folder": folder.Folder}
DOC_TYPE = {"inventory": "stock"}  # sections that are called differently among the documents
ATTEMPTS = 5  # an automatic load that found the server unavailable is repeated every hour
PROBE_DAYS = 14
BUSY = ("queued", "processing")


def months(start: date, end: date) -> list[tuple[date, date]]:
    """Whole calendar months up to today: a repeated load replaces a month, never a part of it."""
    out, d, today = [], start.replace(day=1), date.today()
    while d <= min(end, today):
        last = d.replace(day=calendar.monthrange(d.year, d.month)[1])
        out.append((d, min(last, today)))
        d = last + timedelta(days=1)
    return out


def next_time(p: Plan, now: datetime | None = None) -> datetime | None:
    """The next automatic load. `now` is the local time of this computer without a zone."""
    now = now or datetime.now()
    if p.every == "hour":
        return (now + timedelta(hours=1)).astimezone()
    if p.every not in ("day", "week"):
        return None
    h, m = map(int, p.at.split(":"))
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    while t <= now or (p.every == "week" and t.weekday()):  # weekly loads come on Mondays
        t += timedelta(days=1)
    return t.astimezone()


def plan_of(db: Any, connection_id: int) -> Plan:
    p = db.get(Plan, connection_id)
    if not p:
        p = Plan(connection_id=connection_id, every="", at="04:00", months=3, audit=True, use_ai=False, attempts=0, run={}, last={}, access={}, control={}, seen={})
        db.add(p)
        db.flush()
    return p


def window(n: int, today: date) -> date:
    """The first day of the period that covers this month and `n - 1` months before it."""
    y, m = divmod(today.year * 12 + today.month - n, 12)
    return date(y, m + 1, 1)


class ConnectorService:
    def __init__(self, queue: JobQueue, documents: DocumentService, factory: Callable[..., Connector] | None = None, start_audit: Callable[..., int] | None = None) -> None:
        self.queue, self.documents, self.factory, self.start_audit = queue, documents, factory, start_audit
        queue.register("sync", self.sync)

    def _open(self, c: Connection) -> Connector:
        pw = vault.get(c.secret_name) or ""
        if self.factory and c.system != "folder":  # tests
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
        if payload.get("probe"):
            await self.probe(c)
            return
        auto = bool(payload.get("auto"))
        start, end = date.fromisoformat(payload["from"]), date.fromisoformat(payload["to"])
        cls = SYSTEMS[c.system]
        chosen = [d for d in payload.get("datasets") or cls.datasets if d in cls.datasets]
        done, answers, problems, later, fresh = 0, 0, [], False, []
        self._mark(connection_id, "sync", "Идёт загрузка")
        emit("sync.started", f"{c.name}: " + ("просматриваю папку. " if c.system == "folder" else f"загрузка за {start:%d.%m.%Y} — {end:%d.%m.%Y}. ") + "Только чтение", business_id=c.business_id)

        def problem(ds: str, text: str) -> None:
            problems.append(f"{cls.datasets[ds]}: {text}")
            emit("sync.problem", f"{c.name}: {cls.datasets[ds]} — {text}", business_id=c.business_id, level="warning")

        try:
            if c.system == "folder":
                fresh, bad = await self._collect(c)
                for x in bad:
                    problem("files", x)
                done = answers = len(fresh)
            async with await in_thread(self._open, c) as x:
                for ds in chosen if c.system != "folder" else []:
                    parts, empty = months(start, end), ""
                    for m1, m2 in parts[-1:] if ds == "recipes" else parts:
                        try:
                            async for p in x.pull(ds, m1, m2):
                                n, doc = await in_thread(self._save, c, p, m1)
                                done += n
                                fresh += [doc] if doc else []
                                answers += 1
                            empty = ""
                        except NoData as e:
                            empty = str(e)
                        except ConnectorError as e:
                            problem(ds, str(e))
                            later |= e.later
                            break  # the same section will fail for other months too
                        except TemporaryError as e:
                            await x.alive()  # the whole server is down: the queue repeats the load
                            problem(ds, str(e))
                            later = True
                            break
                    if empty:  # months before the start of work may be empty, the last one should not be
                        problem(ds, empty)
        except TemporaryError:
            self._wait_for(connection_id, payload, fresh, auto)  # the repeated load will find them unchanged
            raise
        except (ConnectorError, WriteForbidden, vault.VaultError) as e:
            self._wait_for(connection_id, payload, fresh, auto)
            self._mark(connection_id, "error", str(e), checked=True)
            emit("sync.error", f"{c.name}: {e}", business_id=c.business_id, level="error")
            self._loaded(connection_id, payload, ok=False, later=getattr(e, "later", False), text=str(e))
            return
        text = (plural(done, "новый файл", "новых файла", "новых файлов") if done else "Новых файлов нет") if c.system == "folder" else f"Загружено записей: {done}"
        text += (". Не загружено " + ("файлов" if c.system == "folder" else "разделов") + f": {len(problems)}") if problems else ""
        ok = bool(answers) or not problems
        self._mark(connection_id, "ok" if ok else "error", "\n".join([text, *problems]), checked=True, synced=True)
        emit("sync.finished", f"{c.name}: {text}", business_id=c.business_id, level="warning" if problems else "success")
        self._wait_for(connection_id, payload, fresh, auto)
        self._loaded(connection_id, payload, ok=ok, later=later, text=text, documents=len(fresh))

    def failed(self, kind: str, ref: int, err: str) -> None:
        if kind == "sync":
            self._mark(ref, "error", err[:500], checked=True)
            with session_scope() as db:
                c = db.get(Connection, ref)
                biz, name = (c.business_id, c.name) if c else (None, "")
            emit("sync.error", f"{name}: {err[:300]}", business_id=biz, level="error")
            self._loaded(ref, {}, ok=False, later=True, text=err[:500])

    # ---------- check of every section ----------
    async def probe(self, c: Connection) -> None:
        """Reads the last two weeks of every section without saving anything: shows what the given rights are enough for."""
        cls, items, error = SYSTEMS[c.system], [], ""
        end = date.today()
        self._mark(c.id, "sync", "Проверяю каждый раздел. Данные не сохраняются")
        try:
            async with await in_thread(self._open, c) as x:
                text = await x.test()
                for ds, title in cls.datasets.items() if c.system != "folder" else ():
                    n = 0
                    try:
                        async for p in x.pull(ds, end - timedelta(days=PROBE_DAYS - 1), end):
                            n += len(p.records)
                        state, note = ("ok", "") if n else ("empty", f"Раздел отвечает, но за {PROBE_DAYS} дней записей нет. Если они были, проверьте права")
                    except NoData as e:
                        state, note = "empty", str(e)
                    except (ConnectorError, TemporaryError) as e:
                        state, note = "error", str(e)
                    items.append({"key": ds, "title": title, "state": state, "records": n, "text": note, "use": USE.get(ds, "")})
                    emit("connection.section", f"{c.name}: {title}", business_id=c.business_id, store=False)
        except (ConnectorError, TemporaryError, WriteForbidden, vault.VaultError) as e:
            error = text = str(e)
        good = sum(1 for i in items if i["state"] != "error")
        if items:
            text = f"Отвечает разделов: {good} из {len(items)}, записи есть в {sum(1 for i in items if i['records'])}"
        with session_scope() as db:
            plan_of(db, c.id).access = {"at": utcnow().isoformat(), "items": items, "error": error}
        bad = bool(error) or bool(items) and not good
        self._mark(c.id, "error" if bad else "ok", text, checked=True)
        emit("connection.checked", f"{c.name}: {text}", business_id=c.business_id, level="error" if bad else "warning" if good < len(items) else "success")

    # ---------- exchange folder ----------
    async def _collect(self, c: Connection) -> tuple[list[int], list[str]]:
        """New and changed files become documents. The folder itself is only read."""
        root = await in_thread(folder.check_folder, c.base_url)
        with session_scope() as db:
            seen = dict(plan_of(db, c.id).seen or {})
        now = {n: (p, [st.st_mtime_ns, st.st_size]) for n, p, st in await in_thread(lambda: [x for x in folder.files(root) if folder.ready(x[2])])}
        new = {n: v for n, v in now.items() if seen.get(n) != v[1]}
        if new:
            await asyncio.sleep(folder.PAUSE)  # a copied file keeps its old date: only its size shows that it is not complete
        docs, bad = [], []
        for name, (path, sign) in new.items():
            doc, why, again = await in_thread(self._take, c, name, path, sign)
            docs += [doc] if doc else []
            bad += [f"{name} — {why}"] if why else []
            if not again:
                seen[name] = sign
        with session_scope() as db:
            plan_of(db, c.id).seen = {n: v for n, v in seen.items() if n in now}
        return docs, bad

    def _take(self, c: Connection, name: str, path: Any, sign: list[int]) -> tuple[int | None, str, bool]:
        """(document, why it was not taken, look at it again next time)."""
        try:
            st = path.stat()
            if [st.st_mtime_ns, st.st_size] != sign:
                return None, "", True
            with open(path, "rb") as f:
                saved = storage.save_stream(f, path.name)
            doc = register_saved(c.business_id, saved, path.name[-300:], user=c.name, source=guess_source(saved["fmt"], name, None), connection_id=c.id, meta={"path": name})
        except Duplicate:
            return None, "", False
        except storage.UploadRejected as e:
            return None, str(e), False
        except OSError as e:
            return None, f"файл не открывается ({type(e).__name__})", True
        self.documents.submit(doc)
        return doc, "", False

    @staticmethod
    def _supersede(db: Any, connection_id: int) -> None:
        """A newer file with the same name replaces the older one only when it covers the same days."""
        by: dict[str, list[Document]] = {}
        for d in db.scalars(select(Document).where(Document.connection_id == connection_id, Document.status != "rejected").order_by(Document.id)):
            if path := (d.meta or {}).get("path"):
                by.setdefault(path, []).append(d)
        for ds in by.values():
            new = ds[-1]
            if new.status not in ("done", "review") or not new.record_count:
                continue
            for old in ds[:-1]:
                same = old.doc_type == new.doc_type and ((not old.period_from and not new.period_from) or (old.period_from and new.period_from and new.period_from <= old.period_from and new.period_to >= old.period_to))
                if same or not old.record_count:
                    old.status, old.meta = "rejected", {**old.meta, "replaced_by": new.id}

    # ---------- automatic work ----------
    @staticmethod
    def _wait_for(connection_id: int, payload: dict[str, Any], docs: list[int], auto: bool) -> None:
        """New documents: the audit starts when all of them are ready and the load itself has succeeded."""
        if not docs:
            return
        with session_scope() as db:
            p = plan_of(db, connection_id)
            before = p.run or {}
            p.run = {"docs": [*before.get("docs", []), *docs], "audit": bool(before.get("audit")) or (auto and p.audit), "from": payload["from"], "to": payload["to"], "hold": True}

    @staticmethod
    def _loaded(connection_id: int, payload: dict[str, Any], *, ok: bool, later: bool, text: str, documents: int = 0) -> None:
        """A load has ended: remember its result and decide when to come again."""
        with session_scope() as db:
            if not db.get(Connection, connection_id):
                return
            p = plan_of(db, connection_id)
            p.last = {"at": utcnow().isoformat(), "ok": ok, "text": text, "auto": bool(payload.get("auto")), "documents": documents}
            p.attempts = 0 if ok and not later else p.attempts + 1
            again = later and bool(p.every) and p.attempts <= ATTEMPTS
            if again and p.every != "hour":
                soon = utcnow() + timedelta(hours=1)
                p.next_at = min(p.next_at or soon, soon)
            if p.run:  # half of the data must not look like the whole: the audit waits for the repeated load
                p.run = {**p.run, "hold": again or not ok}

    def tick(self) -> None:
        """Called every few seconds: starts the loads that are due and the audits whose documents are ready."""
        with session_scope() as db:
            plans = list(db.scalars(select(Plan)))
        for p in plans:
            try:
                if p.run and not p.run.get("hold"):
                    self._settle(p.connection_id)
                if p.every and p.next_at and p.next_at <= utcnow():
                    self._launch(p.connection_id)
            except Exception:  # noqa: BLE001 - one connection must not stop the others
                log.exception("automatic work failed", extra={"ctx": {"connection": p.connection_id}})

    def _launch(self, connection_id: int) -> None:
        today = date.today()
        with session_scope() as db:
            p = plan_of(db, connection_id)
            if db.get(Connection, connection_id).status == "sync":
                return
            p.next_at = next_time(p)
            start = window(p.months, today)
        self.queue.enqueue("sync", connection_id, **{"from": start.isoformat(), "to": today.isoformat(), "datasets": [], "auto": True})

    def _settle(self, connection_id: int) -> None:
        with session_scope() as db:
            p, c = plan_of(db, connection_id), db.get(Connection, connection_id)
            if db.scalar(select(Document.id).where(Document.id.in_(p.run["docs"]), Document.status.in_(BUSY)).limit(1)):
                return
            self._supersede(db, connection_id)
            run, biz, name, use_ai = dict(p.run), c.business_id, c.name, p.use_ai
        aid, note = None, ""
        if run.get("audit") and self.start_audit:
            try:
                aid = self.start_audit(biz, "Автоматически", title=f"Автоаудит от {date.today():%d.%m.%Y}", period_from=date.fromisoformat(run["from"]), period_to=date.fromisoformat(run["to"]), use_ai=use_ai)
            except ValueError as e:
                if "уже идёт" in str(e):
                    return  # the next look comes in a few seconds
                note = str(e)
        with session_scope() as db:
            p = plan_of(db, connection_id)
            p.run, p.last = {}, {**(p.last or {}), **({"audit_id": aid} if aid else {}), **({"note": note} if note else {})}
        if aid:
            emit("sync.audit", f"{name}: данные обновлены, аудит запущен автоматически", business_id=biz, audit_id=aid, level="success")
        else:
            emit("sync.ready", f"{name}: документы обработаны" + (f". Аудит не запущен: {note}" if note else ""), business_id=biz, store=bool(note), level="warning" if note else "info")

    def _save(self, c: Connection, p: Pull, month: date) -> tuple[int, int | None]:
        """(records, document); (0, None) when nothing has changed."""
        if not p.records:
            return 0, None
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
                    return 0, None  # nothing has changed since the last load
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
        return len(p.records), doc


def schedule(queue: JobQueue, connection_id: int, start: date, end: date, datasets: list[str]) -> None:
    queue.enqueue("sync", connection_id, **{"from": start.isoformat(), "to": end.isoformat(), "datasets": datasets})


def schedule_probe(queue: JobQueue, connection_id: int) -> None:
    """In the same line as loads: two sessions at once would take two licences."""
    queue.enqueue("sync", connection_id, probe=True)
