"""Market-data service: fetches through adapters, validates, stores with
source tracking, and records provider health. Each call is isolated: one
provider failing never affects the others."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from astra.core.logging import get_logger
from astra.data.base import ProviderAdapter
from astra.data.http import ProviderError
from astra.data.providers.binance import BinanceAdapter
from astra.data.providers.fred import FredAdapter
from astra.data.schemas import InstrumentSpec, NormalizedCandle, NormalizedQuote, check_timeframe
from astra.data.validation import validate_candles, validate_quote
from astra.db.models import Candle, Instrument, MacroObservation, ProviderHealth, Quote
from astra.db.session import session_scope
from astra.services.audit import audit

log = get_logger("data.service")


class UnknownProvider(KeyError):
    pass


def _upsert_instrument(s, provider: str, spec: InstrumentSpec) -> Instrument:
    inst = s.scalars(select(Instrument).where(Instrument.symbol == spec.symbol,
                                              Instrument.provider == provider)).first()
    if inst is None:
        inst = Instrument(symbol=spec.symbol, provider_symbol=spec.provider_symbol, provider=provider,
                          asset_class=spec.asset_class, base=spec.base, quote=spec.quote)
        s.add(inst)
        s.flush()
    return inst


def _store_candles(provider: str, spec: InstrumentSpec, timeframe: str,
                   candles: list[NormalizedCandle]) -> tuple[int, int]:
    """Insert new candles; existing ones are left untouched. Returns (inserted, existing)."""
    if not candles:
        return 0, 0
    with session_scope() as s:
        inst = _upsert_instrument(s, provider, spec)
        existing = set(s.scalars(select(Candle.open_time).where(
            Candle.instrument_id == inst.id, Candle.timeframe == timeframe,
            Candle.open_time >= candles[0].open_time, Candle.open_time <= candles[-1].open_time)).all())
        new = [c for c in candles if c.open_time not in existing]
        s.add_all(Candle(instrument_id=inst.id, timeframe=timeframe, open_time=c.open_time,
                         open=c.open, high=c.high, low=c.low, close=c.close,
                         volume=c.volume if c.volume is not None else Decimal(0), source=c.source)
                  for c in new)
        return len(new), len(candles) - len(new)


def _store_quote(provider: str, spec: InstrumentSpec, q: NormalizedQuote) -> int:
    with session_scope() as s:
        inst = _upsert_instrument(s, provider, spec)
        row = Quote(instrument_id=inst.id, bid=q.bid, ask=q.ask, last=q.last, ts=q.ts,
                    source=f"{q.source}#{q.ts_source}")
        s.add(row)
        s.flush()
        return row.id


def _store_health(rows: list[dict]) -> None:
    with session_scope() as s:
        for r in rows:
            s.add(ProviderHealth(provider=r["provider"], endpoint=r["endpoint"], status=r["status"],
                                 http_status=r["http_status"], latency_ms=r["latency_ms"],
                                 error=r["error"]))


def _num(v: Decimal | None) -> str | None:
    return None if v is None else str(v)


class MarketDataService:
    def __init__(self, adapters: dict[str, ProviderAdapter]):
        self.adapters = adapters

    def get(self, provider: str) -> ProviderAdapter:
        try:
            return self.adapters[provider]
        except KeyError:
            raise UnknownProvider(provider) from None

    async def aclose(self) -> None:
        await asyncio.gather(*(a.aclose() for a in self.adapters.values()), return_exceptions=True)

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for a in self.adapters.values():
            stats = a.http.stats.__dict__.copy() if a.http else None
            if a.http:
                stats["cache_hits"], stats["cache_misses"] = a.http.cache.hits, a.http.cache.misses
            ws = getattr(a, "ws_state", None)
            out.append({"provider": a.name, "configured": a.configured, "requires_key": a.requires_key,
                        "asset_classes": [c.value for c in a.asset_classes],
                        "websocket": a.supports_websocket, "http": stats,
                        "ws": ws.__dict__.copy() if ws else None})
        return out

    async def health(self, provider: str | None = None) -> list[dict]:
        targets = [self.get(provider)] if provider else list(self.adapters.values())
        results = [r.as_dict() for r in await asyncio.gather(*(a.health_check() for a in targets))]
        await asyncio.to_thread(_store_health, results)
        for r in results:
            if r["status"] in ("down", "degraded"):
                audit("provider_unhealthy", entity="provider", entity_id=r["provider"],
                      level="warning", details={"status": r["status"], "error": r["error"]})
        return results

    async def ingest_candles(self, provider: str, symbol: str, timeframe: str,
                             limit: int = 200) -> dict[str, Any]:
        check_timeframe(timeframe)
        a = self.get(provider)
        spec = a.instrument(symbol)
        raw = await a.fetch_candles(symbol, timeframe, limit)
        good, report = validate_candles(raw, closed_only=True, check_alignment=a.aligned_candles)
        inserted, existing = await asyncio.to_thread(_store_candles, provider, spec, timeframe, good)
        result = {"provider": provider, "symbol": spec.symbol, "timeframe": timeframe,
                  "received": len(raw), "inserted": inserted, "already_stored": existing,
                  "validation": report.as_dict(),
                  "first": good[0].open_time.isoformat() if good else None,
                  "last": good[-1].open_time.isoformat() if good else None,
                  "source": good[0].source if good else None}
        audit("candles_ingested", entity="instrument", entity_id=f"{provider}:{spec.symbol}",
              details={k: v for k, v in result.items() if k != "validation"}
              | {"rejected": len(report.rejected), "warnings": report.warnings})
        return result

    # Deepest history one request can return, for providers without paging here.
    SINGLE_REQUEST_MAX = {"kraken": 720, "twelvedata": 5000, "alpaca": 10000}

    async def backfill(self, provider: str, symbol: str, timeframe: str, bars: int) -> dict[str, Any]:
        """Load up to `bars` historical candles. Binance is paged backwards
        1000 bars at a time; other providers return what one request allows."""
        check_timeframe(timeframe)
        a = self.get(provider)
        spec = a.instrument(symbol)
        if provider != "binance":
            cap = self.SINGLE_REQUEST_MAX.get(provider, 1000)
            r = await self.ingest_candles(provider, symbol, timeframe, min(bars, cap))
            r["note"] = (f"{provider}: one request returns at most {cap} bars" if bars > cap else None)
            return r
        assert isinstance(a, BinanceAdapter)
        total_received = inserted = existing = pages = 0
        rejected: list = []
        end_ms: int | None = None
        earliest = None
        while total_received < bars:
            page = await a.fetch_candles(symbol, timeframe, min(1000, bars - total_received), end_ms)
            pages += 1
            if not page:
                break
            good, report = validate_candles(page, closed_only=True)
            ins, ex = await asyncio.to_thread(_store_candles, provider, spec, timeframe, good)
            total_received += len(page)
            inserted, existing = inserted + ins, existing + ex
            rejected.extend(report.rejected)
            earliest = page[0].open_time
            end_ms = int(earliest.timestamp() * 1000) - 1
            if len(page) < 1000 and total_received < bars:
                break  # reached the start of the listing
        result = {"provider": provider, "symbol": spec.symbol, "timeframe": timeframe, "requested": bars,
                  "received": total_received, "inserted": inserted, "already_stored": existing,
                  "pages": pages, "rejected": len(rejected),
                  "earliest": earliest.isoformat() if earliest else None}
        audit("candles_backfilled", entity="instrument", entity_id=f"{provider}:{spec.symbol}", details=result)
        return result

    async def quote(self, provider: str, symbol: str, persist: bool = True) -> dict[str, Any]:
        a = self.get(provider)
        spec = a.instrument(symbol)
        q = await a.fetch_quote(symbol)
        return await self.accept_quote(provider, spec, q, persist)

    async def accept_quote(self, provider: str, spec: InstrumentSpec, q: NormalizedQuote,
                           persist: bool = True) -> dict[str, Any]:
        errors, warnings = validate_quote(q)
        if errors:
            audit("quote_rejected", entity="instrument", entity_id=f"{provider}:{spec.symbol}",
                  level="warning", details={"errors": errors, "source": q.source})
            raise ProviderError(provider, f"quote rejected: {errors}")
        qid = await asyncio.to_thread(_store_quote, provider, spec, q) if persist else None
        return {"provider": provider, "symbol": spec.symbol, "bid": _num(q.bid), "ask": _num(q.ask),
                "last": _num(q.last), "ts": q.ts.isoformat(), "ts_source": q.ts_source,
                "source": q.source, "warnings": warnings, "stored_id": qid}

    async def ingest_macro(self, series_id: str, limit: int = 100) -> dict[str, Any]:
        a = self.get("fred")
        assert isinstance(a, FredAdapter)
        obs = await a.fetch_series(series_id, limit)

        def store() -> int:
            with session_scope() as s:
                have = set(s.scalars(select(MacroObservation.date).where(
                    MacroObservation.series_id == series_id.upper())).all())
                new = [o for o in obs if o.date not in have]
                s.add_all(MacroObservation(series_id=o.series_id, date=o.date, value=o.value,
                                           source=o.source) for o in new)
                return len(new)

        inserted = await asyncio.to_thread(store)
        audit("macro_ingested", entity="macro", entity_id=series_id.upper(),
              details={"received": len(obs), "inserted": inserted})
        return {"series_id": series_id.upper(), "received": len(obs), "inserted": inserted,
                "missing_values": sum(o.value is None for o in obs),
                "last_date": obs[-1].date.date().isoformat() if obs else None}


# ----- read side (database only, no network) ---------------------------------

def stored_candles(provider: str, symbol: str, timeframe: str, limit: int = 500,
                   start: datetime | None = None, end: datetime | None = None) -> list[dict]:
    """Newest `limit` stored candles (optionally within [start, end]), oldest first."""
    with session_scope() as s:
        inst = s.scalars(select(Instrument).where(Instrument.provider == provider,
                                                  Instrument.symbol == symbol.upper())).first()
        if inst is None:
            return []
        q = select(Candle).where(Candle.instrument_id == inst.id, Candle.timeframe == timeframe)
        if start is not None:
            q = q.where(Candle.open_time >= start)
        if end is not None:
            q = q.where(Candle.open_time <= end)
        rows = s.scalars(q.order_by(Candle.open_time.desc()).limit(limit)).all()
        return [{"time": int(c.open_time.timestamp()), "open": float(c.open), "high": float(c.high),
                 "low": float(c.low), "close": float(c.close), "volume": float(c.volume),
                 "source": c.source, "fetched_at": c.fetched_at.isoformat()} for c in reversed(rows)]


def candles_frame(provider: str, symbol: str, timeframe: str, limit: int | None = None):
    """Stored candles as a float DataFrame (oldest first, UTC index)."""
    import pandas as pd

    with session_scope() as s:
        inst = s.scalar(select(Instrument.id).where(Instrument.provider == provider,
                                                    Instrument.symbol == symbol.upper()))
        if inst is None:
            rows = []
        else:
            q = (select(Candle.open_time, Candle.open, Candle.high, Candle.low, Candle.close, Candle.volume)
                 .where(Candle.instrument_id == inst, Candle.timeframe == timeframe)
                 .order_by(Candle.open_time.desc()))
            rows = s.execute(q.limit(limit) if limit else q).all()
    df = pd.DataFrame(rows[::-1], columns=["time", "open", "high", "low", "close", "volume"])
    if df.empty:
        return df.set_index(pd.DatetimeIndex([], tz="UTC", name="time"))
    df = df.set_index(pd.DatetimeIndex(pd.to_datetime(df.pop("time"), utc=True)))
    return df.astype(float)


def asset_class_of(provider: str, symbol: str) -> str | None:
    with session_scope() as s:
        ac = s.scalar(select(Instrument.asset_class).where(Instrument.provider == provider,
                                                           Instrument.symbol == symbol.upper()))
        return ac.value if ac else None


def stored_instruments() -> list[dict]:
    with session_scope() as s:
        return [{"id": i.id, "symbol": i.symbol, "provider": i.provider, "provider_symbol": i.provider_symbol,
                 "asset_class": i.asset_class.value, "base": i.base, "quote": i.quote}
                for i in s.scalars(select(Instrument).order_by(Instrument.provider, Instrument.symbol))]


def stored_macro(series_id: str, limit: int = 200) -> list[dict]:
    with session_scope() as s:
        rows = s.scalars(select(MacroObservation).where(MacroObservation.series_id == series_id.upper())
                         .order_by(MacroObservation.date.desc()).limit(limit)).all()
        return [{"date": r.date.date().isoformat(), "value": _num(r.value), "source": r.source}
                for r in reversed(rows)]


def latest_health() -> list[dict]:
    with session_scope() as s:
        out = {}
        for r in s.scalars(select(ProviderHealth).order_by(ProviderHealth.id.desc()).limit(200)):
            out.setdefault(r.provider, {"provider": r.provider, "status": r.status, "endpoint": r.endpoint,
                                        "http_status": r.http_status, "latency_ms": r.latency_ms,
                                        "error": r.error, "checked_at": r.checked_at.isoformat()})
        return list(out.values())
