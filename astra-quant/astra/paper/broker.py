"""Paper broker.

Entries: only from an approved Risk Engine decision, filled on a FRESH real
quote: buys at the ask, sells at the bid, plus slippage. If the fill has
drifted too far from the approved entry (more than a quarter of the stop
distance), the order is not placed, because the real risk would exceed what
was approved.

Exits: reduce-only orders. Stops fill as market orders (with slippage, and at
the bar's open if the price gapped through the stop). Targets fill as limit
orders at the target, or better if the price gapped through it. When one bar
touches both stop and target, the stop is assumed first (conservative).

Fees are charged on both sides with the same per-asset-class commission as
the backtester. Every order, fill and P&L is stored and audited.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from astra.core.costs import COSTS, SLIPPAGE_BPS
from astra.core.clock import utc_now
from astra.core.safety import assert_paper_mode
from astra.data.schemas import TIMEFRAMES
from astra.db.models import (Candle, Direction, Instrument, Order, OrderStatus, Position, PositionStatus, Quote,
                             RiskDecision, RiskEvent, Side, Signal, Trade)
from astra.db.session import session_scope
from astra.services.audit import audit

MAX_DRIFT_OF_STOP = 0.25  # fill may differ from approved entry by at most 25% of the stop distance
QUOTE_MAX_AGE = timedelta(seconds=120)


class ExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Tick:
    bid: float | None
    ask: float | None
    last: float | None
    ts: datetime
    source: str

    def buy(self) -> float | None:
        return self.ask or self.last

    def sell(self) -> float | None:
        return self.bid or self.last

    @classmethod
    def from_quote(cls, q: dict[str, Any]) -> Tick:
        f = lambda v: float(v) if v not in (None, "") else None  # noqa: E731
        ts = q["ts"] if isinstance(q["ts"], datetime) else datetime.fromisoformat(q["ts"])
        return cls(f(q.get("bid")), f(q.get("ask")), f(q.get("last")), ts, q.get("source", "quote"))


def _f(x: Decimal | None) -> float | None:
    return float(x) if x is not None else None


def _q(x: float) -> Decimal:
    return Decimal(str(round(x, 10)))


def slip(price: float, asset_class: str, side: Side) -> float:
    bps = SLIPPAGE_BPS.get(asset_class, 2.0) / 10_000
    return price * (1 + bps) if side == Side.buy else price * (1 - bps)


def fee_for(notional: float, asset_class: str) -> float:
    return abs(notional) * COSTS.get(asset_class, COSTS["crypto"])["commission"]


def stored_tick(instrument_id: int, max_age: timedelta = QUOTE_MAX_AGE) -> Tick | None:
    """Newest stored quote, if fresh enough to trade on."""
    with session_scope() as s:
        q = s.scalars(select(Quote).where(Quote.instrument_id == instrument_id)
                      .order_by(Quote.ts.desc()).limit(1)).first()
        if q is None or utc_now() - q.ts > max_age:
            return None
        return Tick(_f(q.bid), _f(q.ask), _f(q.last), q.ts, q.source)


async def fresh_tick(market, provider: str, symbol: str) -> Tick:
    """Live quote from the provider (stored as a side effect), falling back to
    a stored quote younger than QUOTE_MAX_AGE. Never a candle close."""
    if market is not None:
        try:
            return Tick.from_quote(await market.quote(provider, symbol))
        except Exception as e:  # noqa: BLE001 - fall back to a stored quote
            err = f"{type(e).__name__}: {e}"
    else:
        err = "no market data service"
    import asyncio

    def _inst() -> int | None:
        with session_scope() as s:
            return s.scalar(select(Instrument.id).where(Instrument.provider == provider,
                                                        Instrument.symbol == symbol.upper()))
    iid = await asyncio.to_thread(_inst)
    t = await asyncio.to_thread(stored_tick, iid) if iid else None
    if t is None:
        raise ExecutionError(f"no fresh price for {provider}:{symbol} ({err}); paper fills need a live quote")
    return t


# ----------------------------------------------------------------- entries
def open_from_decision(decision_id: int, tick: Tick, actor: str) -> dict[str, Any]:
    """Fill an approved decision. Raises ExecutionError (decision left unused)
    or RiskViolation (from the order guard)."""
    assert_paper_mode()
    now = utc_now()
    with session_scope() as s:
        d = s.get(RiskDecision, decision_id)
        if d is None:
            raise ExecutionError(f"risk decision {decision_id} not found")
        if not d.approved or d.consumed_at is not None or d.expires_at <= now:
            raise ExecutionError(f"risk decision {decision_id} is not usable "
                                 f"(approved={d.approved}, used={d.consumed_at is not None}, "
                                 f"expired={d.expires_at <= now})")
        if now - tick.ts > QUOTE_MAX_AGE:
            raise ExecutionError(f"quote is {(now - tick.ts).total_seconds():.0f}s old")
        long_ = d.direction == Direction.long
        side = Side.buy if long_ else Side.sell
        raw = tick.buy() if long_ else tick.sell()
        if not raw or raw <= 0:
            raise ExecutionError("quote has no usable price for this side")
        fill = slip(raw, d.asset_class, side)
        entry, stop = float(d.entry), float(d.stop_loss)
        dist = abs(entry - stop)
        sign = 1 if long_ else -1
        why = None
        if (fill - stop) * sign <= 0:
            why = f"price {fill:.10g} is already beyond the stop {stop}"
        elif abs(fill - entry) > MAX_DRIFT_OF_STOP * dist:
            why = (f"fill {fill:.10g} drifted {abs(fill - entry) / dist * 100:.1f}% of the stop distance from "
                   f"approved entry {entry} (max {MAX_DRIFT_OF_STOP * 100:.0f}%)")
        if why:
            event = RiskEvent(rule="execution_drift", severity="warning", blocked=True,
                              message=f"{d.provider}:{d.symbol}: not executed: {why}",
                              details={"decision_id": d.id, "quote": tick.__dict__ | {"ts": tick.ts.isoformat()}})
        else:
            event = None
    if event is not None:  # stored in its own transaction: the refusal itself must be recorded
        with session_scope() as s:
            s.add(event)
        raise ExecutionError(why)
    with session_scope() as s:
        d = s.get(RiskDecision, decision_id)
        qty = float(d.quantity)
        fee = fee_for(qty * fill, d.asset_class)
        o = Order(signal_id=d.signal_id, instrument_id=d.instrument_id, side=side, order_type="market",
                  quantity=d.quantity, stop_loss=d.stop_loss, take_profit=d.take_profit,
                  risk_decision_id=d.id, reduce_only=False, reason="entry")
        s.add(o)
        s.flush()  # <- order guard runs here
        o.status, o.fill_price, o.filled_at = OrderStatus.filled, _q(fill), now
        pos = Position(instrument_id=d.instrument_id, direction=d.direction, quantity=d.quantity,
                       avg_entry_price=_q(fill), stop_loss=d.stop_loss, take_profit=d.take_profit,
                       signal_id=d.signal_id, risk_decision_id=d.id, timeframe=d.timeframe or "1h",
                       initial_risk=_q(abs(fill - stop) * qty), entry_fee=_q(fee), opened_at=now,
                       last_checked_at=now)
        s.add(pos)
        s.flush()
        s.add(Trade(order_id=o.id, position_id=pos.id, instrument_id=d.instrument_id, side=side,
                    quantity=d.quantity, price=_q(fill), fee=_q(fee), realized_pnl=Decimal(0),
                    price_source=f"{tick.source} {'ask' if long_ else 'bid'}+slip", executed_at=now))
        if d.signal_id:
            sig = s.get(Signal, d.signal_id)
            if sig is not None:
                sig.status = "executed"
        out = {"position_id": pos.id, "order_id": o.id, "decision_id": d.id, "symbol": d.symbol,
               "provider": d.provider, "direction": d.direction.value, "quantity": qty, "fill": round(fill, 10),
               "quote": raw, "fee": round(fee, 6), "stop_loss": stop, "take_profit": _f(d.take_profit),
               "initial_risk": round(abs(fill - stop) * qty, 2)}
    audit("paper_order_filled", actor=actor, entity="position", entity_id=out["position_id"], details=out)
    return out


# ------------------------------------------------------------------- exits
def close_position(position_id: int, price: float, reason: str, source: str, actor: str,
                   when: datetime | None = None) -> dict[str, Any]:
    assert_paper_mode()
    now = when or utc_now()
    with session_scope() as s:
        pos = s.get(Position, position_id)
        if pos is None or pos.status != PositionStatus.open:
            raise ExecutionError(f"position {position_id} is not open")
        inst = s.get(Instrument, pos.instrument_id)
        long_ = pos.direction == Direction.long
        side = Side.sell if long_ else Side.buy
        qty, entry = float(pos.quantity), float(pos.avg_entry_price)
        fee = fee_for(qty * price, inst.asset_class.value)
        gross = (price - entry) * qty * (1 if long_ else -1)
        o = Order(signal_id=pos.signal_id, instrument_id=pos.instrument_id, side=side, order_type="market"
                  if reason != "take_profit" else "limit", quantity=pos.quantity, reduce_only=True, reason=reason,
                  status=OrderStatus.filled, fill_price=_q(price), filled_at=now)
        s.add(o)
        s.flush()
        s.add(Trade(order_id=o.id, position_id=pos.id, instrument_id=pos.instrument_id, side=side,
                    quantity=pos.quantity, price=_q(price), fee=_q(fee), realized_pnl=_q(gross),
                    price_source=source, executed_at=now))
        net = gross - float(pos.entry_fee or 0) - fee
        pos.status, pos.closed_at, pos.exit_price, pos.exit_reason = PositionStatus.closed, now, _q(price), reason
        pos.realized_pnl = _q(net)
        r = net / float(pos.initial_risk) if pos.initial_risk else None
        if pos.signal_id:
            sig = s.get(Signal, pos.signal_id)
            if sig is not None:
                sig.status = "closed"
        out = {"position_id": pos.id, "order_id": o.id, "symbol": inst.symbol, "provider": inst.provider,
               "direction": pos.direction.value, "quantity": qty, "entry": entry, "exit": round(price, 10),
               "reason": reason, "gross_pnl": round(gross, 2), "fees": round(float(pos.entry_fee or 0) + fee, 2),
               "net_pnl": round(net, 2), "r_multiple": round(r, 3) if r is not None else None, "source": source}
    audit("paper_position_closed", actor=actor, entity="position", entity_id=position_id,
          level="info" if net >= 0 else "warning", details=out)
    return out


def exit_check(pos: Position, asset_class: str, bars: list[Candle], tick: Tick | None
               ) -> tuple[float, str, str, datetime] | None:
    """Decide whether stop or target was hit. Pure given its inputs.
    Returns (price, reason, source, when) or None."""
    long_ = pos.direction == Direction.long
    stop, tp = float(pos.stop_loss), _f(pos.take_profit)
    exit_side = Side.sell if long_ else Side.buy
    for b in bars:  # closed bars after entry, oldest first
        o, h, low = float(b.open), float(b.high), float(b.low)
        when = b.open_time + TIMEFRAMES.get(b.timeframe, timedelta(0))
        src = f"candle:{b.timeframe}:{b.open_time.isoformat()}"
        stop_hit = low <= stop if long_ else h >= stop
        tp_hit = tp is not None and (h >= tp if long_ else low <= tp)
        if stop_hit:  # stop first when both touched (conservative); gap -> open
            px = min(o, stop) if long_ else max(o, stop)
            return slip(px, asset_class, exit_side), "stop_loss", src + " stop", when
        if tp_hit:
            px = max(o, tp) if long_ else min(o, tp)
            return px, "take_profit", src + " target", when
    if tick is not None:
        px = tick.sell() if long_ else tick.buy()
        if px:
            if (px <= stop) if long_ else (px >= stop):
                return slip(px, asset_class, exit_side), "stop_loss", f"{tick.source} quote", tick.ts
            if tp is not None and ((px >= tp) if long_ else (px <= tp)):
                return px, "take_profit", f"{tick.source} quote", tick.ts
    return None


def manage_position(position_id: int, tick: Tick | None, actor: str) -> dict[str, Any] | None:
    """Check one open position against stored bars since the last check and
    the given live tick; close it if its stop or target was hit."""
    with session_scope() as s:
        pos = s.get(Position, position_id)
        if pos is None or pos.status != PositionStatus.open:
            return None
        inst = s.get(Instrument, pos.instrument_id)
        tf = pos.timeframe or "1h"
        step = TIMEFRAMES.get(tf, timedelta(hours=1))
        since = pos.last_checked_at or pos.opened_at
        # bars that OPENED after entry (the entry bar's earlier part predates the position)
        # Closed bars that opened after entry and were not checked before (stored
        # candles are always closed). The entry bar's remainder is covered by ticks.
        bars = s.scalars(select(Candle).where(Candle.instrument_id == pos.instrument_id, Candle.timeframe == tf,
                                              Candle.open_time >= pos.opened_at, Candle.open_time > since - step)
                         .order_by(Candle.open_time)).all()
        hit = exit_check(pos, inst.asset_class.value, bars, tick)
        newest = max([b.open_time + step for b in bars], default=since)
        if hit is None:
            pos.last_checked_at = max(since, newest)
            return None
    price, reason, source, when = hit
    return close_position(position_id, price, reason, source, actor, when=min(when, utc_now()))


def open_positions() -> list[tuple[int, str, str, str]]:
    with session_scope() as s:
        rows = s.execute(select(Position.id, Instrument.provider, Instrument.symbol, Position.timeframe)
                         .join(Instrument, Position.instrument_id == Instrument.id)
                         .where(Position.status == PositionStatus.open)).all()
        return [(r[0], r[1], r[2], r[3] or "1h") for r in rows]
