"""Strategy templates.

A template turns a candle DataFrame into a series of desired positions
(+1 long, -1 short, 0 flat). The SAME function drives the live signal and
the backtest, so what is validated is exactly what is traded.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field, replace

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


def donchian_breakout_positions(df: pd.DataFrame, entry_n: int = 55, exit_n: int = 20,
                                allow_short: bool = True) -> pd.Series:
    """Long on a close above the prior `entry_n`-bar high, exit on a close below
    the prior `exit_n`-bar low; shorts mirror it. Channels exclude the current bar."""
    c = df["close"].to_numpy()
    hi_e = df["high"].rolling(entry_n).max().shift(1).to_numpy()
    lo_e = df["low"].rolling(entry_n).min().shift(1).to_numpy()
    hi_x = df["high"].rolling(exit_n).max().shift(1).to_numpy()
    lo_x = df["low"].rolling(exit_n).min().shift(1).to_numpy()
    out = np.zeros(len(c), dtype=int)
    state = 0
    for i in range(len(c)):
        if np.isnan(hi_e[i]) or np.isnan(lo_x[i]):
            state = 0
        elif state == 1 and c[i] < lo_x[i]:
            state = 0
        elif state == -1 and c[i] > hi_x[i]:
            state = 0
        if state == 0 and not np.isnan(hi_e[i]):
            if c[i] > hi_e[i]:
                state = 1
            elif c[i] < lo_e[i] and allow_short:
                state = -1
        out[i] = state
    return pd.Series(out, index=df.index)


def bb_reversion_positions(df: pd.DataFrame, n: int = 20, k: float = 2.0, allow_short: bool = True) -> pd.Series:
    """Long when the close drops below the lower Bollinger band, exit at the
    middle band; shorts mirror it above the upper band."""
    bb = ind.bollinger(df["close"], n, k)
    c, lo, mid, up = (df["close"].to_numpy(), bb["lower"].to_numpy(), bb["mid"].to_numpy(),
                      bb["upper"].to_numpy())
    out = np.zeros(len(c), dtype=int)
    state = 0
    for i in range(len(c)):
        if np.isnan(mid[i]):
            state = 0
        elif state == 0:
            if c[i] < lo[i]:
                state = 1
            elif c[i] > up[i] and allow_short:
                state = -1
        elif state == 1 and c[i] >= mid[i]:
            state = 0
        elif state == -1 and c[i] <= mid[i]:
            state = 0
        out[i] = state
    return pd.Series(out, index=df.index)


POSITION_FUNCS = {"trend_ema": trend_ema_positions, "mean_reversion_rsi": mean_reversion_rsi_positions,
                  "donchian_breakout": donchian_breakout_positions, "bb_reversion": bb_reversion_positions}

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
    "donchian_breakout": Template(
        "donchian_breakout", 1, "swing",
        "Long on a close above the prior 55-bar high, exit below the prior 20-bar low; shorts mirror. "
        "Stop 2.5 ATR, target 3R.",
        {"entry_n": 55, "exit_n": 20}, stop_atr=2.5, reward_risk=3.0),
    "bb_reversion": Template(
        "bb_reversion", 1, "intraday",
        "Long below the lower Bollinger band (20, 2), exit at the middle band; shorts mirror. "
        "Stop 1.5 ATR, target 1.5R.",
        {"n": 20, "k": 2.0}, stop_atr=1.5, reward_risk=1.5),
}

# Grids searched by the Strategy Lab optimiser. "stop_atr"/"reward_risk" set
# the template's exit fields; every other key is a position-function parameter.
PARAM_SPACES: dict[str, dict[str, list]] = {
    "trend_ema": {"fast": [10, 20, 30], "slow": [50, 100], "adx_min": [15.0, 20.0, 25.0],
                  "stop_atr": [1.5, 2.0, 3.0]},
    "mean_reversion_rsi": {"lower": [20, 25, 30], "upper": [70, 75, 80], "exit_level": [45, 50, 55],
                           "stop_atr": [1.0, 1.5, 2.0]},
    "donchian_breakout": {"entry_n": [20, 55, 100], "exit_n": [10, 20], "stop_atr": [2.0, 3.0],
                          "reward_risk": [2.0, 3.0]},
    "bb_reversion": {"n": [20, 30], "k": [2.0, 2.5, 3.0], "stop_atr": [1.0, 1.5, 2.0]},
}
EXIT_FIELDS = ("stop_atr", "reward_risk")


def with_params(t: Template, params: dict | None) -> Template:
    """A copy of `t` with overridden parameters. Unknown keys are rejected."""
    if not params:
        return t
    exits = {k: float(v) for k, v in params.items() if k in EXIT_FIELDS}
    rest = {k: v for k, v in params.items() if k not in EXIT_FIELDS}
    unknown = set(rest) - set(t.params) - {"allow_short"}
    if unknown:
        raise ValueError(f"{t.name}: unknown parameter(s) {sorted(unknown)}; allowed "
                         f"{sorted(t.params) + list(EXIT_FIELDS) + ['allow_short']}")
    for k, v in exits.items():
        if v <= 0:
            raise ValueError(f"{k} must be > 0")
    merged = {**t.params, **{k: type(t.params.get(k, v))(v) for k, v in rest.items()}}
    if t.name == "trend_ema" and merged["fast"] >= merged["slow"]:
        raise ValueError("trend_ema: fast must be < slow")
    if t.name == "donchian_breakout" and merged["exit_n"] > merged["entry_n"]:
        raise ValueError("donchian_breakout: exit_n must be <= entry_n")
    return replace(t, params=merged, **exits)


def grid(name: str, space: dict[str, list] | None = None) -> list[dict]:
    """All valid parameter combinations, in a deterministic order."""
    space = space or PARAM_SPACES[name]
    keys = sorted(space)
    combos = []
    for values in itertools.product(*(space[k] for k in keys)):
        p = dict(zip(keys, values))
        try:
            with_params(TEMPLATES[name], p)
        except ValueError:
            continue
        combos.append(p)
    return combos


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
