"""Backtests of strategy templates with Backtesting.py.

Entries happen only when the desired position changes (as in live
signalling), at the next bar's open, with ATR stop and target. Results are
deterministic for a given dataset and template.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd
from backtesting import Backtest, Strategy

from astra.analytics import indicators as ind
from astra.analytics.strategies import Template

COMMISSION = {"crypto": 0.001, "forex": 0.0002, "commodity": 0.0003, "stock": 0.0005, "etf": 0.0005}


def _strategy_class(positions: np.ndarray, atr: np.ndarray, stop_atr: float, rr: float):
    class TemplateStrategy(Strategy):
        def init(self):
            self.prev = 0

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


def _num(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else round(f, 4)


def run_backtest(df: pd.DataFrame, template: Template, asset_class: str = "crypto",
                 cash: float = 10_000_000) -> dict:
    """`df` has columns open, high, low, close, volume and a UTC DatetimeIndex."""
    data = pd.DataFrame({"Open": df["open"], "High": df["high"], "Low": df["low"],
                         "Close": df["close"], "Volume": df["volume"]})
    data.index = df.index.tz_convert("UTC").tz_localize(None)
    pos = template.positions(df).to_numpy()
    atr = ind.atr(df["high"], df["low"], df["close"]).to_numpy()
    cls = _strategy_class(pos, atr, template.stop_atr, template.reward_risk)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        bt = Backtest(data, cls, cash=cash, commission=COMMISSION.get(asset_class, 0.001),
                      finalize_trades=True)
        s = bt.run()
    return {
        "template": template.name, "version": template.version, "bars": len(df),
        "start": df.index[0].isoformat(), "end": df.index[-1].isoformat(),
        "commission": COMMISSION.get(asset_class, 0.001),
        "return_pct": _num(s["Return [%]"]), "buy_hold_return_pct": _num(s["Buy & Hold Return [%]"]),
        "max_drawdown_pct": _num(s["Max. Drawdown [%]"]), "trades": int(s["# Trades"]),
        "win_rate_pct": _num(s["Win Rate [%]"]), "profit_factor": _num(s["Profit Factor"]),
        "sharpe": _num(s["Sharpe Ratio"]), "exposure_pct": _num(s["Exposure Time [%]"]),
        "expectancy_pct": _num(s["Expectancy [%]"]),
    }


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
