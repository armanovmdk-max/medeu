"""Risk Engine API. There is deliberately NO endpoint that changes risk
limits: they are read from .env at startup and frozen."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from astra.core.config import get_risk_limits, get_settings
from astra.risk import kill_switch, service
from astra.risk.engine import Proposal

router = APIRouter(prefix="/api/risk", tags=["risk"])


@router.get("/status")
async def status() -> dict:
    return await asyncio.to_thread(service.status, get_settings(), get_risk_limits())


class KillSwitchRequest(BaseModel):
    action: Literal["activate", "deactivate"]
    reason: str = Field(min_length=3, max_length=500)
    confirm: str | None = None


@router.post("/kill-switch")
async def set_kill_switch(body: KillSwitchRequest) -> dict:
    if body.action == "activate":
        return await asyncio.to_thread(kill_switch.activate, body.reason, "user")
    try:
        return await asyncio.to_thread(kill_switch.deactivate, body.reason, "user", body.confirm or "")
    except kill_switch.KillSwitchError as e:
        raise HTTPException(403, str(e)) from None


class CheckRequest(BaseModel):
    provider: str
    symbol: str
    asset_class: Literal["crypto", "forex", "stock", "etf", "commodity"] = "crypto"
    direction: Literal["long", "short"]
    entry: float = Field(gt=0)
    stop_loss: float | None = Field(None, gt=0)
    take_profit: float | None = Field(None, gt=0)
    timeframe: str = "1h"


@router.post("/check")
async def what_if(body: CheckRequest) -> dict:
    """What-if evaluation. Nothing is stored and the result cannot be used
    to place an order: approvals only come from the Risk Manager path."""
    p = Proposal(body.provider, body.symbol.upper(), body.asset_class, body.direction, body.entry,
                 body.stop_loss, body.take_profit, body.timeframe)
    return await asyncio.to_thread(service.assess, p, get_settings(), get_risk_limits(), "user", False)


@router.get("/decisions")
def decisions(limit: int = Query(50, ge=1, le=500), approved: bool | None = None) -> list[dict]:
    return service.decisions(limit, approved)


@router.get("/decisions/{decision_id}")
def decision(decision_id: int) -> dict:
    d = service.get_decision(decision_id)
    if d is None:
        raise HTTPException(404, "decision not found")
    return d


@router.get("/events")
def events(limit: int = Query(100, ge=1, le=1000)) -> list[dict]:
    return service.events(limit)
