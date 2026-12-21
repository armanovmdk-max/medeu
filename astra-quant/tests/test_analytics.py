import numpy as np
import pandas as pd
import pytest

from astra.analytics import indicators as ind
from astra.analytics.backtest import passes, run_backtest
from astra.analytics.strategies import TEMPLATES, fresh_entry, mean_reversion_rsi_positions
from tests.fixtures_market import closes


def ohlc(c: np.ndarray) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=len(c), freq="h", tz="UTC")
    o = np.concatenate([[c[0]], c[:-1]])
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.002, "low": np.minimum(o, c) * 0.998,
                         "close": c, "volume": 1000.0}, index=idx)


def test_ema_matches_recursion():
    s = pd.Series(np.arange(1.0, 31.0))
    e = ind.ema(s, 10)
    a, manual = 2 / 11, s.iloc[0]
    for v in s.iloc[1:]:
        manual = a * v + (1 - a) * manual
    assert e.iloc[-1] == pytest.approx(manual)
    assert e.iloc[:9].isna().all()


def _wilder_manual(x: np.ndarray, n: int) -> np.ndarray:
    out, avg = np.full(len(x), np.nan), None
    for i, v in enumerate(x):
        avg = v if avg is None else avg + (v - avg) / n
        if i >= n - 1:
            out[i] = avg
    return out


def test_rsi_and_atr_match_wilder_definition():
    df = ohlc(closes(200, "rw", 7))
    d = df["close"].diff().fillna(0).to_numpy()
    g, l = _wilder_manual(np.clip(d, 0, None), 14), _wilder_manual(np.clip(-d, 0, None), 14)
    # pandas ewm starts from the first (NaN diff) element; compare after warm-up
    r = ind.rsi(df["close"]).to_numpy()
    assert r[-1] == pytest.approx(100 - 100 / (1 + g[-1] / l[-1]), rel=1e-3)
    tr = ind.true_range(df["high"], df["low"], df["close"]).to_numpy()
    assert ind.atr(df["high"], df["low"], df["close"]).iloc[-1] == pytest.approx(_wilder_manual(tr, 14)[-1], rel=1e-6)


def test_rsi_extremes():
    up = pd.Series(np.arange(1.0, 50.0))
    assert ind.rsi(up).iloc[-1] == 100.0
    assert ind.rsi(up[::-1].reset_index(drop=True)).iloc[-1] == pytest.approx(0.0)


def test_variance_ratio_regimes():
    rng = np.random.default_rng(0)
    rw = pd.Series(rng.normal(0, 1, 4000))
    ar_pos, ar_neg = np.zeros(4000), np.zeros(4000)
    e = rng.normal(0, 1, 4000)
    for i in range(1, 4000):
        ar_pos[i] = 0.5 * ar_pos[i - 1] + e[i]
        ar_neg[i] = -0.5 * ar_neg[i - 1] + e[i]
    assert 0.9 < ind.variance_ratio(rw) < 1.1
    assert ind.variance_ratio(pd.Series(ar_pos)) > 1.1
    assert ind.variance_ratio(pd.Series(ar_neg)) < 0.9
    assert np.isnan(ind.variance_ratio(pd.Series([0.1] * 5)))


def test_max_drawdown():
    assert ind.max_drawdown(pd.Series([100, 120, 90, 130])) == pytest.approx(-0.25)


def test_fresh_entry():
    s = lambda xs: pd.Series(xs)  # noqa: E731
    assert fresh_entry(s([0, 0, 0, 0, 1])) == 1
    assert fresh_entry(s([0, 0, -1, -1, -1])) == -1
    assert fresh_entry(s([1, 1, 1, 1, 1])) == 0  # started too long ago
    assert fresh_entry(s([1, 1, 1, 0, 0])) == 0
    assert fresh_entry(s([1])) == 0


def test_mean_reversion_state_machine():
    df = ohlc(np.concatenate([np.linspace(100, 60, 40), np.linspace(60, 110, 60)]))
    pos = mean_reversion_rsi_positions(df)
    assert pos.iloc[:14].eq(0).all()
    assert 1 in pos.to_numpy()  # oversold during the decline -> long
    assert set(np.unique(pos)) <= {-1, 0, 1}


def test_backtest_deterministic_and_trades():
    df = ohlc(closes(800, "sine", 3))
    a = run_backtest(df, TEMPLATES["mean_reversion_rsi"])
    b = run_backtest(df, TEMPLATES["mean_reversion_rsi"])
    assert a == b and a["trades"] > 0 and a["bars"] == 800


def test_passes_reasons():
    st = {"trades": 3, "profit_factor": 0.8, "max_drawdown_pct": -40.0, "return_pct": -1.0}
    why = passes(st, 10, 1.1, 25)
    assert len(why) == 4
    ok = {"trades": 20, "profit_factor": 1.5, "max_drawdown_pct": -10.0, "return_pct": 5.0}
    assert passes(ok, 10, 1.1, 25) == []
