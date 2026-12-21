"""Paper-trading API. Every opening trade goes through the Risk Engine; there
is no endpoint that places an order without a risk decision."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from astra.core.config import get_risk_limits, get_settings
from astra.data.http import ProviderError
from astra.paper import service
from astra.paper.broker import ExecutionError

router = APIRouter(prefix="/api/paper", tags=["paper"])


def _market(request: Request):
    return request.app.state.market_data


async def _call(coro):
    try:
        return await coro
    except ExecutionError as e:
        raise HTTPException(409, str(e)) from None
    except ProviderError as e:
        raise HTTPException(502, str(e)) from None
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e)) from None


@router.get("/portfolio")
async def portfolio(request: Request) -> dict:
    import asyncio

    from astra.risk import service as risk

    st = await asyncio.to_thread(risk.status, get_settings(), get_risk_limits())
    return {"portfolio": st["portfolio"], "kill_switch": st["kill_switch"],
            "positions": await asyncio.to_thread(service.positions, "open"),
            "monitor": request.app.state.paper_monitor.describe(),
            "auto_execute": get_settings().paper_auto_execute}


@router.get("/positions")
def positions(status: str | None = Query("open", pattern="^(open|closed)$"), limit: int = Query(200, ge=1, le=2000)):
    return service.positions(status, limit)


@router.get("/orders")
def orders(limit: int = Query(200, ge=1, le=2000)):
    return service.orders(limit)


@router.get("/trades")
def trades(limit: int = Query(500, ge=1, le=5000)):
    return service.trades(limit)


@router.get("/equity")
def equity(limit: int = Query(5000, ge=2, le=50_000)):
    return service.equity_series(limit)


@router.get("/performance")
def performance():
    return service.performance(get_settings())


@router.post("/orders")
async def manual_order(request: Request, body: service.ManualOrder) -> dict:
    """Paper trade at the live quote, sized and approved by the Risk Engine."""
    return await _call(service.manual_order(_market(request), get_settings(), get_risk_limits(), body))


@router.post("/execute/{decision_id}")
async def execute(request: Request, decision_id: int) -> dict:
    return await _call(service.execute_decision(_market(request), decision_id, "user"))


class CloseRequest(BaseModel):
    reason: str = Field("manual", min_length=3, max_length=200)


@router.post("/positions/{position_id}/close")
async def close(request: Request, position_id: int, body: CloseRequest | None = None) -> dict:
    return await _call(service.close_manual(_market(request), position_id, "manual", "user"))


@router.post("/flatten")
async def flatten(request: Request, body: CloseRequest) -> dict:
    return await _call(service.flatten(_market(request), body.reason, "user"))


@router.post("/monitor/run")
async def monitor_run(request: Request) -> dict:
    return await request.app.state.paper_monitor.run_once()
