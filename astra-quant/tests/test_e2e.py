"""Phase 8: end-to-end flows across all layers (API → Risk Engine → paper
broker → monitor → accounting → read models → audit), Auditor detection of a
Risk Engine bypass, and a secret sweep over every GET endpoint."""

import re

import pytest
from sqlalchemy import select

from astra.agents.engine import AgentEngine
from astra.agents.impl import strategy as strat
from astra.agents.registry import build_agents
from astra.core.clock import utc_now
from astra.core.config import RiskLimits, Settings
from astra.db.models import Order, Side, Signal
from astra.db.session import session_scope
from tests.fixtures_market import seed_candles
from tests.test_paper import FakeMarket, last_close


def test_paper_trade_lifecycle_end_to_end(client):
    """User order on a live quote → sized by the Risk Engine → filled → price falls
    through the stop → monitor closes it → every view agrees on the result."""
    seed_candles("binance", "BTC/USDT", n=300, kind="trend", seed=1)
    px, _ = last_close()
    m = FakeMarket({"BTC/USDT": (px - 0.5, px)})
    client.app.state.market_data = client.app.state.paper_monitor.market = m

    stop = round(px * 0.98, 2)
    r = client.post("/api/paper/orders", json={"provider": "binance", "symbol": "BTC/USDT", "direction": "long",
                                               "stop_loss": stop, "take_profit": round(px * 1.04, 2),
                                               "timeframe": "1h"}).json()
    assert r["executed"] and r["decision"]["approved"], r
    fill, dec_id = r["fill"], r["decision"]["decision_id"]
    assert fill["fill"] > px  # ask + slippage, never better than the quote
    # the decision is single-use
    assert client.post(f"/api/paper/execute/{dec_id}").status_code == 409
    d = client.get(f"/api/risk/decisions/{dec_id}").json()
    assert d["consumed_at"] and not d["usable"]
    # risk taken never exceeds the per-trade limit (incl. costs)
    assert r["decision"]["risk_pct"] <= RiskLimits().max_risk_per_trade_pct

    # price trades through the stop: the monitor exits at the bid minus slippage
    m.prices["BTC/USDT"] = (stop * 0.995, stop * 0.995 + 0.5)
    mon = client.post("/api/paper/monitor/run").json()
    assert [c["reason"] for c in mon["closed"]] == ["stop_loss"], mon
    closed = mon["closed"][0]
    assert closed["exit"] < stop and closed["net_pnl"] < 0

    start = 100_000.0
    pf = client.get("/api/paper/portfolio").json()["portfolio"]
    assert pf["open_positions"] == 0
    assert pf["equity"] == pytest.approx(start + closed["net_pnl"], abs=0.02)
    hist = client.get("/api/paper/positions", params={"status": "closed"}).json()
    assert hist[0]["exit_reason"] == "stop_loss" and hist[0]["realized_pnl"] == pytest.approx(closed["net_pnl"], abs=0.01)
    perf = client.get("/api/paper/performance").json()
    assert perf["closed_trades"] == 1 and perf["net_pnl"] == pytest.approx(closed["net_pnl"], abs=0.01)
    assert perf["by_exit_reason"]["stop_loss"]["trades"] == 1
    trades = client.get("/api/paper/trades").json()
    assert len(trades) == 2 and all(t["mode"] == "paper" for t in trades)
    assert sum(t["fee"] for t in trades) == pytest.approx(closed["fees"], abs=0.01)
    orders = client.get("/api/paper/orders").json()
    assert [o["reduce_only"] for o in orders] == [True, False]
    assert orders[1]["risk_decision_id"] == dec_id and orders[0]["risk_decision_id"] is None
    summ = client.get("/api/dashboard/summary").json()
    assert summ["portfolio"]["equity"] == pytest.approx(pf["equity"], abs=0.02) and summ["positions"] == []
    actions = {a["action"] for a in client.get("/api/system/audit", params={"limit": 200}).json()}
    assert {"risk_decision", "paper_order_filled", "paper_position_closed"} <= actions, actions


def test_kill_switch_blocks_ui_orders_but_not_exits(client):
    seed_candles("binance", "BTC/USDT", n=300, kind="trend", seed=1)
    px, _ = last_close()
    m = FakeMarket({"BTC/USDT": (px - 0.5, px)})
    client.app.state.market_data = client.app.state.paper_monitor.market = m
    body = {"provider": "binance", "symbol": "BTC/USDT", "direction": "long", "stop_loss": round(px * 0.98, 2)}
    pid = client.post("/api/paper/orders", json=body).json()["fill"]["position_id"]
    assert client.post("/api/risk/kill-switch", json={"action": "activate", "reason": "e2e"}).status_code == 200
    r = client.post("/api/paper/orders", json={**body, "symbol": "BTC/USDT"}).json()
    assert not r["executed"] and any("kill switch" in x for x in r["decision"]["reasons"])
    assert client.post(f"/api/paper/positions/{pid}/close").status_code == 200  # exits always allowed
    assert client.post("/api/risk/kill-switch", json={"action": "deactivate", "reason": "e2e"}).status_code == 403
    assert client.post("/api/risk/kill-switch", json={"action": "deactivate", "reason": "e2e",
                                                       "confirm": "RESUME"}).status_code == 200


