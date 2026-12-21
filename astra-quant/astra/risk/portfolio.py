"""Current paper-portfolio state, read from the database.

Accounting (margin-account style): cash = starting equity + realised P&L
- fees; equity = cash + unrealised P&L of open positions marked at the
newest stored price (quote mid/last or candle close, whichever is newer).
The equity peak and the start-of-day equity come from portfolio snapshots,
so the daily-loss and drawdown rules survive restarts.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import func, select

from astra.core.clock import utc_now
from astra.core.config import Settings
from astra.data.service import candles_frame
from astra.db.models import Candle, Instrument, PortfolioSnapshot, Position, PositionStatus, Quote, Trade
from astra.db.session import session_scope
from astra.risk import kill_switch
from astra.risk.engine import OpenPosition, PortfolioState

SNAPSHOT_MIN_INTERVAL = timedelta(minutes=1)


def _mark(s, instrument_id: int) -> tuple[float | None, str, datetime | None]:
    q = s.scalars(select(Quote).where(Quote.instrument_id == instrument_id)
                  .order_by(Quote.ts.desc()).limit(1)).first()
    c = s.scalars(select(Candle).where(Candle.instrument_id == instrument_id)
                  .order_by(Candle.open_time.desc()).limit(1)).first()
    qp = None
    if q is not None:
        if q.bid is not None and q.ask is not None:
            qp = (float(q.bid) + float(q.ask)) / 2
        elif q.last is not None:
            qp = float(q.last)
    if qp is not None and (c is None or q.ts >= c.open_time):
        return qp, f"quote:{q.source}", q.ts
    if c is not None:
        return float(c.close), f"candle:{c.timeframe}:{c.source}", c.open_time
    return None, "none", None


def load_state(settings: Settings) -> PortfolioState:
    now = utc_now()
    warnings: list[str] = []
    with session_scope() as s:
        realized = float(s.scalar(select(func.coalesce(func.sum(Trade.realized_pnl), 0))) or 0)
        fees = float(s.scalar(select(func.coalesce(func.sum(Trade.fee), 0))) or 0)
        positions = []
        rows = s.execute(select(Position, Instrument).join(Instrument, Position.instrument_id == Instrument.id)
                         .where(Position.status == PositionStatus.open)).all()
        for pos, inst in rows:
            mark, src, ts = _mark(s, inst.id)
            if mark is None:
                mark, src = float(pos.avg_entry_price), "entry (no price stored)"
                warnings.append(f"{inst.provider}:{inst.symbol}: no stored price, marked at entry")
            elif ts is not None and now - ts > timedelta(days=2):
                warnings.append(f"{inst.provider}:{inst.symbol}: newest price is from {ts.isoformat()}")
            positions.append(OpenPosition(pos.id, inst.provider, inst.symbol, inst.asset_class.value,
                                          pos.direction.value, float(pos.quantity), float(pos.avg_entry_price),
                                          float(pos.stop_loss), mark, src))
        cash = settings.paper_starting_equity + realized - fees
        equity = cash + sum(p.unrealized for p in positions)
        peak = s.scalar(select(func.max(PortfolioSnapshot.equity)))
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        before = s.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.ts < midnight)
                           .order_by(PortfolioSnapshot.ts.desc()).limit(1)).first()
        today = s.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.ts >= midnight)
                          .order_by(PortfolioSnapshot.ts).limit(1)).first()
        day_start = float((before or today).equity) if (before or today) else equity
    peak_equity = max(settings.paper_starting_equity, float(peak) if peak is not None else 0.0, equity)
    return PortfolioState(equity, cash, peak_equity, day_start, positions, kill_switch.state(), now, warnings,
                          realized - fees)


def record_snapshot(st: PortfolioState, force: bool = False) -> bool:
    """Store a snapshot (at most one per minute unless forced)."""
    with session_scope() as s:
        last = s.scalars(select(PortfolioSnapshot).order_by(PortfolioSnapshot.ts.desc()).limit(1)).first()
        if not force and last is not None and st.as_of - last.ts < SNAPSHOT_MIN_INTERVAL \
                and float(last.equity) == round(st.equity, 2):
            return False
        s.add(PortfolioSnapshot(ts=st.as_of, equity=round(st.equity, 2), cash=round(st.cash, 2),
                                unrealized_pnl=round(st.equity - st.cash, 2),
                                realized_pnl=round(st.realized_pnl, 2), gross_exposure=round(st.gross_exposure, 2),
                                open_risk=round(st.open_risk, 2), drawdown_pct=round(st.drawdown_pct, 4),
                                peak_equity=round(st.peak_equity, 2)))
    return True


def return_correlation(a: tuple[str, str], b: tuple[str, str], timeframe: str, bars: int = 500,
                       min_overlap: int = 100) -> float | None:
    """Correlation of simple returns of two stored instruments on common
    timestamps. None when there is not enough overlapping history."""
    if a == b:
        return 1.0
    fa = candles_frame(a[0], a[1], timeframe, bars)
    fb = candles_frame(b[0], b[1], timeframe, bars)
    if fa.empty or fb.empty:
        return None
    r = pd.concat([fa["close"].pct_change(), fb["close"].pct_change()], axis=1, join="inner").dropna()
    if len(r) < min_overlap or r.iloc[:, 0].std() == 0 or r.iloc[:, 1].std() == 0:
        return None
    c = float(np.corrcoef(r.iloc[:, 0], r.iloc[:, 1])[0, 1])
    return round(c, 4) if np.isfinite(c) else None
