"""Phase 4: performance metrics, templates, windowed backtests, optimisation,
walk-forward, Strategy Lab persistence/API and Binance backfill paging."""

import asyncio
import math

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import inspect

from astra.analytics import performance as perf
from astra.analytics.backtest import simulate
from astra.analytics.research import optimize, walk_forward
from astra.analytics.strategies import (PARAM_SPACES, TEMPLATES, bb_reversion_positions,
                                        donchian_breakout_positions, grid, with_params)
from astra.core.config import Settings
from astra.data.registry import build_adapters
from astra.data.service import MarketDataService, candles_frame
from astra.db.session import create_schema, get_engine
from tests.fixtures_http import H, T0, binance_klines, router
from tests.fixtures_market import closes, seed_candles
from tests.test_analytics import ohlc

# ---------------------------------------------------------------- metrics


def test_equity_metrics_known_values():
    idx = pd.date_range("2026-01-01", periods=5, freq="D", tz="UTC")
    eq = pd.Series([100.0, 110.0, 99.0, 99.0, 121.0], index=idx)
    m = perf.equity_metrics(eq, 365)
    assert m["total_return_pct"] == pytest.approx(21.0)
    assert m["max_drawdown_pct"] == pytest.approx(-10.0)
    assert m["max_drawdown_bars"] == 2
    rets = eq.pct_change().dropna()
    assert m["sharpe"] == pytest.approx(rets.mean() / rets.std(ddof=1) * math.sqrt(365), abs=1e-4)
    dsd = math.sqrt((rets[rets < 0] ** 2).sum() / len(rets))
    assert m["sortino"] == pytest.approx(rets.mean() / dsd * math.sqrt(365), abs=1e-4)


def test_equity_metrics_flat_curve_has_no_ratios():
    eq = pd.Series([100.0] * 10, index=pd.date_range("2026-01-01", periods=10, freq="h", tz="UTC"))
    m = perf.equity_metrics(eq, 8760)
    assert m["sharpe"] is None and m["sortino"] is None and m["max_drawdown_pct"] == 0


def test_trade_metrics():
    m = perf.trade_metrics([2.0, -1.0, -1.0, 3.0, -0.5], r_multiples=[2.0, -1.0, -1.0, 3.0, -0.5])
    assert m["trades"] == 5 and m["win_rate_pct"] == 40.0
    assert m["profit_factor"] == pytest.approx(5.0 / 2.5)
    assert m["max_consecutive_losses"] == 2 and m["expectancy_r"] == pytest.approx(0.5)
    assert perf.trade_metrics([])["trades"] == 0


def test_monte_carlo_seeded_and_guarded():
    r = [1.0, -0.5, 2.0, -1.0, 0.5, 1.5, -0.7]
    a, b = perf.monte_carlo(r), perf.monte_carlo(r)
    assert a == b and a["sims"] == 1000 and a["seed"] == 42
    assert a["return_pct_p5"] <= a["return_pct_p50"] <= a["return_pct_p95"]
    assert perf.monte_carlo([1.0, 2.0])["sims"] == 0


def test_downsample_keeps_last_point():
    eq = pd.Series(np.arange(1001.0), index=pd.date_range("2026-01-01", periods=1001, freq="h", tz="UTC"))
    d = perf.downsample(eq, 100)
    assert len(d) <= 101 and d[-1][1] == 1000.0 and d[0][1] == 0.0

# ---------------------------------------------------------------- templates


def test_donchian_breakout_long_then_exit():
    c = np.concatenate([np.full(60, 100.0), np.linspace(100, 130, 30), np.linspace(130, 90, 40)])
    df = ohlc(c)
    pos = donchian_breakout_positions(df, entry_n=55, exit_n=20, allow_short=False)
    assert pos.iloc[:55].eq(0).all()
    first_long = pos[pos == 1].index[0]
    assert df.index.get_loc(first_long) >= 60  # only after the breakout
    assert pos.iloc[-1] == 0  # exited during the decline


def test_bb_reversion_enters_below_band():
    c = np.concatenate([100 + np.sin(np.arange(40) / 3), [90.0, 91.0, 95.0, 100.0, 101.0]])
    pos = bb_reversion_positions(ohlc(c))
    assert pos.iloc[40] == 1 and set(np.unique(pos)) <= {-1, 0, 1}


@pytest.mark.parametrize("name", sorted(TEMPLATES))
def test_templates_are_causal(name):
    df = ohlc(closes(900, "sine", 5))
    full = TEMPLATES[name].positions(df)
    part = TEMPLATES[name].positions(df.iloc[:600])
    assert (full.iloc[:600] == part).all()