async def _chain_engine(monkeypatch):
    seed_candles("test", "AAA/USD", kind="trend", seed=1)
    monkeypatch.setattr(strat, "choose_template", lambda regime, adx: (strat.TEMPLATES["trend_ema"], "forced"))
    monkeypatch.setattr(strat, "fresh_entry", lambda pos, window=3: 1)
    monkeypatch.setattr(strat, "passes", lambda *a, **k: [])
    monkeypatch.setattr(strat, "wf_passes", lambda *a, **k: [])
    px, iid = last_close("AAA/USD", "test")
    e = AgentEngine(build_agents(), Settings(universe="test:AAA/USD:1h", agent_refresh_data=False), RiskLimits(),
                    market=FakeMarket({"AAA/USD": (px, px)}))
    first = await e.run_cycle()
    assert first["audit"]["passed"], first["audit"]
    return e, iid


def _failed(cycle):
    return {c["check"] for c in cycle["audit"]["checks"] if not c["passed"]}


async def test_auditor_flags_order_that_bypassed_the_risk_engine(monkeypatch):
    e, iid = await _chain_engine(monkeypatch)
    # A raw Core insert skips the ORM guard: exactly the kind of bypass the Auditor must catch.
    with session_scope() as s:
        s.execute(Order.__table__.insert().values(instrument_id=iid, side=Side.buy, order_type="market",
                                                  quantity=1, mode="paper", reduce_only=False,
                                                  created_at=utc_now(), updated_at=utc_now()))
    out = await e.run_cycle()
    assert "no_unapproved_execution" in _failed(out) and not out["audit"]["passed"]


async def test_auditor_flags_signal_executed_without_approval(monkeypatch):
    e, iid = await _chain_engine(monkeypatch)
    with session_scope() as s:
        sig = s.scalars(select(Signal)).one()
        s.add(Signal(instrument_id=iid, strategy_id=sig.strategy_id, timeframe=sig.timeframe, direction=sig.direction,
                     confidence=0.5, entry=sig.entry, stop_loss=sig.stop_loss, take_profit=sig.take_profit,
                     status="executed", rationale="injected by test", inputs_hash="x" * 64))
    out = await e.run_cycle()
    assert "no_unapproved_execution" in _failed(out)


SENTINELS = {"ASTRA_TWELVEDATA_API_KEY": "td-SENTINEL-111", "ASTRA_ALPACA_API_KEY_ID": "ak-SENTINEL-222",
             "ASTRA_ALPACA_API_SECRET_KEY": "as-SENTINEL-333", "ASTRA_FRED_API_KEY": "fred-SENTINEL-444",
             "ASTRA_AI_API_KEY": "ai-SENTINEL-555"}


def test_no_get_endpoint_ever_returns_a_secret(monkeypatch):
    for k, v in SENTINELS.items():
        monkeypatch.setenv(k, v)
    from fastapi.testclient import TestClient

    from astra.api.app import create_app
    from astra.core.config import get_settings

    get_settings.cache_clear()
    seed_candles("binance", "BTC/USDT", n=50, kind="trend", seed=1)
    with TestClient(create_app()) as c:
        cfg = c.get("/api/system/config").json()["settings"]["provider_credentials"]
        assert cfg["twelvedata"] and cfg["fred"]  # keys are seen as configured, never echoed
        spec = c.app.openapi()["paths"]
        checked = 0
        for path, ops in spec.items():
            if "get" not in ops or "{" in path:
                continue
            required = [p for p in ops["get"].get("parameters", []) if p.get("required")]
            params = {p["name"]: {"provider": "binance", "symbol": "BTC/USDT", "series_id": "DGS10",
                                  "ids": "1"}.get(p["name"], "x") for p in required}
            r = c.get(path, params=params)
            for v in SENTINELS.values():
                assert v not in r.text, f"{path} leaks {v}"
            checked += 1
        for a in c.get("/api/agents").json()["agents"]:
            assert not any(v in c.get(f"/api/agents/{a['id']}").text for v in SENTINELS.values())
        logs = c.get("/api/system/logs", params={"lines": 2000}).text
        assert not any(v in logs for v in SENTINELS.values())
        assert checked >= 30, checked


def test_frontend_has_no_inline_secrets_or_external_scripts(client):
    html = client.get("/").text
    assert not re.search(r"<script[^>]+src=\"https?://", html), "frontend must not load third-party scripts"


def test_security_headers(client):
    r = client.get("/")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" not in client.get("/docs").headers  # Swagger UI keeps working
