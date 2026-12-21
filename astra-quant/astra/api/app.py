"""FastAPI application factory."""

from __future__ import annotations

import logging
import mimetypes
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import astra
from astra.core.config import PROJECT_ROOT, get_risk_limits, get_settings
from astra.core.logging import get_logger, setup_logging
from astra.db.session import create_schema, init_engine
from astra.services import audit

# Windows can map .js to text/plain in the registry; browsers then refuse ES modules.
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/json", ".json")

# The dashboard only talks to this server: no third-party scripts, frames or connections.
_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

log = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    get_risk_limits()  # fail fast on invalid limits
    setup_logging(settings.resolved_log_dir, settings.log_level)
    init_engine(settings.resolved_database_url)
    tables = create_schema()
    from astra.data.registry import build_adapters
    from astra.data.service import MarketDataService
    from astra.data.streams import StreamManager

    app.state.market_data = MarketDataService(build_adapters(settings))
    app.state.streams = StreamManager(app.state.market_data)
    from astra.agents.engine import AgentEngine
    from astra.agents.registry import build_agents
    from astra.ai.provider import build_ai

    from astra.services.lab import LabJobs

    app.state.lab_jobs = LabJobs()
    app.state.ai = build_ai(settings)
    app.state.agents = AgentEngine(build_agents(), settings, get_risk_limits(),
                                   market=app.state.market_data, ai=app.state.ai)
    if settings.agent_cycle_interval_min:
        app.state.agents.start_scheduler(settings.agent_cycle_interval_min)
    from astra.paper.service import PaperMonitor

    app.state.paper_monitor = PaperMonitor(app.state.market_data, settings, get_risk_limits(),
                                           settings.paper_monitor_interval_s)
    app.state.paper_monitor.start()
    audit.audit("system_start", details={"version": astra.__version__, "tables": len(tables),
                                         "trading_mode": settings.trading_mode})
    yield
    app.state.agents.stop_scheduler()
    await app.state.paper_monitor.stop()
    task = getattr(app.state, "cycle_task", None)
    if task and not task.done():
        task.cancel()
    await app.state.lab_jobs.cancel_all()
    await app.state.streams.stop_all()
    await app.state.ai.aclose()
    await app.state.market_data.aclose()
    audit.audit("system_stop")


def create_app() -> FastAPI:
    app = FastAPI(title="ASTRA QUANT", version=astra.__version__, lifespan=lifespan)

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        rid = uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - t0) * 1000
        if request.url.path.startswith("/api"):
            # Dashboard polling issues many reads per minute: successful GETs go to
            # DEBUG so actions (POST), errors and slow calls stay visible at INFO.
            quiet = request.method == "GET" and response.status_code < 400 and ms < 2000
            log.log(logging.DEBUG if quiet else (logging.WARNING if response.status_code >= 500 else logging.INFO),
                    "request", extra={"ctx": {"rid": rid, "method": request.method, "path": request.url.path,
                                              "status": response.status_code, "ms": round(ms, 1)}})
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith(("/docs", "/redoc")):  # Swagger UI loads its assets from a CDN
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] = _CSP
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        # Log the full error server-side; return no internals to the client.
        log.exception("unhandled error", extra={"ctx": {"path": request.url.path}})
        return JSONResponse(status_code=500, content={"error": "internal_error",
                                                      "detail": type(exc).__name__})

    from astra.api.routes import agents, data, insights, lab, paper, risk, system

    app.include_router(system.router)
    app.include_router(data.router)
    app.include_router(agents.router)
    app.include_router(agents.signals_router)
    app.include_router(lab.router)
    app.include_router(risk.router)
    app.include_router(paper.router)
    app.include_router(insights.router)
    app.mount("/", StaticFiles(directory=PROJECT_ROOT / "frontend", html=True), name="frontend")
    return app


app = create_app()
