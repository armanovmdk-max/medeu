from __future__ import annotations

import asyncio
from datetime import datetime
from collections.abc import Awaitable
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from astra.data import service as svc
from astra.data.base import NotConfigured
from astra.data.http import ProviderError
from astra.data.service import MarketDataService, UnknownProvider
from astra.data.streams import StreamManager

router = APIRouter(prefix="/api/data", tags=["data"])


def _svc(request: Request) -> MarketDataService:
    return request.app.state.market_data


def _streams(request: Request) -> StreamManager:
    return request.app.state.streams


async def _call(coro: Awaitable[Any]) -> Any:
    """Map data-layer errors to clear HTTP responses."""
    try:
        return await coro
    except UnknownProvider as e:
        raise HTTPException(404, f"unknown provider {e.args[0]!r}") from None
    except NotConfigured as e:
        raise HTTPException(409, str(e)) from None
    except ProviderError as e:
        raise HTTPException(502, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@router.get("/providers")
def providers(request: Request) -> dict:
    return {"providers": _svc(request).describe(), "last_health": svc.latest_health()}


@router.post("/providers/health")
async def run_health(request: Request, provider: str | None = None) -> list[dict]:
    return await _call(_svc(request).health(provider))


class IngestRequest(BaseModel):
    provider: str
    symbol: str
    timeframe: str = "1h"
    limit: int = Field(200, ge=1, le=1000)


@router.post("/candles/ingest")
async def ingest(request: Request, body: IngestRequest) -> dict:
    return await _call(_svc(request).ingest_candles(body.provider, body.symbol, body.timeframe, body.limit))


class BackfillRequest(BaseModel):
    provider: str
    symbol: str
    timeframe: str = "1h"
    bars: int = Field(5000, ge=1, le=50_000)


@router.post("/candles/backfill")
async def backfill(request: Request, body: BackfillRequest) -> dict:
    return await _call(_svc(request).backfill(body.provider, body.symbol, body.timeframe, body.bars))


@router.get("/candles")
def candles(provider: str, symbol: str, timeframe: str = "1h",
            limit: int = Query(500, ge=1, le=50_000), start: datetime | None = None,
            end: datetime | None = None) -> dict:
    rows = svc.stored_candles(provider, symbol, timeframe, limit, start, end)
    return {"provider": provider, "symbol": symbol.upper(), "timeframe": timeframe,
            "count": len(rows), "candles": rows}


@router.get("/quote")
async def quote(request: Request, provider: str, symbol: str) -> dict:
    return await _call(_svc(request).quote(provider, symbol))


@router.get("/instruments")
def instruments() -> list[dict]:
    return svc.stored_instruments()


class MacroRequest(BaseModel):
    series_id: str
    limit: int = Field(100, ge=1, le=5000)


@router.post("/macro/ingest")
async def macro_ingest(request: Request, body: MacroRequest) -> dict:
    return await _call(_svc(request).ingest_macro(body.series_id, body.limit))


@router.get("/macro")
def macro(series_id: str, limit: int = Query(200, ge=1, le=5000)) -> dict:
    return {"series_id": series_id.upper(), "observations": svc.stored_macro(series_id, limit)}


class StreamRequest(BaseModel):
    provider: str
    symbols: list[str] = Field(min_length=1, max_length=50)


@router.post("/streams/start")
async def stream_start(request: Request, body: StreamRequest) -> dict:
    async def go():
        return _streams(request).start(body.provider, body.symbols)
    return await _call(go())


@router.post("/streams/stop")
async def stream_stop(request: Request, provider: str) -> dict:
    return {"stopped": _streams(request).stop(provider)}


@router.get("/streams")
async def stream_status(request: Request) -> dict:
    await asyncio.sleep(0)
    return _streams(request).status()
