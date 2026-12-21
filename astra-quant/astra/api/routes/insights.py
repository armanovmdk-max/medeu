from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from astra.core.config import get_risk_limits, get_settings
from astra.services import insights

router = APIRouter(prefix="/api", tags=["insights"])


@router.get("/signals/{signal_id}")
def signal_detail(signal_id: int) -> dict:
    d = insights.signal_detail(signal_id)
    if d is None:
        raise HTTPException(404, "signal not found")
    return d


@router.get("/memory/signals")
def memory_signals(limit: int = Query(100, ge=1, le=1000)) -> list[dict]:
    return insights.memory_signals(limit)


@router.get("/memory/lessons")
def memory_lessons() -> list[dict]:
    return insights.lessons()


@router.get("/memory/briefings")
def memory_briefings(limit: int = Query(30, ge=1, le=500)) -> list[dict]:
    return insights.briefings(limit)


@router.get("/system/logs")
def logs(lines: int = Query(200, ge=1, le=2000), level: str | None = None, contains: str | None = None) -> list:
    return insights.log_tail(get_settings().resolved_log_dir, lines, level, contains)


@router.get("/dashboard/summary")
async def summary(request: Request) -> dict:
    """Everything the Command Center shows, in one call."""
    from astra.data.service import latest_health
    from astra.paper import service as paper
    from astra.risk import service as risk

    st = await asyncio.to_thread(risk.status, get_settings(), get_risk_limits())
    eng = request.app.state.agents
    last = eng.history[0] if eng.history else None
    brief = None if last else (await asyncio.to_thread(insights.briefings, 1) or [None])[0]
    return {
        "portfolio": st["portfolio"], "kill_switch": st["kill_switch"], "utilization_pct": st["utilization_pct"],
        "positions": await asyncio.to_thread(paper.positions, "open"),
        "agents": {"busy": eng.busy, "scheduler_interval_min": eng.scheduler_interval_min,
                   "states": {a["id"]: a["state"] for a in eng.describe()}},
        "last_cycle": last, "last_briefing": brief,
        "providers": await asyncio.to_thread(latest_health),
        "risk_events": await asyncio.to_thread(insights.risk_event_counts),
        "monitor": request.app.state.paper_monitor.describe(),
    }
