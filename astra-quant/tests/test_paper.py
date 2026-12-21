"""Phase 6: paper broker fills, exits, accounting, manual orders, monitor,
API, and the full agent chain signal -> backtest -> risk -> paper fill."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from astra.agents.engine import AgentEngine
from astra.agents.impl import strategy as strat
from astra.agents.registry import build_agents
from astra.core.clock import utc_now
from astra.core.config import RiskLimits, Settings
from astra.db.models import (Candle, Direction, Instrument, Order, OrderStatus, Position, PositionStatus, Quote,
                             RiskDecision, RiskEvent, Trade)
from astra.db.session import create_schema, session_scope
from astra.paper import broker, service
from astra.paper.broker import ExecutionError, Tick
from astra.risk import kill_switch
from astra.risk import service as risk
from astra.risk.engine import Proposal
from astra.risk.portfolio import load_state
from tests.fixtures_market import seed_candles

L = RiskLimits()


class FakeMarket:
    """Quotes set by the test; records calls. Stands in for MarketDataService."""

    adapters: dict = {}

    def __init__(self, prices=None):
        self.prices = prices or {}
        self.calls = []

    def get(self, provider):
        raise KeyError(provider)

    async def aclose(self):
        pass

    async def quote(self, provider, symbol):
        self.calls.append(("quote", provider, symbol))
        if symbol.upper() not in self.prices:
            raise RuntimeError("no quote")
        bid, ask = self.prices[symbol.upper()]
        return {"bid": str(bid), "ask": str(ask), "last": None, "ts": utc_now().isoformat(),
                "source": "fake:bookTicker"}

    async def ingest_candles(self, *a, **k):
        self.calls.append(("ingest", *a))
        return {}


def last_close(symbol="BTC/USDT", provider="binance"):
    with session_scope() as s:
        iid = s.scalar(select(Instrument.id).where(Instrument.symbol == symbol, Instrument.provider == provider))
        return float(s.scalars(select(Candle.close).where(Candle.instrument_id == iid)
                               .order_by(Candle.open_time.desc())).first()), iid


@pytest.fixture
def db():
    create_schema()
    seed_candles("binance", "BTC/USDT", n=300, kind="trend", seed=1)
    seed_candles("binance", "ETH/USDT", n=300, kind="rw", seed=2)
    return last_close()


def approve(entry, stop, tp=None, symbol="BTC/USDT", direction="long"):
    d = risk.assess(Proposal("binance", symbol, "crypto", direction, entry, stop, tp, "1h"), Settings(), L, "test")
    assert d["approved"], d["reasons"]
    return d


def tick(bid, ask, age_s=0):
    return Tick(bid, ask, None, utc_now() - timedelta(seconds=age_s), "fake:bookTicker")

# ---------------------------------------------------------------- entries


def test_fill_at_ask_plus_slippage_with_fee_and_records(db):
    px, iid = db
    d = approve(px, px * 0.97, px * 1.06)
    f = broker.open_from_decision(d["decision_id"], tick(px - 0.01, px), "test")
    assert f["fill"] == pytest.approx(px * 1.0002) and f["quantity"] == d["quantity"]
    assert f["fee"] == pytest.approx(f["quantity"] * f["fill"] * 0.001, rel=1e-6)
    with session_scope() as s:
        o = s.get(Order, f["order_id"])
        assert o.status == OrderStatus.filled and o.risk_decision_id == d["decision_id"] and not o.reduce_only
        p = s.get(Position, f["position_id"])
        assert p.status == PositionStatus.open and float(p.initial_risk) == pytest.approx(
            (f["fill"] - px * 0.97) * f["quantity"], rel=1e-6)
        t = s.scalars(select(Trade)).one()
        assert t.price_source.startswith("fake:bookTicker ask") and t.mode == "paper"
        assert s.get(RiskDecision, d["decision_id"]).consumed_at is not None
    with pytest.raises(ExecutionError, match="not usable"):  # a decision fills once
        broker.open_from_decision(d["decision_id"], tick(px, px), "test")


def test_short_fills_at_bid(db):
    px, _ = db
    d = approve(px, px * 1.03, px * 0.94, direction="short")
    f = broker.open_from_decision(d["decision_id"], tick(px, px + 5), "test")
    assert f["fill"] == pytest.approx(px * (1 - 0.0002))


def test_drift_beyond_stop_and_stale_quotes_are_refused(db):
    px, _ = db
    d = approve(px, px * 0.98)  # stop distance 2% -> max drift 0.5%
    with pytest.raises(ExecutionError, match="drifted"):
        broker.open_from_decision(d["decision_id"], tick(px * 1.01, px * 1.01), "test")
    with pytest.raises(ExecutionError, match="beyond the stop"):
        broker.open_from_decision(d["decision_id"], tick(px * 0.97, px * 0.97), "test")
    with pytest.raises(ExecutionError, match="old"):
        broker.open_from_decision(d["decision_id"], tick(px, px, age_s=600), "test")
    with session_scope() as s:
        assert s.get(RiskDecision, d["decision_id"]).consumed_at is None  # still unused
        assert s.scalars(select(RiskEvent.rule).where(RiskEvent.rule == "execution_drift")).all()
        assert s.query(Order).count() == 0


async def test_fresh_tick_requires_live_or_recent_quote(db):
    _, iid = db
    with pytest.raises(ExecutionError, match="no fresh price"):
        await broker.fresh_tick(None, "binance", "BTC/USDT")
    with session_scope() as s:
        s.add(Quote(instrument_id=iid, bid=Decimal(100), ask=Decimal(101), ts=utc_now() - timedelta(seconds=30),
                    source="stored"))
    t = await broker.fresh_tick(None, "binance", "BTC/USDT")
    assert t.ask == 101
    t2 = await broker.fresh_tick(FakeMarket({"BTC/USDT": (200, 201)}), "binance", "BTC/USDT")
    assert t2.ask == 201

# ---------------------------------------------------------------- exits (pure)


def _pos(direction="long", stop=95.0, tp=110.0):
    return Position(direction=Direction(direction), stop_loss=Decimal(str(stop)),
                    take_profit=Decimal(str(tp)) if tp else None)


def _bar(o, h, low, c=None, t0=None):
    return Candle(open=Decimal(str(o)), high=Decimal(str(h)), low=Decimal(str(low)), close=Decimal(str(c or o)),
                  timeframe="1h", open_time=t0 or utc_now() - timedelta(hours=3))


def test_exit_rules():
    s = broker.SLIPPAGE_BPS["crypto"] / 10_000
    px, why, *_ = broker.exit_check(_pos(), "crypto", [_bar(100, 101, 94)], None)
    assert why == "stop_loss" and px == pytest.approx(95 * (1 - s))
    px, why, *_ = broker.exit_check(_pos(), "crypto", [_bar(90, 92, 89)], None)  # gap through the stop
    assert why == "stop_loss" and px == pytest.approx(90 * (1 - s))
    px, why, *_ = broker.exit_check(_pos(), "crypto", [_bar(100, 111, 99)], None)
    assert why == "take_profit" and px == 110
    px, why, *_ = broker.exit_check(_pos(), "crypto", [_bar(100, 111, 94)], None)  # both: stop first
    assert why == "stop_loss"
    px, why, *_ = broker.exit_check(_pos("short", 105, 90), "crypto", [_bar(100, 106, 99)], None)
    assert why == "stop_loss" and px == pytest.approx(105 * (1 + s))
    assert broker.exit_check(_pos(), "crypto", [_bar(100, 105, 96)], tick(97, 97.1)) is None
    px, why, src, _ = broker.exit_check(_pos(), "crypto", [], tick(94.5, 94.6))
    assert why == "stop_loss" and "quote" in src and px == pytest.approx(94.5 * (1 - s))

# ---------------------------------------------------------------- lifecycle + accounting


def _open(db, stop_pct=0.97, tp_pct=1.06):
    px, iid = db
    d = approve(px, px * stop_pct, px * tp_pct)
    return broker.open_from_decision(d["decision_id"], tick(px, px), "test"), px, iid


def test_manage_closes_on_stop_with_correct_pnl_and_equity(db):
    f, px, iid = _open(db)
    then = utc_now() - timedelta(hours=6)
    with session_scope() as s:
        s.execute(update(Position).values(opened_at=then, last_checked_at=then))
        # a bar after entry trades through the stop
        bar = s.scalars(select(Candle).where(Candle.instrument_id == iid, Candle.open_time > then)
                        .order_by(Candle.open_time)).first()
        bar.low = Decimal(str(px * 0.95))
        bar.open = Decimal(str(px * 0.99))
    r = broker.manage_position(f["position_id"], None, "test")
    stop = px * 0.97
    exit_px = stop * (1 - 0.0002)
    gross = (exit_px - f["fill"]) * f["quantity"]
    fees = f["fee"] + exit_px * f["quantity"] * 0.001
    assert r["reason"] == "stop_loss" and r["exit"] == pytest.approx(exit_px)
    assert r["net_pnl"] == pytest.approx(gross - fees, abs=0.02)
    assert -1.2 < r["r_multiple"] < -1.0  # a stopped trade loses ~1R plus costs
    st = load_state(Settings())
    assert st.positions == [] and st.equity == pytest.approx(100_000 + r["net_pnl"], abs=0.02)
    with session_scope() as s:
        exit_order = s.scalars(select(Order).where(Order.reduce_only.is_(True))).one()
        assert exit_order.reason == "stop_loss" and exit_order.risk_decision_id is None


def test_manage_keeps_position_and_advances_checkpoint(db):
    f, *_ = _open(db)
    assert broker.manage_position(f["position_id"], tick(f["fill"], f["fill"]), "test") is None
    with session_scope() as s:
        assert s.get(Position, f["position_id"]).status == PositionStatus.open


async def test_manual_close_and_flatten_work_under_kill_switch(db):
    f, px, _ = _open(db)
    eth = last_close("ETH/USDT")[0]
    f2 = broker.open_from_decision(approve(eth, eth * 0.97, symbol="ETH/USDT")["decision_id"], tick(eth, eth), "test")
    kill_switch.activate("test", "user")  # exits must still work
    m = FakeMarket({"BTC/USDT": (px * 1.01, px * 1.0101), "ETH/USDT": (1.0, 1.01)})
    c = await service.close_manual(m, f["position_id"])
    assert c["reason"] == "manual" and c["exit"] == pytest.approx(px * 1.01 * (1 - 0.0002)) and c["gross_pnl"] > 0
    fl = await service.flatten(m, "end of test")
    assert [x["position_id"] for x in fl["closed"]] == [f2["position_id"]] and fl["errors"] == []
    with pytest.raises(ExecutionError, match="not open"):
        await service.close_manual(m, f["position_id"])


async def test_manual_order_goes_through_risk_engine(db):
    px, _ = db
    m = FakeMarket({"BTC/USDT": (px - 1, px)})
    ok = await service.manual_order(m, Settings(), L, service.ManualOrder(
        provider="binance", symbol="BTC/USDT", direction="long", stop_loss=px * 0.98, take_profit=px * 1.05))
    assert ok["decision"]["approved"] and ok["executed"] and ok["fill"]["quantity"] == ok["decision"]["quantity"]
    with pytest.raises(ExecutionError, match="no fresh price"):  # no live quote -> no trade
        await service.manual_order(m, Settings(), L, service.ManualOrder(
            provider="binance", symbol="ETH/USDT", direction="long", stop_loss=90.0))
    m.prices["ETH/USDT"] = (99.0, 100.0)
    bad = await service.manual_order(m, Settings(), L, service.ManualOrder(
        provider="binance", symbol="ETH/USDT", direction="long", stop_loss=101.0))
    assert not bad["decision"]["approved"] and not bad["executed"] and bad["fill"] is None
    dup = await service.manual_order(m, Settings(), L, service.ManualOrder(
        provider="binance", symbol="BTC/USDT", direction="long", stop_loss=px * 0.98))
    assert not dup["executed"] and any("already open" in r for r in dup["decision"]["reasons"])


async def test_monitor_pass_and_performance(db):
    f, px, iid = _open(db)
    m = FakeMarket({"BTC/USDT": (px * 1.07, px * 1.0701)})  # above the 6% target
    mon = service.PaperMonitor(m, Settings(), L, 0)
    r = await mon.run_once()
    assert [c["reason"] for c in r["closed"]] == ["take_profit"] and mon.passes == 1
    assert ("ingest", "binance", "BTC/USDT", "1h", 10) in m.calls
    perf = service.performance(Settings())
    assert perf["closed_trades"] == 1 and perf["trades"]["win_rate_pct"] == 100.0
    assert perf["by_exit_reason"] == {"take_profit": {"trades": 1, "net_pnl": perf["net_pnl"], "win_rate_pct": 100.0}}
    assert perf["by_strategy"].keys() == {"manual"}
    assert service.positions("closed")[0]["r_multiple"] > 1.5
    assert len(service.trades()) == 2 and len(service.orders()) == 2

# ---------------------------------------------------------------- full agent chain


async def test_agent_chain_signal_to_paper_fill(monkeypatch):
    """Strategy Builder -> Backtest Agent -> Risk Manager -> Execution Agent on
    synthetic test candles with forced template/entry and backtest acceptance."""
    create_schema()
    seed_candles("test", "AAA/USD", kind="trend", seed=1)
    monkeypatch.setattr(strat, "choose_template", lambda regime, adx: (strat.TEMPLATES["trend_ema"], "forced"))
    monkeypatch.setattr(strat, "fresh_entry", lambda pos, window=3: 1)
    monkeypatch.setattr(strat, "passes", lambda *a, **k: [])
    monkeypatch.setattr(strat, "wf_passes", lambda *a, **k: [])
    px, _ = last_close("AAA/USD", "test")
    m = FakeMarket({"AAA/USD": (px, px)})
    e = AgentEngine(build_agents(), Settings(universe="test:AAA/USD:1h", agent_refresh_data=False), L, market=m)
    out = await e.run_cycle()
    rm = e.last_ctx.out("risk_manager")["decisions"]
    ex = e.last_ctx.out("execution_agent")
    assert len(rm) == 1 and rm[0]["approved"], rm
    assert len(ex["executed"]) == 1 and ex["executed"][0]["decision_id"] == rm[0]["decision_id"]
    assert out["audit"]["passed"], out["audit"]
    with session_scope() as s:
        p = s.scalars(select(Position)).one()
        assert p.signal_id is not None and p.status == PositionStatus.open
        assert p.risk_decision_id == rm[0]["decision_id"]
    # second cycle: same signal (same inputs hash) must not open a second position
    out2 = await e.run_cycle()
    with session_scope() as s:
        assert s.query(Position).count() == 1
    assert out2["audit"]["passed"]

# ---------------------------------------------------------------- API


def test_paper_api(client, db):
    px, _ = db
    client.app.state.market_data = FakeMarket({"BTC/USDT": (px - 1, px)})
    client.app.state.paper_monitor.market = client.app.state.market_data
    r = client.post("/api/paper/orders", json={"provider": "binance", "symbol": "BTC/USDT", "direction": "long",
                                               "stop_loss": px * 0.98, "take_profit": px * 1.05})
    assert r.status_code == 200 and r.json()["executed"], r.json()
    pid = r.json()["fill"]["position_id"]
    pf = client.get("/api/paper/portfolio").json()
    assert pf["portfolio"]["open_positions"] == 1 and pf["positions"][0]["id"] == pid
    assert pf["positions"][0]["mark"] > 0 and "unrealized_pnl" in pf["positions"][0]
    assert client.post("/api/paper/execute/999").status_code == 409
    assert client.post("/api/paper/orders", json={"provider": "binance", "symbol": "BTC/USDT",
                                                  "direction": "long", "stop_loss": -1}).status_code == 422
    assert client.post(f"/api/paper/positions/{pid}/close").status_code == 200
    assert client.post(f"/api/paper/positions/{pid}/close").status_code == 409
    assert client.get("/api/paper/positions", params={"status": "closed"}).json()[0]["exit_reason"] == "manual"
    assert len(client.get("/api/paper/trades").json()) == 2 and len(client.get("/api/paper/orders").json()) == 2
    assert client.get("/api/paper/performance").json()["closed_trades"] == 1
    assert client.post("/api/paper/monitor/run").json()["closed"] == []
    assert client.post("/api/paper/flatten", json={"reason": "nothing open"}).json() == {"closed": [], "errors": []}
    assert len(client.get("/api/paper/equity").json()) >= 1
