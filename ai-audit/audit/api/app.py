"""Application factory."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from audit import __version__
from audit.api import account, audits, business, documents, phone, system
from audit.api.deps import Out, Services
from audit.core import backup
from audit.core import phone as telephone
from audit.core.config import get_settings
from audit.core.events import bus, emit
from audit.core.logging import get_logger, setup_logging
from audit.core.queue import in_thread
from audit.db import session

log = get_logger("api")
FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; style-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cross-Origin-Opener-Policy": "same-origin", "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
}


class Interface(StaticFiles):
    """File types are fixed here: Windows takes them from the registry, where .js may be plain text."""

    TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".webp": "image/webp", ".png": "image/png", ".webmanifest": "application/manifest+json", ".webm": "video/webm", ".mp4": "video/mp4"}

    def file_response(self, full_path: Any, *args: Any, **kw: Any) -> Response:
        r = super().file_response(full_path, *args, **kw)
        if (t := self.TYPES.get(Path(full_path).suffix)) and "content-type" in r.headers:
            r.headers["content-type"] = t
        return r


async def _backups(hours: int) -> None:
    while True:
        await asyncio.sleep(hours * 3600)
        try:
            r = await asyncio.to_thread(backup.create)
            await asyncio.to_thread(emit, "backup.done", f"Резервная копия создана: {r['name']}")
        except Exception:  # noqa: BLE001 - the next attempt comes on schedule
            log.exception("backup failed")
            await asyncio.to_thread(emit, "backup.error", "Резервная копия не создана. Проверьте место на диске", level="error")


async def _automatic(svc: Services, every: float) -> None:
    """Loads on schedule. What was missed while the computer was off is done right after the start."""
    while True:
        try:
            await in_thread(svc.conn.tick)
        except Exception:  # noqa: BLE001 - the next look comes in a few seconds
            log.exception("schedule failed")
        await asyncio.sleep(every)


def create_app(transport: Any = None, connector_factory: Any = None) -> FastAPI:
    """`transport` and `connector_factory` replace the network in tests."""
    s = get_settings()
    setup_logging(s.data_dir / "logs", s.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        session.init_engine(s.resolved_database_url)
        session.create_schema()
        app.state.stopping = asyncio.Event()
        svc = app.state.services = Services(transport, connector_factory, s.workers)
        bus.bind(asyncio.get_running_loop())
        await svc.queue.start()
        await asyncio.to_thread(svc.orch.recover)
        timers = [asyncio.create_task(_backups(s.backup_hours))] if s.backup_hours else []
        timers += [asyncio.create_task(_automatic(svc, s.auto_seconds))] if s.auto_seconds else []
        if s.local and not s.cookie_secure and (p := await asyncio.to_thread(telephone.saved)).get("on"):
            try:
                await app.state.door.open(p.get("port", 0))
            except OSError:  # the program itself works all the same
                log.exception("door not opened")
        log.info("started", extra={"ctx": {"version": __version__}})
        try:
            yield
        finally:
            app.state.stopping.set()
            await app.state.door.close()
            for t in timers:
                t.cancel()
            await asyncio.gather(*timers, return_exceptions=True)
            await svc.queue.stop()
            await svc.claude.aclose()
            bus.bind(None)

    app = FastAPI(title="AI Audit Command Center", version=__version__, lifespan=lifespan, default_response_class=Out, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.door, app.state.codes = telephone.Door(app), telephone.Codes()

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            # the header cannot be sent by a foreign page without a CORS permission that is never given
            origin = request.headers.get("origin")
            if request.headers.get("x-audit") != "1" or (origin and urlsplit(origin).netloc != request.headers.get("host")):
                return Out({"detail": "Запрос отклонён: он пришёл не со страницы системы"}, 403)
        r = await call_next(request)
        for k, v in HEADERS.items():
            if not (request.scope.get("lan") and k.startswith("Cross-Origin")):  # browsers know this one over HTTPS only and complain
                r.headers.setdefault(k, v)
        if request.url.path.startswith("/api/"):
            r.headers.setdefault("Cache-Control", "no-store")
        else:
            r.headers["Cache-Control"] = "no-cache"
        return r

    @app.exception_handler(Exception)
    async def crash(request: Request, exc: Exception) -> Response:
        log.error("unhandled", exc_info=exc, extra={"ctx": {"path": request.url.path}})
        return Out({"detail": "Внутренняя ошибка. Подробности в журнале data/logs/audit.log"}, 500)

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "app": "ai-audit", "version": __version__}

    for r in (account.router, business.router, documents.router, audits.router, system.router, phone.router):
        app.include_router(r)

    @app.get("/api/{rest:path}")
    def missing(rest: str) -> Response:
        return Out({"detail": "Не найдено"}, 404)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(FRONTEND / "index.html", media_type="text/html")

    app.mount("/", Interface(directory=FRONTEND), name="static")
    return app
