"""Persistent job queue with parallel workers and retries for temporary errors.

Jobs live in the database, so unfinished work continues after a restart.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, TypeVar

from sqlalchemy import func, select, update

from audit.core.logging import get_logger
from audit.db.models import Job, utcnow
from audit.db.session import session_scope

log = get_logger("queue")
MAX_ATTEMPTS = 4
T = TypeVar("T")


class TemporaryError(RuntimeError):
    """Worth retrying: network, overload, rate limit."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def backoff(attempt: int, retry_after: float | None = None) -> float:
    return max(retry_after or 0, min(120, 2 ** attempt * 2))


async def in_thread(fn: Callable[..., T], *args: Any, **kw: Any) -> T:
    """Like `asyncio.to_thread`, but a cancelled job ends only together with its thread.

    A thread cannot be interrupted. With plain `to_thread` a stopped job would look
    finished while its thread still writes to the database next to a new attempt."""
    work = asyncio.ensure_future(asyncio.to_thread(fn, *args, **kw))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        while not work.done():
            try:
                await asyncio.wait({work})
            except asyncio.CancelledError:
                continue
        if not work.cancelled():
            work.exception()  # the job is cancelled anyway
        raise


Handler = Callable[[int, dict[str, Any]], Awaitable[None]]


class JobQueue:
    def __init__(self, workers: int) -> None:
        self.workers = workers
        self.handlers: dict[str, Handler] = {}
        self.on_failure: Callable[[str, int, str], None] = lambda kind, ref, err: None
        self._tasks: list[asyncio.Task] = []
        self._running: dict[int, asyncio.Task] = {}
        self._busy: set[tuple[str, int]] = set()  # one job at a time for one document, task or connection
        self._wake = asyncio.Event()
        self._claim = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def register(self, kind: str, handler: Handler) -> None:
        self.handlers[kind] = handler

    def enqueue(self, kind: str, ref: int, **payload: Any) -> None:
        """Thread-safe. The same job is not queued twice."""
        with session_scope() as db:
            if db.scalar(select(Job.id).where(Job.kind == kind, Job.ref == ref, Job.status == "queued")):
                return
            db.add(Job(kind=kind, ref=ref, payload=payload))
        if self._loop:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        with session_scope() as db:
            n = db.execute(update(Job).where(Job.status == "running").values(status="queued")).rowcount
        if n:
            log.info("unfinished jobs returned to the queue", extra={"ctx": {"jobs": n}})
        self._tasks = [asyncio.create_task(self._worker(), name=f"worker-{i}") for i in range(self.workers)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks, self._loop = [], None

    def cancel(self, kind: str, ref: int) -> bool:
        """Remove a queued job; a running one is interrupted."""
        hit = False
        with session_scope() as db:
            for j in db.scalars(select(Job).where(Job.kind == kind, Job.ref == ref,
                                                  Job.status.in_(("queued", "running")))):
                task = self._running.get(j.id)
                if task and self._loop:
                    self._loop.call_soon_threadsafe(task.cancel)
                j.status, j.error, j.finished_at = "error", "cancelled", utcnow()
                hit = True
        return hit

    def depth(self) -> dict[str, int]:
        with session_scope() as db:
            rows = db.execute(select(Job.status, func.count()).group_by(Job.status)).all()
        d = dict(rows)
        return {"queued": d.get("queued", 0), "running": d.get("running", 0)}

    async def idle(self, timeout: float = 60) -> None:
        """Wait until nothing is queued or running (used by tests and the CLI)."""
        async def _wait() -> None:
            while any(self.depth().values()):
                await asyncio.sleep(0.02)
        await asyncio.wait_for(_wait(), timeout)

    def _next(self) -> tuple[int, str, int, dict, int] | None:
        with session_scope() as db:
            due = db.scalars(select(Job).where(Job.status == "queued", Job.not_before <= utcnow()).order_by(Job.id).limit(len(self._busy) + 1))
            j = next((x for x in due if (x.kind, x.ref) not in self._busy), None)
            if not j:
                return None
            self._busy.add((j.kind, j.ref))
            j.status = "running"
            j.attempts += 1
            return j.id, j.kind, j.ref, dict(j.payload or {}), j.attempts

    def _finish(self, job_id: int, **values: Any) -> None:
        with session_scope() as db:
            j = db.get(Job, job_id)
            if j and j.status == "running":
                for k, v in values.items():
                    setattr(j, k, v)

    async def _worker(self) -> None:
        while True:
            async with self._claim:
                job = self._next()
            if job is None:
                self._wake.clear()
                try:
                    async with asyncio.timeout(1):  # retries become due without a wake-up; wait_for of Python 3.11 can lose stop()
                        await self._wake.wait()
                except TimeoutError:
                    pass
                continue
            job_id, kind, ref, payload, attempt = job
            handler = self.handlers.get(kind)
            task = asyncio.ensure_future(handler(ref, payload) if handler else self._unknown(kind))
            self._running[job_id] = task
            try:
                await asyncio.shield(task)
                self._finish(job_id, status="done", finished_at=utcnow())
            except asyncio.CancelledError:
                me = asyncio.current_task()
                if task.cancelled() and not (me and me.cancelling()):
                    continue  # this job was cancelled, the worker lives on
                task.cancel()
                await asyncio.wait({task})  # its thread, if any, has written everything
                self._finish(job_id, status="queued")
                raise
            except TemporaryError as e:
                if attempt < MAX_ATTEMPTS:
                    delay = backoff(attempt, e.retry_after)
                    self._finish(job_id, status="queued", error=str(e)[:2000],
                                 not_before=utcnow() + timedelta(seconds=delay))
                    log.warning("temporary error, will retry",
                                extra={"ctx": {"kind": kind, "ref": ref, "attempt": attempt, "in_s": delay}})
                else:
                    self._fail(job_id, kind, ref, str(e))
            except Exception as e:  # noqa: BLE001 - one bad document must not stop the queue
                log.exception("job failed", extra={"ctx": {"kind": kind, "ref": ref}})
                self._fail(job_id, kind, ref, f"{type(e).__name__}: {e}")
            finally:
                self._running.pop(job_id, None)
                self._busy.discard((kind, ref))
                self._wake.set()  # a repeated job may be waiting for this one

    async def _unknown(self, kind: str) -> None:
        raise RuntimeError(f"no handler for job kind {kind}")

    def _fail(self, job_id: int, kind: str, ref: int, err: str) -> None:
        self._finish(job_id, status="error", error=err[:2000], finished_at=utcnow())
        self.on_failure(kind, ref, err)
