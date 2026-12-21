"""Paper-trading orchestration: execute approved decisions, manual orders
(always through the Risk Engine), position management, flatten, monitor
loop and read models for the API."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field
from sqlalchemy import select

from astra.analytics import performance as perf
from astra.core.clock import utc_now
from astra.core.config import RiskLimits, Settings
from astra.core.logging import get_logger
from astra.data.service import asset_class_of
from astra.db.models import (Instrument, Order, PortfolioSnapshot, Position, PositionStatus, RiskDecision, Signal,
                             Strategy, Trade)
from astra.db.session import session_scope
from astra.paper import broker
from astra.paper.broker import ExecutionError, Tick
from astra.risk import service as risk
from astra.risk.engine import Proposal
from astra.risk.guard import RiskViolation
from astra.services.audit import audit

log = get_logger("paper")


def _decision_target(decision_id: int) -> tuple[str, str]:
    with session_scope() as s:
        d = s.get(RiskDecision, decision_id)
        if d is None:
            raise ExecutionError(f"risk decision {decision_id} not found")
        return d.provider, d.symbol


async def execute_decision(market, decision_id: int, actor: str, tick: Tick | None = None) -> dict[str, Any]:
    provider, symbol = await asyncio.to_thread(_decision_target, decision_id)
    tick = tick or await broker.fresh_tick(market, provider, symbol)
    try:
        return await asyncio.to_thread(broker.open_from_decision, decision_id, tick, actor)
    except RiskViolation as e:
        raise ExecutionError(str(e)) from None


class ManualOrder(BaseModel):
    provider: str
    symbol: str
    direction: Literal["long", "short"]
    stop_loss: float = Field(gt=0)
    take_profit: float | None = Field(None, gt=0)
    timeframe: str = "1h"


async def manual_order(market, settings: Settings, limits: RiskLimits, req: ManualOrder) -> dict[str, Any]:
    """A user's paper trade. Entry = live ask (long) / bid (short). The Risk
    Engine sizes and approves it exactly like an agent's signal."""
    tick = await broker.fresh_tick(market, req.provider, req.symbol)
    entry = tick.buy() if req.direction == "long" else tick.sell()
    if not entry:
        raise ExecutionError("quote has no price for this side")
    ac = await asyncio.to_thread(asset_class_of, req.provider, req.symbol)
    if ac is None and market is not None:
        ac = market.get(req.provider).instrument(req.symbol).asset_class.value
    p = Proposal(req.provider, req.symbol.upper(), ac or "crypto", req.direction, entry, req.stop_loss,
                 req.take_profit, req.timeframe)
    d = await asyncio.to_thread(risk.assess, p, settings, limits, "user")
    out: dict[str, Any] = {"decision": {k: d[k] for k in ("decision_id", "approved", "quantity", "notional",
                                                          "risk_amount", "risk_pct", "reasons", "sizing")},
                           "quote": {"bid": tick.bid, "ask": tick.ask, "ts": tick.ts.isoformat(),
                                     "source": tick.source},
                           "executed": False, "fill": None}
    if d["approved"]:
        try:
            out["fill"] = await execute_decision(market, d["decision_id"], "user", tick)
            out["executed"] = True
        except ExecutionError as e:
            out["error"] = str(e)
    return out


async def close_manual(market, position_id: int, reason: str = "manual", actor: str = "user") -> dict[str, Any]:
    with session_scope() as s:
        row = s.execute(select(Position, Instrument).join(Instrument, Position.instrument_id == Instrument.id)
                        .where(Position.id == position_id)).first()
    if row is None or row[0].status != PositionStatus.open:
        raise ExecutionError(f"position {position_id} is not open")
    pos, inst = row
    tick = await broker.fresh_tick(market, inst.provider, inst.symbol)
    long_ = pos.direction.value == "long"
    raw = tick.sell() if long_ else tick.buy()
    if not raw:
        raise ExecutionError("quote has no price for this side")
    px = broker.slip(raw, inst.asset_class.value, broker.Side.sell if long_ else broker.Side.buy)
    return await asyncio.to_thread(broker.close_position, position_id, px, reason,
                                   f"{tick.source} {'bid' if long_ else 'ask'}+slip", actor)


async def flatten(market, reason: str, actor: str = "user") -> dict[str, Any]:
    closed, errors = [], []
    for pid, _p, _s, _tf in await asyncio.to_thread(broker.open_positions):
        try:
            closed.append(await close_manual(market, pid, "flatten", actor))
        except Exception as e:  # noqa: BLE001 - report per position, keep closing the rest
            errors.append({"position_id": pid, "error": f"{type(e).__name__}: {e}"})
    audit("paper_flatten", actor=actor, level="warning", details={"reason": reason, "closed": len(closed),
                                                                    "errors": errors})
    return {"closed": closed, "errors": errors}


