"""Normalized market-data records shared by every provider adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from astra.db.models import AssetClass

TIMEFRAMES: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "4h": timedelta(hours=4),
    "1d": timedelta(days=1),
}


def check_timeframe(tf: str) -> str:
    if tf not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe {tf!r}; use one of {list(TIMEFRAMES)}")
    return tf


@dataclass(frozen=True)
class NormalizedCandle:
    provider: str
    symbol: str  # canonical, e.g. BTC/USDT, EUR/USD, AAPL
    timeframe: str
    open_time: datetime  # aware UTC
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None  # None when the provider gives no volume (e.g. spot FX)
    is_closed: bool
    source: str  # provider + endpoint


@dataclass(frozen=True)
class NormalizedQuote:
    provider: str
    symbol: str
    bid: Decimal | None
    ask: Decimal | None
    last: Decimal | None
    ts: datetime  # exchange timestamp if given, else receive time (see ts_source)
    ts_source: str  # "exchange" | "received"
    source: str


@dataclass(frozen=True)
class MacroObservation:
    provider: str
    series_id: str
    date: datetime
    value: Decimal | None  # None = provider reported a missing value
    source: str


@dataclass(frozen=True)
class InstrumentSpec:
    symbol: str
    provider_symbol: str
    asset_class: AssetClass
    base: str | None = None
    quote: str | None = None


@dataclass
class ValidationReport:
    accepted: int = 0
    rejected: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"accepted": self.accepted, "rejected": self.rejected, "warnings": self.warnings}
