"""Trading-calendar conventions used for annualisation and data freshness."""

from __future__ import annotations

from datetime import timedelta

from astra.data.schemas import TIMEFRAMES


def periods_per_year(asset_class: str | None, timeframe: str) -> float:
    """Bars per year: crypto trades 24x7, FX/commodities ~24x5, equities
    6.5 h x 252 days (one bar per day for daily data)."""
    hours = TIMEFRAMES[timeframe].total_seconds() / 3600
    if asset_class == "crypto":
        return 365 * 24 / hours
    if asset_class in ("forex", "commodity"):
        return 260 * 24 / hours
    return 252 if hours >= 24 else 252 * 6.5 / hours


def max_staleness(asset_class: str | None, timeframe: str) -> timedelta:
    """How old the last closed candle may be before data counts as stale.
    Non-crypto markets close at weekends, so they get extra allowance."""
    step = TIMEFRAMES[timeframe]
    base = step * 3
    return base if asset_class == "crypto" else max(base, timedelta(days=4))
