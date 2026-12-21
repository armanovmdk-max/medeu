from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from astra.agents.engine import AgentEngine
from astra.db.models import AgentRun, Instrument, Signal
from astra.db.session import session_scope

router = APIRouter(prefix="/api/agents", tags=["agents"])
signals_router = APIRouter(prefix="/api/signals", tags=["signals"])


def _engine(request: Request) -> AgentEngine:
    return request.app.state.agents


def _run_dict(r: AgentRun, full: bool) -> dict[str, Any]:
    d = {"id": r.id, "agent_id": r.agent_id, "cycle_id": r.cycle_id, "status": r.status,
         "started_at": r.started_at.isoformat(),
         "finished_at": r.finished_at.isoformat() if r.finished_at else None,
         "inputs_hash": r.inputs_hash, "reason": r.error}
    if full:
        d.update(inputs=r.inputs, outputs=r.outputs, warnings=(r.validation or {}).get("warnings", []),
                 log=r.log)
    return d


@router.get("")
def list_agents(request: Request) -> dict:
    e = _engine(request)
    return {"agents": e.describe(), "busy": e.busy, "current": e.current,
            "scheduler_interval_min": e.scheduler_interval_min}


class CycleRequest(BaseModel):
    wait: bool = False


@router.post("/cycle")
async def run_cycle(request: Request, body: CycleRequest | None = None) -> dict:
    e = _engine(request)
    if e.busy:
        raise HTTPException(409, "a cycle is already running")
    task = asyncio.create_task(e.run_cycle(trigger="api"))
    request.app.state.cycle_task = task
    if body and body.wait:
        return await task
    await asyncio.sleep(0)
    return {"started": True, "current": e.current}


@router.get("/cycles")
def cycles(request: Request) -> list[dict]:
    return list(_engine(request).history)


@router.get("/runs")
def runs(agent_id: str | None = None, cycle_id: str | None = None,
         limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    with session_scope() as s:
        q = select(AgentRun).order_by(AgentRun.id.desc()).limit(limit)
        if agent_id:
            q = q.where(AgentRun.agent_id == agent_id)
        if cycle_id:
            q = q.where(AgentRun.cycle_id == cycle_id)
        return [_run_dict(r, full=False) for r in s.scalars(q)]


@router.get("/runs/{run_id}")
def run_detail(run_id: int) -> dict:
    with session_scope() as s:
        r = s.get(AgentRun, run_id)
        if r is None:
            raise HTTPException(404, "run not found")
        return _run_dict(r, full=True)


class SchedulerRequest(BaseModel):
    interval_min: int = Field(ge=0, le=1440)


@router.post("/scheduler")
async def scheduler(request: Request, body: SchedulerRequest) -> dict:
    e = _engine(request)
    if body.interval_min == 0:
        e.stop_scheduler()
    else:
        e.start_scheduler(body.interval_min)
    return {"scheduler_interval_min": e.scheduler_interval_min}


@router.get("/{agent_id}")
def agent_detail(request: Request, agent_id: str) -> dict:
    e = _engine(request)
    a = e.agents.get(agent_id)
    if a is None:
        raise HTTPException(404, f"unknown agent {agent_id!r}")
    with session_scope() as s:
        last = s.scalars(select(AgentRun).where(AgentRun.agent_id == agent_id)
                         .order_by(AgentRun.id.desc()).limit(1)).first()
        last_run = _run_dict(last, full=True) if last else None
    return {**a.describe(), "log": list(a.log)[-100:], "last_run": last_run}


@signals_router.get("")
def list_signals(status: str | None = None, limit: int = Query(100, ge=1, le=1000)) -> list[dict]:
    with session_scope() as s:
        q = (select(Signal, Instrument).join(Instrument, Signal.instrument_id == Instrument.id)
             .order_by(Signal.id.desc()).limit(limit))
        if status:
            q = q.where(Signal.status == status)
        return [{"id": sg.id, "provider": i.provider, "symbol": i.symbol, "timeframe": sg.timeframe,
                 "direction": sg.direction.value, "confidence": sg.confidence, "entry": str(sg.entry),
                 "stop_loss": str(sg.stop_loss), "take_profit": str(sg.take_profit), "status": sg.status,
                 "rationale": sg.rationale, "inputs_hash": sg.inputs_hash, "created_at": sg.created_at.isoformat()}
                for sg, i in s.execute(q)]
