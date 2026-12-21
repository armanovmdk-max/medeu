"""Data validation. Bad records are rejected (never repaired or invented)
and every rejection is reported with a reason."""

from __future__ import annotations

from datetime import datetime, timedelta

from astra.core.clock import utc_now
from astra.data.schemas import TIMEFRAMES, NormalizedCandle, NormalizedQuote, ValidationReport

FUTURE_TOLERANCE = timedelta(minutes=2)


def _candle_errors(c: NormalizedCandle, now: datetime) -> list[str]:
    errs = []
    if c.open_time.tzinfo is None:
        errs.append("naive timestamp")
        return errs
    if c.open_time > now + FUTURE_TOLERANCE:
        errs.append("open_time in the future")
    if min(c.open, c.high, c.low, c.close) <= 0:
        errs.append("non-positive price")
    if c.high < max(c.open, c.close, c.low):
        errs.append("high below open/close/low")
    if c.low > min(c.open, c.close, c.high):
        errs.append("low above open/close/high")
    if c.volume is not None and c.volume < 0:
        errs.append("negative volume")
    return errs


def validate_candles(candles: list[NormalizedCandle], *, closed_only: bool = True,
                     check_alignment: bool = True,
                     now: datetime | None = None) -> tuple[list[NormalizedCandle], ValidationReport]:
    """Return candles sorted by time with invalid, duplicate and (optionally)
    still-forming candles removed, plus a report."""
    now = now or utc_now()
    report = ValidationReport()
    seen: set[datetime] = set()
    good: list[NormalizedCandle] = []
    for c in sorted(candles, key=lambda x: x.open_time):
        errs = _candle_errors(c, now)
        if c.open_time in seen:
            errs.append("duplicate open_time")
        if closed_only and not c.is_closed:
            errs.append("candle not closed yet")
        if errs:
            report.rejected.append({"open_time": c.open_time.isoformat(), "reasons": errs})
            continue
        seen.add(c.open_time)
        good.append(c)

    if good:
        step = TIMEFRAMES[good[0].timeframe]
        if check_alignment and step <= timedelta(hours=4):
            misaligned = [c for c in good if c.open_time.timestamp() % step.total_seconds() != 0]
            if misaligned:
                report.warnings.append(f"{len(misaligned)} candles not aligned to {good[0].timeframe}")
        gaps = sum(1 for a, b in zip(good, good[1:]) if b.open_time - a.open_time > step)
        if gaps:
            report.warnings.append(f"{gaps} gaps in series (market closed or missing data)")
    report.accepted = len(good)
    return good, report


def validate_quote(q: NormalizedQuote, now: datetime | None = None,
                   max_age: timedelta = timedelta(minutes=15)) -> tuple[list[str], list[str]]:
    """Return (errors, warnings). Errors reject the quote; a stale quote is
    only a warning (markets close) but is reported so it is never mistaken
    for a live price."""
    now = now or utc_now()
    errs: list[str] = []
    warns: list[str] = []
    if q.ts.tzinfo is None:
        return ["naive timestamp"], warns
    if q.ts > now + FUTURE_TOLERANCE:
        errs.append("timestamp in the future")
    if now - q.ts > max_age:
        warns.append(f"stale quote ({(now - q.ts).total_seconds():.0f}s old)")
    prices = [p for p in (q.bid, q.ask, q.last) if p is not None]
    if not prices:
        errs.append("no price")
    if any(p <= 0 for p in prices):
        errs.append("non-positive price")
    if q.bid is not None and q.ask is not None and q.bid > q.ask:
        errs.append("crossed book (bid > ask)")
    return errs, warns
