"""Strategy templates.

A template turns a candle DataFrame into a series of desired positions
(+1 long, -1 short, 0 flat). The SAME function drives the live signal and
the backtest, so what is validated is exactly what is traded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from astra.analytics import indicators as ind


@dataclass(frozen=True)
class Template:
    name: str
    version: int
    style: str  # intraday | swing (informational; timeframe decides)
    description: str
    params: dict = field(default_factory=dict)
    stop_atr: float = 2.0  # stop distance in ATRs
    reward_risk: float = 2.0  # take-profit distance in stop distances

    def positions(self, df: pd.DataFrame) -> pd.Series:
        return POSITION_FUNCS[self.name](df, **self.params)


def trend_ema_positions(df: pd.DataFrame, fast: int = 20, slow: int = 50, trend: int = 200,
                        adx_min: float = 20.0, allow_short: bool = True) -> pd.Series:
    c = df["close"]
    ef, es, et = ind.ema(c, fast), ind.ema(c, slow), ind.ema(c, trend)
    strength = ind.adx(df["high"], df["low"], c)["adx"]
    long_ = (ef > es) & (c > et) & (strength >= adx_min)
    short = (ef < es) & (c < et) & (strength >= adx_min) & allow_short
    pos = pd.Series(0, index=df.index, dtype=int)
    pos[long_] = 1
    pos[short] = -1
    pos[et.isna() | strength.isna()] = 0
    return pos


def mean_reversion_rsi_positions(df: pd.DataFrame, n: int = 14, lower: float = 30, upper: float = 70,
                                 exit_level: float = 50, allow_short: bool = True) -> pd.Series:
    r = ind.rsi(df["close"], n).to_numpy()
    out = np.zeros(len(r), dtype=int)
    state = 0
    for i, v in enumerate(r):
        if np.isnan(v):
            state = 0
        elif state == 0:
            if v < lower:
                state = 1
            elif v > upper and allow_short:
                state = -1
        elif state == 1 and v >= exit_level:
            state = 0
        elif state == -1 and v <= exit_level:
            state = 0
        out[i] = state
    return pd.Series(out, index=df.index)


POSITION_FUNCS = {"trend_ema": trend_ema_positions, "mean_reversion_rsi": mean_reversion_rsi_positions}

TEMPLATES: dict[str, Template] = {
    "trend_ema": Template(
        "trend_ema", 1, "swing",
        "Long when EMA20>EMA50, close>EMA200 and ADX>=20; short on the mirror image. "
        "Stop 2 ATR, target 2R.",
        {"fast": 20, "slow": 50, "trend": 200, "adx_min": 20.0}, stop_atr=2.0, reward_risk=2.0),
    "mean_reversion_rsi": Template(
        "mean_reversion_rsi", 1, "intraday",
        "Long when RSI14<30 until RSI>=50; short when RSI14>70 until RSI<=50. Stop 1.5 ATR, target 1.5R.",
        {"n": 14, "lower": 30, "upper": 70, "exit_level": 50}, stop_atr=1.5, reward_risk=1.5),
}


def fresh_entry(pos: pd.Series, window: int = 3) -> int:
    """Direction of a position that STARTED within the last `window` bars,
    else 0. Prevents entering a move long after the setup triggered."""
    if len(pos) < window + 1:
        return 0
    last = int(pos.iloc[-1])
    if last == 0:
        return 0
    recent = pos.iloc[-window - 1:].to_numpy()
    return last if any(v != last for v in recent[:-1]) else 0