def test_with_params_validation_and_grid():
    t = with_params(TEMPLATES["trend_ema"], {"fast": 10, "stop_atr": 3})
    assert t.params["fast"] == 10 and t.stop_atr == 3.0 and TEMPLATES["trend_ema"].params["fast"] == 20
    for bad in ({"nope": 1}, {"fast": 60, "slow": 50}, {"stop_atr": 0}):
        with pytest.raises(ValueError):
            with_params(TEMPLATES["trend_ema"], bad)
    with pytest.raises(ValueError):
        with_params(TEMPLATES["donchian_breakout"], {"entry_n": 20, "exit_n": 55})
    sizes = {n: len(grid(n)) for n in PARAM_SPACES}
    assert sizes == {"trend_ema": 54, "mean_reversion_rsi": 81, "donchian_breakout": 24, "bb_reversion": 18}
    assert grid("trend_ema") == grid("trend_ema")

# ---------------------------------------------------------------- simulate / research


def test_simulate_matches_engine_and_windows():
    df = ohlc(closes(1200, "sine", 3))
    t = TEMPLATES["mean_reversion_rsi"]
    r = simulate(df, t)
    assert r.metrics["return_pct"] == pytest.approx(r.metrics["engine_return_pct"], abs=1e-3)
    assert r.metrics["bars"] == 1200 and r.trades
    w = simulate(df, t, start=800, end=1000)
    assert len(w.equity) == 200 and w.equity.iloc[0] == pytest.approx(10_000_000)
    assert all(df.index[800] <= pd.Timestamp(x["entry_time"]) <= df.index[999] for x in w.trades)
    with pytest.raises(ValueError):
        simulate(df, t, start=500, end=500)


def test_window_does_not_enter_stale_position():
    """A position already open before the window must not be entered late."""
    df = ohlc(closes(1200, "sine", 3))
    t = TEMPLATES["mean_reversion_rsi"]
    pos = t.positions(df).to_numpy()
    start = next(i for i in range(300, 1100) if pos[i - 1] != 0 and pos[i] == pos[i - 1])
    r = simulate(df, t, start=start, end=start + 150)
    assert r.trades, "fixture should produce a trade inside the window"
    k = df.index.get_loc(pd.Timestamp(r.trades[0]["entry_time"]))
    # The first entry needs a position change inside the window, not the inherited one.
    assert (pos[start:k] != pos[start - 1]).any()


def test_optimize_deterministic_and_ranked():
    df = ohlc(closes(1000, "sine", 3))
    a = optimize(df, "bb_reversion", "crypto", min_trades=3)
    b = optimize(df, "bb_reversion", "crypto", min_trades=3)
    assert a["best"] == b["best"] and a["combos"] == 18
    scores = [x["score"] for x in a["all"] if x["score"] is not None]
    assert scores == sorted(scores, reverse=True) and a["best"]["score"] == scores[0]
    with pytest.raises(ValueError):
        optimize(df, "bb_reversion", "crypto", objective="luck")


def test_walk_forward_folds_and_chaining():
    df = ohlc(closes(1500, "sine", 3))
    w = walk_forward(df, "mean_reversion_rsi", "crypto", 500, 250, optimize_params=False)
    assert w["folds"] == 4 and w["folds_ok"] == 4
    assert len(w["equity"]) == 1000  # four chained OOS windows
    assert w["fold_results"][0]["test_start"] == df.index[500].isoformat()
    last_fold_ret = w["fold_results"][-1]["return_pct"]
    eq = w["equity"]
    assert (eq.iloc[-1] / eq.iloc[-250] - 1) * 100 == pytest.approx(last_fold_ret, abs=1e-2)
    assert w["distinct_param_sets"] == 1
    o = walk_forward(df, "bb_reversion", "crypto", 500, 250, space={"n": [20], "k": [2.0, 2.5],
                                                                   "stop_atr": [1.5]}, min_trades_train=1)
    assert o["optimized"] and all("train_valid_combos" in f for f in o["fold_results"])
    with pytest.raises(ValueError):
        walk_forward(df, "bb_reversion", "crypto", 1400, 200)

# ---------------------------------------------------------------- lab service + API


def test_backtest_runs_table_created():
    create_schema()
    assert "backtest_runs" in inspect(get_engine()).get_table_names()


def test_lab_execute_persists_and_is_reproducible():
    from astra.services import lab

    seed_candles("binance", "SOL/USDT", n=900, kind="sine", seed=3)
    req = lab.LabRequest(kind="single", provider="binance", symbol="SOL/USDT", template="mean_reversion_rsi")
    a, b = lab.execute(req), lab.execute(req)
    assert a["id"] != b["id"] and a["metrics"] == b["metrics"] and a["data_hash"] == b["data_hash"]
    assert a["bars"] == 900 and a["equity"] and a["costs"]["commission"] == 0.001
    assert lab.get_run(a["id"])["metrics"] == a["metrics"]
    assert [r["id"] for r in lab.list_runs()] == [b["id"], a["id"]]
    with pytest.raises(ValueError):
        lab.LabRequest(provider="binance", symbol="X", template="nope")
    with pytest.raises(ValueError):
        lab.execute(lab.LabRequest(provider="binance", symbol="ETH/USDT", template="trend_ema"))


