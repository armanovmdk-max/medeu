"""Backtests of strategy templates with Backtesting.py.

Rules (the same as live signalling):
* desired positions come from the template, computed only on data up to the
  end of the tested window (no look-ahead);
* a trade is opened only when the desired position CHANGES, at the next
  bar's open, with an ATR stop and target; it is closed when the desired
  position goes flat or flips, or by its stop/target;
* inside a window [start, end) nothing is opened before `start`, and a
  position that was already "on" at `start` is not entered late.

Costs: commission per side plus a bid/ask spread, per asset class.
Metrics come from `astra.analytics.performance`, annualised per asset class
and timeframe.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from backtesting import Backtest, Strategy

from astra.analytics import indicators as ind
from astra.analytics import performance as perf
from astra.analytics.strategies import Template

COSTS: dict[str, dict[str, float]] = {
    "crypto": {"commission": 0.001, "spread": 0.0002},
    "forex": {"commission": 0.00002, "spread": 0.0001},
    "commodity": {"commission": 0.0001, "spread": 0.0003},
    "stock": {"commission": 0.0005, "spread": 0.0002},
    "etf": {"commission": 0.0005, "spread": 0.0001},
}
CASH = 10_000_000  # large notional so whole-unit sizing never distorts % results


def _strategy_class(positions: np.ndarray, atr: np.ndarray, stop_atr: float, rr: float, initial_prev: int = 0):
    class TemplateStrategy(Strategy):
        def init(self):
            self.prev = initial_prev

        def next(self):
            i = len(self.data.Close) - 1
            want, a, price = int(positions[i]), atr[i], self.data.Close[-1]
            changed = want != self.prev
            self.prev = want
            if self.position and (want == 0 or (want > 0) != self.position.is_long):
                self.position.close()
            if not changed or want == 0 or np.isnan(a) or a <= 0:
                return
            d = stop_atr * a
            if want > 0:
                self.buy(sl=price - d, tp=price + d * rr)
            else:
                self.sell(sl=price + d, tp=price - d * rr)

    return TemplateStrategy


@dataclass
class BacktestResult:
    template: str
    version: int
    params: dict[str, Any]
    asset_class: str
    costs: dict[str, float]
    start: str
    end: str
    metrics: dict[str, Any]
    equity: pd.Series = field(repr=False)
    trades: list[dict[str, Any]] = field(repr=False)

    def summary(self) -> dict[str, Any]:
        return {"template": self.template, "version": self.version, "params": self.params,
                "asset_class": self.asset_class, "costs": self.costs, "start": self.start, "end": self.end,
                **self.metrics}


def simulate(df: pd.DataFrame, template: Template, asset_class: str = "crypto", start: int = 0,
             end: int | None = None, periods_per_year: float | None = None) -> BacktestResult:
    """Backtest `template` on bars [start, end) of `df` (columns open, high,
    low, close, volume; UTC DatetimeIndex)."""
    from astra.analytics.calendar import periods_per_year as ppy_for

    end = len(df) if end is None else min(end, len(df))
    if not 0 <= start < end:
        raise ValueError(f"empty window start={start} end={end}")
    hist = df.iloc[:end]
    pos = template.positions(hist).to_numpy()
    atr = ind.atr(hist["high"], hist["low"], hist["close"]).to_numpy()
    w0 = max(0, start - 1)  # one bar before the window: lets the first in-window bar trade
    initial_prev = int(pos[start - 1]) if start > 0 else 0
    pos_w = pos[w0:].copy()
    if start > 0:
        pos_w[0] = initial_prev
    seg = hist.iloc[w0:]
    data = pd.DataFrame({"Open": seg["open"].to_numpy(), "High": seg["high"].to_numpy(),
                         "Low": seg["low"].to_numpy(), "Close": seg["close"].to_numpy(),
                         "Volume": seg["volume"].to_numpy()},
                        index=seg.index.tz_convert("UTC").tz_localize(None))
    costs = COSTS.get(asset_class, COSTS["crypto"])
    cls = _strategy_class(pos_w, atr[w0:], template.stop_atr, template.reward_risk, initial_prev)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        s = Backtest(data, cls, cash=CASH, commission=costs["commission"], spread=costs["spread"],
                     finalize_trades=True).run()

    equity = pd.Series(s._equity_curve["Equity"].to_numpy(), index=seg.index)
    equity = equity.iloc[start - w0:]  # drop the warm-up bar
    tr = s._trades
    trades = []
    for row in tr.itertuples():
        direction = 1 if row.Size > 0 else -1
        risk = abs(row.EntryPrice - row.SL) if row.SL == row.SL else np.nan
        r_mult = direction * (row.ExitPrice - row.EntryPrice) / risk if risk and risk == risk else np.nan
        trades.append({
            "entry_time": seg.index[row.EntryBar].isoformat(), "exit_time": seg.index[row.ExitBar].isoformat(),
            "direction": "long" if direction > 0 else "short", "entry": float(row.EntryPrice),
            "exit": float(row.ExitPrice), "stop": float(row.SL) if row.SL == row.SL else None,
            "target": float(row.TP) if row.TP == row.TP else None, "return_pct": float(row.ReturnPct) * 100,
            "pnl": float(row.PnL), "r_multiple": float(r_mult) if r_mult == r_mult else None,
            "bars": int(row.ExitBar - row.EntryBar),
        })
    ppy = periods_per_year or ppy_for(asset_class, _infer_tf(df))
    metrics = perf.equity_metrics(equity, ppy)
    metrics["return_pct"] = metrics.get("total_return_pct")
    metrics.update(perf.trade_metrics([t["return_pct"] for t in trades], [t["pnl"] for t in trades],
                                      [t["r_multiple"] if t["r_multiple"] is not None else np.nan for t in trades]))
    c = hist["close"].iloc[start:end]
    metrics["buy_hold_return_pct"] = round(float(c.iloc[-1] / c.iloc[0] - 1) * 100, 4)
    metrics["exposure_pct"] = round(sum(t["bars"] for t in trades) / max(len(equity), 1) * 100, 2)
    metrics["engine_return_pct"] = round(float(s["Return [%]"]), 4) if start == 0 else None
    return BacktestResult(template.name, template.version, {**template.params, "stop_atr": template.stop_atr,
                                                            "reward_risk": template.reward_risk},
                          asset_class, costs, hist.index[start].isoformat(), hist.index[end - 1].isoformat(),
                          metrics, equity, trades)


def _infer_tf(df: pd.DataFrame) -> str:
    from astra.data.schemas import TIMEFRAMES

    if len(df) < 2:
        return "1h"
    step = pd.Series(df.index).diff().median()
    return min(TIMEFRAMES, key=lambda k: abs(TIMEFRAMES[k] - step))


def run_backtest(df: pd.DataFrame, template: Template, asset_class: str = "crypto") -> dict:
    """Full-sample backtest summary (kept for the agents)."""
    r = simulate(df, template, asset_class)
    return {"bars": r.metrics["bars"], "commission": r.costs["commission"], **r.summary()}


def passes(stats: dict, min_trades: int, min_profit_factor: float, max_drawdown_pct: float) -> list[str]:
    """Return the reasons a backtest fails the acceptance thresholds (empty = pass)."""
    why = []
    if stats["trades"] < min_trades:
        why.append(f"only {stats['trades']} trades (< {min_trades})")
    pf = stats["profit_factor"]
    if pf is None or pf < min_profit_factor:
        why.append(f"profit factor {pf} (< {min_profit_factor})")
    dd = stats["max_drawdown_pct"]
    if dd is not None and dd < -max_drawdown_pct:
        why.append(f"max drawdown {dd}% (worse than -{max_drawdown_pct}%)")
    if (stats["return_pct"] or 0) <= 0:
        why.append(f"non-positive return {stats['return_pct']}%")
    return why
