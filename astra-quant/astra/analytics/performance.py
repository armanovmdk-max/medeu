"""Performance metrics from an equity curve and a trade list.

Used for backtests now and for the paper portfolio later, so both are
measured the same way. All functions are deterministic; Monte Carlo uses a
fixed seed.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def _r(x: float | None, nd: int = 4) -> float | None:
    if x is None:
        return None
    x = float(x)
    return None if math.isnan(x) or math.isinf(x) else round(x, nd)


def drawdown(equity: pd.Series) -> pd.Series:
    """Fractional drawdown from the running peak (0 at peaks, negative below)."""
    return equity / equity.cummax() - 1


def max_drawdown_duration(equity: pd.Series) -> int:
    """Longest run of bars spent below a previous peak."""
    under = (drawdown(equity) < 0).to_numpy()
    longest = cur = 0
    for u in under:
        cur = cur + 1 if u else 0
        longest = max(longest, cur)
    return longest


def equity_metrics(equity: pd.Series, periods_per_year: float) -> dict[str, Any]:
    """Return-based metrics. Sharpe/Sortino use per-bar simple returns,
    zero risk-free rate, annualised with sqrt(periods_per_year)."""
    eq = equity.dropna()
    if len(eq) < 2 or eq.iloc[0] <= 0:
        return {"bars": len(eq)}
    rets = eq.pct_change().dropna()
    total = eq.iloc[-1] / eq.iloc[0] - 1
    years = len(rets) / periods_per_year
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if years > 0 and eq.iloc[-1] > 0 else None
    sd = rets.std(ddof=1)
    down = rets[rets < 0]
    dsd = math.sqrt((down ** 2).sum() / len(rets)) if len(rets) else 0.0
    mdd = float(drawdown(eq).min())
    ann = math.sqrt(periods_per_year)
    return {
        "bars": len(eq), "start_equity": _r(eq.iloc[0], 2), "end_equity": _r(eq.iloc[-1], 2),
        "total_return_pct": _r(total * 100), "cagr_pct": _r(cagr * 100) if cagr is not None else None,
        "ann_volatility_pct": _r(sd * ann * 100) if sd == sd else None,
        "sharpe": _r(rets.mean() / sd * ann) if sd and sd > 0 else None,
        "sortino": _r(rets.mean() / dsd * ann) if dsd > 0 else None,
        "max_drawdown_pct": _r(mdd * 100),
        "calmar": _r(cagr / abs(mdd)) if cagr is not None and mdd < 0 else None,
        "max_drawdown_bars": max_drawdown_duration(eq),
    }


def trade_metrics(returns_pct: list[float] | np.ndarray, pnl: list[float] | np.ndarray | None = None,
                  r_multiples: list[float] | np.ndarray | None = None) -> dict[str, Any]:
    """Per-trade statistics. `returns_pct` are trade returns in percent."""
    r = np.asarray(returns_pct, dtype=float)
    n = len(r)
    if n == 0:
        return {"trades": 0, "win_rate_pct": None, "profit_factor": None, "avg_trade_pct": None,
                "avg_win_pct": None, "avg_loss_pct": None, "best_trade_pct": None, "worst_trade_pct": None,
                "expectancy_r": None, "max_consecutive_losses": 0}
    p = np.asarray(pnl if pnl is not None else r, dtype=float)
    wins, losses = r[r > 0], r[r <= 0]
    gross_win, gross_loss = p[p > 0].sum(), -p[p < 0].sum()
    streak = longest = 0
    for x in r:
        streak = streak + 1 if x <= 0 else 0
        longest = max(longest, streak)
    rm = np.asarray(r_multiples, dtype=float) if r_multiples is not None else None
    return {
        "trades": n, "win_rate_pct": _r(len(wins) / n * 100, 2),
        "profit_factor": _r(gross_win / gross_loss) if gross_loss > 0 else None,
        "avg_trade_pct": _r(r.mean()), "avg_win_pct": _r(wins.mean()) if len(wins) else None,
        "avg_loss_pct": _r(losses.mean()) if len(losses) else None,
        "best_trade_pct": _r(r.max()), "worst_trade_pct": _r(r.min()),
        "expectancy_r": _r(np.nanmean(rm)) if rm is not None and len(rm) and not np.isnan(rm).all() else None,
        "max_consecutive_losses": int(longest),
    }


def monte_carlo(trade_returns_pct: list[float] | np.ndarray, sims: int = 1000, seed: int = 42) -> dict[str, Any]:
    """Bootstrap the order of trades (with replacement) to see how fragile
    the result is. Compounds each trade's % return on a unit of equity."""
    r = np.asarray(trade_returns_pct, dtype=float) / 100
    if len(r) < 5:
        return {"sims": 0, "reason": f"only {len(r)} trades; need at least 5"}
    rng = np.random.default_rng(seed)
    samples = rng.choice(r, size=(sims, len(r)), replace=True)
    curves = np.cumprod(1 + samples, axis=1)
    finals = curves[:, -1] - 1
    peaks = np.maximum.accumulate(np.concatenate([np.ones((sims, 1)), curves], axis=1), axis=1)[:, 1:]
    mdds = (curves / peaks - 1).min(axis=1)
    pct = lambda a, q: _r(float(np.percentile(a, q)) * 100)  # noqa: E731
    return {"sims": sims, "seed": seed, "trades_per_sim": len(r),
            "return_pct_p5": pct(finals, 5), "return_pct_p50": pct(finals, 50), "return_pct_p95": pct(finals, 95),
            "max_drawdown_pct_p5": pct(mdds, 5), "max_drawdown_pct_p50": pct(mdds, 50),
            "prob_loss_pct": _r(float((finals < 0).mean()) * 100, 2)}


def downsample(equity: pd.Series, max_points: int = 500) -> list[list]:
    """[[unix_seconds, equity], ...] at most `max_points` long, keeping the last point."""
    if len(equity) == 0:
        return []
    step = max(1, math.ceil(len(equity) / max_points))
    sub = equity.iloc[::step]
    if sub.index[-1] != equity.index[-1]:
        sub = pd.concat([sub, equity.iloc[[-1]]])
    return [[int(pd.Timestamp(t).timestamp()), round(float(v), 2)] for t, v in sub.items()]