async def manage_all(market, settings: Settings, limits: RiskLimits, actor: str = "paper_monitor",
                     refresh: bool = True) -> dict[str, Any]:
    """Refresh data, close positions whose stop/target was hit, then run the
    risk monitor (snapshot + automatic kill switch on a breach)."""
    closed, notes = [], []
    for pid, provider, symbol, tf in await asyncio.to_thread(broker.open_positions):
        tick = None
        if market is not None and refresh:
            try:
                await market.ingest_candles(provider, symbol, tf, 10)
            except Exception as e:  # noqa: BLE001
                notes.append(f"{provider}:{symbol}: candle refresh failed: {e}")
        try:
            tick = await broker.fresh_tick(market, provider, symbol)
        except ExecutionError as e:
            notes.append(str(e))
        try:
            r = await asyncio.to_thread(broker.manage_position, pid, tick, actor)
            if r:
                closed.append(r)
        except Exception as e:  # noqa: BLE001 - one position must not stop the others
            notes.append(f"position {pid}: {type(e).__name__}: {e}")
            log.exception("manage failed")
    st = await asyncio.to_thread(risk.monitor, settings, limits)
    return {"closed": closed, "notes": notes, "portfolio": st.summary(), "kill_switch": st.kill_switch}


class PaperMonitor:
    """Background loop: manages open positions every `interval_s` seconds."""

    def __init__(self, market, settings: Settings, limits: RiskLimits, interval_s: int):
        self.market, self.settings, self.limits, self.interval_s = market, settings, limits, interval_s
        self.task: asyncio.Task | None = None
        self.last: dict[str, Any] | None = None
        self.last_at: str | None = None
        self.passes = 0

    def start(self) -> None:
        if self.interval_s > 0 and self.task is None:
            self.task = asyncio.create_task(self._loop(), name="paper-monitor")

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def run_once(self) -> dict[str, Any]:
        self.last = await manage_all(self.market, self.settings, self.limits)
        self.last_at, self.passes = utc_now().isoformat(), self.passes + 1
        return self.last

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep monitoring
                log.exception("paper monitor pass failed")
            await asyncio.sleep(self.interval_s)

    def describe(self) -> dict[str, Any]:
        return {"interval_s": self.interval_s, "running": bool(self.task and not self.task.done()),
                "passes": self.passes, "last_at": self.last_at,
                "last": {k: self.last[k] for k in ("closed", "notes")} if self.last else None}


# ------------------------------------------------------------- read models
def _f(x):
    return float(x) if x is not None else None


def positions(status: str | None = "open", limit: int = 200) -> list[dict[str, Any]]:
    from astra.risk.portfolio import _mark

    with session_scope() as s:
        q = (select(Position, Instrument).join(Instrument, Position.instrument_id == Instrument.id)
             .order_by(Position.id.desc()).limit(limit))
        if status:
            q = q.where(Position.status == PositionStatus(status))
        out = []
        for p, i in s.execute(q).all():
            d = {"id": p.id, "provider": i.provider, "symbol": i.symbol, "asset_class": i.asset_class.value,
                 "direction": p.direction.value, "quantity": _f(p.quantity), "entry": _f(p.avg_entry_price),
                 "stop_loss": _f(p.stop_loss), "take_profit": _f(p.take_profit), "status": p.status.value,
                 "timeframe": p.timeframe, "opened_at": p.opened_at.isoformat(),
                 "closed_at": p.closed_at.isoformat() if p.closed_at else None, "exit": _f(p.exit_price),
                 "exit_reason": p.exit_reason, "realized_pnl": _f(p.realized_pnl), "entry_fee": _f(p.entry_fee),
                 "initial_risk": _f(p.initial_risk), "signal_id": p.signal_id, "risk_decision_id": p.risk_decision_id}
            if p.status == PositionStatus.open:
                mark, src, ts = _mark(s, i.id)
                sign = 1 if p.direction.value == "long" else -1
                if mark is not None:
                    u = sign * (mark - d["entry"]) * d["quantity"]
                    d.update(mark=mark, mark_source=src, mark_ts=ts.isoformat() if ts else None,
                             unrealized_pnl=round(u, 2),
                             r_now=round(u / d["initial_risk"], 3) if d["initial_risk"] else None)
            elif d["initial_risk"]:
                d["r_multiple"] = round(d["realized_pnl"] / d["initial_risk"], 3)
            out.append(d)
        return out


