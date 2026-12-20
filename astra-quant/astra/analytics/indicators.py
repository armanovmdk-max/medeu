"""Technical indicators. Pure, deterministic functions over pandas Series.

Conventions: Wilder smoothing (alpha = 1/n) for RSI, ATR and ADX, as in
Wilder's original definitions; EMA uses span n with adjust=False.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def _wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = _wilder(delta.clip(lower=0), n)
    loss = _wilder(-delta.clip(upper=0), n)
    out = 100 - 100 / (1 + gain / loss)
    out = out.where(loss != 0, 100.0)  # no losses in the window
    return out.where(gain.notna())


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev = close.shift(1)
    return pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    return _wilder(true_range(high, low, close), n)


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(close, n)
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    upper, lower = mid + k * sd, mid - k * sd
    width = upper - lower
    return pd.DataFrame({"mid": mid, "upper": upper, "lower": lower,
                         "pct_b": (close - lower) / width.replace(0, np.nan)})


def adx(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.DataFrame:
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    tr = _wilder(true_range(high, low, close), n)
    plus_di = 100 * _wilder(plus_dm, n) / tr
    minus_di = 100 * _wilder(minus_dm, n) / tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return pd.DataFrame({"adx": _wilder(dx, n), "plus_di": plus_di, "minus_di": minus_di})


def log_returns(close: pd.Series) -> pd.Series:
    return np.log(close / close.shift(1)).dropna()


def variance_ratio(returns: pd.Series, q: int = 4) -> float:
    """Lo–MacKinlay variance ratio. >1 suggests trending (positive serial
    correlation), <1 mean reversion, ~1 a random walk."""
    r = returns.dropna()
    if len(r) < q * 10:
        return float("nan")
    var1 = r.var(ddof=1)
    varq = r.rolling(q).sum().dropna().var(ddof=1)
    return float(varq / (q * var1)) if var1 > 0 else float("nan")


def max_drawdown(equity: pd.Series) -> float:
    """Most negative peak-to-trough change, as a fraction (e.g. -0.25)."""
    peak = equity.cummax()
    return float((equity / peak - 1).min())


def zscore_last(s: pd.Series, n: int) -> float:
    w = s.iloc[-n - 1:-1]
    sd = w.std(ddof=0)
    return float((s.iloc[-1] - w.mean()) / sd) if sd > 0 else float("nan")
