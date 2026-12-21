"""Research tools: grid optimisation and walk-forward validation.

Walk-forward: the history is cut into consecutive out-of-sample (OOS) test
windows. Before each window, parameters are chosen on the preceding
training window only (or fixed parameters are used), then tested on the
unseen window. Only OOS results are aggregated, which is the honest
estimate of how the rule would have done.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from astra.analytics import performance as perf
from astra.analytics.backtest import simulate
from astra.analytics.strategies import TEMPLATES, grid, with_params

OBJECTIVES = ("sharpe", "sortino", "calmar", "profit_factor", "return_pct", "expectancy_r")
KEY_METRICS = ("return_pct", "sharpe", "sortino", "max_drawdown_pct", "profit_factor", "trades",
               "win_rate_pct", "expectancy_r")


def _score(m: dict, objective: str, min_trades: int) -> float | None:
    if m["trades"] < min_trades:
        return None
    v = m.get(objective)
    return None if v is None else float(v)


def optimize(df: pd.DataFrame, name: str, asset_class: str, space: dict[str, list] | None = None,
             objective: str = "sharpe", min_trades: int = 10, start: int = 0, end: int | None = None,
             periods_per_year: float | None = None) -> dict[str, Any]:
    if objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of {OBJECTIVES}")
    rows = []
    for p in grid(name, space):
        r = simulate(df, with_params(TEMPLATES[name], p), asset_class, start, end, periods_per_year)
        rows.append({"params": p, "score": _score(r.metrics, objective, min_trades),
                     **{k: r.metrics.get(k) for k in KEY_METRICS}})
    rows.sort(key=lambda x: (x["score"] is None, -(x["score"] or 0), json.dumps(x["params"], sort_keys=True)))
    valid = [x for x in rows if x["score"] is not None]
    scores = np.array([x["score"] for x in valid]) if valid else np.array([])
    return {"objective": objective, "min_trades": min_trades, "combos": len(rows), "valid": len(valid),
            "best": valid[0] if valid else None, "top": rows[:10], "all": rows,
            # Many neighbours scoring close to the best = robust; a lone spike = likely overfit.
            "score_p50": round(float(np.median(scores)), 4) if len(scores) else None,
            "share_positive_pct": round(float((scores > 0).mean() * 100), 2) if len(scores) else None}


def walk_forward(df: pd.DataFrame, name: str, asset_class: str, train_bars: int, test_bars: int,
                 space: dict[str, list] | None = None, params: dict | None = None, optimize_params: bool = True,
                 objective: str = "sharpe", min_trades_train: int = 5, anchored: bool = False,
                 periods_per_year: float | None = None) -> dict[str, Any]:
    if train_bars < 50 or test_bars < 20:
        raise ValueError("train_bars must be >= 50 and test_bars >= 20")
    if train_bars + test_bars > len(df):
        raise ValueError(f"need at least {train_bars + test_bars} bars, have {len(df)}")
    folds, oos_trades, curves = [], [], []
    # Align the test windows to the END of the history so the most recent bars
    # are always out-of-sample; any remainder goes to the first training window.
    n_folds = (len(df) - train_bars) // test_bars
    start = len(df) - n_folds * test_bars
    while start + test_bars <= len(df):
        tr0 = 0 if anchored else start - train_bars
        fold: dict[str, Any] = {"train_start": df.index[tr0].isoformat(), "test_start": df.index[start].isoformat(),
                                "test_end": df.index[start + test_bars - 1].isoformat()}
        chosen = params
        if optimize_params:
            opt = optimize(df, name, asset_class, space, objective, min_trades_train, tr0, start, periods_per_year)
            fold["train_valid_combos"] = opt["valid"]
            if opt["best"] is None:
                fold.update(status="skipped", reason=f"no parameter set had >= {min_trades_train} trades in training")
                folds.append(fold)
                start += test_bars
                continue
            chosen = opt["best"]["params"]
            fold["train_score"] = opt["best"]["score"]
        r = simulate(df, with_params(TEMPLATES[name], chosen), asset_class, start, start + test_bars,
                     periods_per_year)
        fold.update(status="ok", params=chosen, **{k: r.metrics.get(k) for k in KEY_METRICS})
        folds.append(fold)
        oos_trades.extend(r.trades)
        curves.append(r.equity / r.equity.iloc[0])
        start += test_bars

    ok = [f for f in folds if f["status"] == "ok"]
    summary: dict[str, Any] = {"folds": len(folds), "folds_ok": len(ok)}
    if curves:
        # Chain the OOS windows: each window starts where the previous ended.
        chained, level = [], 1.0
        for c in curves:
            chained.append(c * level)
            level = float(chained[-1].iloc[-1])
        equity = pd.concat(chained)
        from astra.analytics.calendar import periods_per_year as ppy_for
        from astra.analytics.backtest import _infer_tf

        ppy = periods_per_year or ppy_for(asset_class, _infer_tf(df))
        oos = perf.equity_metrics(equity, ppy)
        oos["return_pct"] = oos.get("total_return_pct")
        oos.update(perf.trade_metrics([t["return_pct"] for t in oos_trades], [t["pnl"] for t in oos_trades],
                                      [t["r_multiple"] if t["r_multiple"] is not None else np.nan
                                       for t in oos_trades]))
        c = df["close"].iloc[len(df) - n_folds * test_bars:]
        oos["buy_hold_return_pct"] = round(float(c.iloc[-1] / c.iloc[0] - 1) * 100, 4)
        summary.update(
            oos=oos, equity=equity,
            profitable_folds_pct=round(sum((f["return_pct"] or 0) > 0 for f in ok) / len(ok) * 100, 2),
            distinct_param_sets=len({json.dumps(f["params"], sort_keys=True) for f in ok}),
            monte_carlo=perf.monte_carlo([t["return_pct"] for t in oos_trades]))
    return {"template": name, "train_bars": train_bars, "test_bars": test_bars, "anchored": anchored,
            "optimized": optimize_params, "objective": objective if optimize_params else None,
            "fold_results": folds, "trades": oos_trades, **summary}