def orders(limit: int = 200) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.execute(select(Order, Instrument).join(Instrument, Order.instrument_id == Instrument.id)
                         .order_by(Order.id.desc()).limit(limit)).all()
        return [{"id": o.id, "provider": i.provider, "symbol": i.symbol, "side": o.side.value,
                 "type": o.order_type, "quantity": _f(o.quantity), "status": o.status.value, "reason": o.reason,
                 "reduce_only": o.reduce_only, "fill_price": _f(o.fill_price), "stop_loss": _f(o.stop_loss),
                 "take_profit": _f(o.take_profit), "risk_decision_id": o.risk_decision_id, "signal_id": o.signal_id,
                 "mode": o.mode, "created_at": o.created_at.isoformat(),
                 "filled_at": o.filled_at.isoformat() if o.filled_at else None} for o, i in rows]


def trades(limit: int = 500) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.execute(select(Trade, Instrument).join(Instrument, Trade.instrument_id == Instrument.id)
                         .order_by(Trade.id.desc()).limit(limit)).all()
        return [{"id": t.id, "order_id": t.order_id, "position_id": t.position_id, "provider": i.provider,
                 "symbol": i.symbol, "side": t.side.value, "quantity": _f(t.quantity), "price": _f(t.price),
                 "fee": _f(t.fee), "realized_pnl": _f(t.realized_pnl), "price_source": t.price_source,
                 "mode": t.mode, "executed_at": t.executed_at.isoformat()} for t, i in rows]


def equity_series(limit: int = 5000) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.scalars(select(PortfolioSnapshot).order_by(PortfolioSnapshot.ts.desc()).limit(limit)).all()
        return [{"ts": r.ts.isoformat(), "equity": _f(r.equity), "drawdown_pct": r.drawdown_pct,
                 "open_risk": _f(r.open_risk), "gross_exposure": _f(r.gross_exposure)} for r in reversed(rows)]


def performance(settings: Settings) -> dict[str, Any]:
    """Realised paper results. Nothing here is a backtest: only filled paper trades."""
    with session_scope() as s:
        rows = s.execute(select(Position, Instrument, Strategy.name)
                         .join(Instrument, Position.instrument_id == Instrument.id)
                         .outerjoin(Signal, Position.signal_id == Signal.id)
                         .outerjoin(Strategy, Signal.strategy_id == Strategy.id)
                         .where(Position.status == PositionStatus.closed).order_by(Position.closed_at)).all()
    closed = []
    for p, i, strat in rows:
        notional = float(p.avg_entry_price) * float(p.quantity)
        net = float(p.realized_pnl)
        closed.append({"net": net, "ret_pct": net / notional * 100 if notional else 0.0,
                       "r": net / float(p.initial_risk) if p.initial_risk else float("nan"),
                       "asset_class": i.asset_class.value, "strategy": strat or "manual",
                       "reason": p.exit_reason or "?", "fees": float(p.entry_fee or 0)})
    out: dict[str, Any] = {"closed_trades": len(closed), "starting_equity": settings.paper_starting_equity,
                           "note": "realised paper-trading results on real prices; not live trading"}
    out["trades"] = perf.trade_metrics([c["ret_pct"] for c in closed], [c["net"] for c in closed],
                                       [c["r"] for c in closed])
    out["net_pnl"] = round(sum(c["net"] for c in closed), 2)

    def group(key: str) -> dict[str, Any]:
        g: dict[str, list] = {}
        for c in closed:
            g.setdefault(c[key], []).append(c)
        return {k: {"trades": len(v), "net_pnl": round(sum(x["net"] for x in v), 2),
                    "win_rate_pct": round(sum(x["net"] > 0 for x in v) / len(v) * 100, 2)} for k, v in g.items()}
    out["by_strategy"], out["by_asset_class"], out["by_exit_reason"] = group("strategy"), group("asset_class"), \
        group("reason")
    eq = equity_series()
    if len(eq) >= 2:
        ser = pd.Series([e["equity"] for e in eq], index=pd.to_datetime([e["ts"] for e in eq]))
        daily = ser.resample("1D").last().dropna()
        if len(daily) >= 8:  # ratios only once there is at least a week of daily closes
            m = perf.equity_metrics(daily, 365)
            out["equity_basis"] = f"{len(daily)} daily closes of portfolio snapshots"
        else:
            m = {"total_return_pct": round((ser.iloc[-1] / ser.iloc[0] - 1) * 100, 4),
                 "sharpe": None, "sortino": None}
            out["equity_basis"] = (f"only {len(daily)} day(s) of history: Sharpe/Sortino need >= 8 daily "
                                   "closes and are not reported")
        m["max_drawdown_pct"] = round(min(e["drawdown_pct"] for e in eq), 4)
        out["equity"] = m
    return out