async def test_lab_jobs_background():
    from astra.services import lab

    seed_candles("binance", "SOL/USDT", n=900, kind="sine", seed=3)
    jobs = lab.LabJobs()
    ok = jobs.submit(lab.LabRequest(provider="binance", symbol="SOL/USDT", template="bb_reversion"))
    bad = jobs.submit(lab.LabRequest(provider="binance", symbol="ADA/USDT", template="bb_reversion"))
    await asyncio.gather(ok.task, bad.task)
    assert ok.status == "done" and ok.run_id and bad.status == "error" and "stored bars" in bad.error
    await jobs.cancel_all()


def test_lab_api(client):
    seed_candles("binance", "SOL/USDT", n=1200, kind="sine", seed=3)
    tm = client.get("/api/lab/templates").json()
    assert {t["name"] for t in tm} == set(TEMPLATES)
    body = {"provider": "binance", "symbol": "SOL/USDT", "template": "mean_reversion_rsi"}
    r = client.post("/api/lab/run", params={"wait": True}, json=body)
    assert r.status_code == 200 and r.json()["kind"] == "single"
    assert client.post("/api/lab/run", json={**body, "template": "x"}).status_code == 422
    assert client.post("/api/lab/run", json={**body, "params": {"zzz": 1}}).status_code == 422
    j = client.post("/api/lab/run", json={**body, "kind": "walk_forward", "train_bars": 400, "test_bars": 200,
                                          "optimize_params": False}).json()
    for _ in range(200):
        st = client.get(f"/api/lab/jobs/{j['id']}").json()
        if st["status"] != "running":
            break
        import time
        time.sleep(0.05)
    assert st["status"] == "done", st
    wf = client.get(f"/api/lab/runs/{st['run_id']}").json()
    assert wf["extra"]["folds"] == 4 and wf["metrics"]["bars"] == 800
    runs = client.get("/api/lab/runs").json()
    assert len(runs) == 2 and "equity" not in runs[0]
    cmp = client.get("/api/lab/compare", params={"ids": f"{runs[0]['id']},{runs[1]['id']},999"}).json()
    assert len(cmp["runs"]) == 2 and cmp["missing"] == [999]
    assert client.get("/api/lab/runs/999").status_code == 404
    assert client.get("/api/lab/jobs/nope").status_code == 404

# ---------------------------------------------------------------- backfill


async def test_binance_backfill_pages_backwards():
    create_schema()
    newest_start, floor = T0, T0 - 1500 * H  # listing starts at `floor`
    seen = []

    def klines(request):
        import httpx
        import json

        limit = int(request.url.params["limit"])
        end = request.url.params.get("endTime")
        seen.append(end)
        last_open = newest_start if end is None else (int(end) + 1) - H
        first = max(floor, last_open - (limit - 1) * H)
        n = (last_open - first) // H + 1
        return httpx.Response(200, content=json.dumps(binance_klines(n, first)).encode(),
                              headers={"content-type": "application/json"})

    svc = MarketDataService(build_adapters(Settings(), transport=router({"/api/v3/klines": klines})))
    try:
        r = await svc.backfill("binance", "BTC/USDT", "1h", 2500)
    finally:
        await svc.aclose()
    assert r["pages"] == 2 and r["received"] == 1501 and r["inserted"] == 1501
    assert seen[0] is None and seen[1] is not None
    df = candles_frame("binance", "BTC/USDT", "1h")
    assert len(df) == 1501 and df.index.is_monotonic_increasing and not df.index.duplicated().any()
    assert df.index[0] == pd.Timestamp(floor, unit="ms", tz="UTC")


def test_walk_forward_tests_most_recent_bars():
    """Regression: folds are aligned to the end, so the latest bars are always OOS."""
    df = ohlc(closes(1630, "sine", 3))
    w = walk_forward(df, "bb_reversion", "crypto", 500, 250, optimize_params=False)
    assert w["folds"] == 4
    assert w["fold_results"][-1]["test_end"] == df.index[-1].isoformat()
    assert w["fold_results"][0]["test_start"] == df.index[630].isoformat()
    assert w["equity"].index[-1] == df.index[-1]
    assert w["oos"]["buy_hold_return_pct"] == pytest.approx((df.close.iloc[-1] / df.close.iloc[630] - 1) * 100, abs=1e-3)
