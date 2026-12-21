"""Phase 5: Risk Engine rules, sizing, kill switch, order guard, persistence, API."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from astra.core.clock import utc_now
from astra.core.config import RiskLimits, Settings
from astra.db.models import (Direction, Instrument, Order, PortfolioSnapshot, Position, RiskDecision,
                             RiskEvent, Side, Signal, Trade)
from astra.db.session import create_schema, session_scope
from astra.risk import kill_switch, service
from astra.risk.engine import LOT_STEP, OpenPosition, PortfolioState, Proposal, evaluate, floor_to_step
from astra.risk.guard import RiskViolation
from tests.fixtures_market import seed_candles

L = RiskLimits()  # defaults: 1% per trade, 3% daily, 10% DD, 5% total, 8 positions, 3 correlated, 20% notional


def state(equity=100_000.0, positions=(), peak=None, day_start=None, ks=False) -> PortfolioState:
    return PortfolioState(equity, equity, peak or equity, day_start or equity, list(positions),
                          {"active": ks, "reason": "test" if ks else None}, utc_now())


def pos(i, symbol="ETH/USDT", direction="long", qty=10.0, entry=100.0, stop=95.0, mark=100.0, provider="binance"):
    return OpenPosition(i, provider, symbol, "crypto", direction, qty, entry, stop, mark)


BTC = Proposal("binance", "BTC/USDT", "crypto", "long", 50_000.0, 49_000.0, 52_000.0, "1h")


def failed(d):
    return {c.rule for c in d.checks if c.blocking and not c.passed}

# ---------------------------------------------------------------- sizing


def test_sizing_from_risk_and_stop():
    d = evaluate(BTC, state(), L)
    # costs per unit = 50000 * 2 * (0.1% fee + 0.02% slippage) = 120
    # 1% of 100k = 1000 risk / (1000 stop + 120 costs) -> 0.89 BTC; notional cap 20% (20k) -> 0.4 BTC
    assert d.approved and d.sizing["binding_cap"] == "position_notional"
    assert d.sizing["cost_per_unit"] == pytest.approx(120)
    assert d.quantity == pytest.approx(0.4) and d.notional == pytest.approx(20_000)
    assert d.risk_amount == pytest.approx(0.4 * 1120) and d.risk_pct == pytest.approx(0.448)


def test_sizing_risk_binding_and_lot_rounding():
    p = Proposal("twelvedata", "EUR/USD", "forex", "short", 1.1, 1.11, 1.08)
    d = evaluate(p, state(), L)
    # 1000 / 0.01 = 100000 units; notional 110k > 20k cap -> 18181.8 -> 18181 units (lot 1)
    assert d.approved and d.quantity == 18181 and d.quantity == int(d.quantity)
    wide = Proposal("binance", "SOL/USDT", "crypto", "long", 100.0, 90.0)
    d2 = evaluate(wide, state(), L)
    # 1000 / (10 stop + 0.24 costs) = 97.65625
    assert d2.sizing["binding_cap"] == "risk" and d2.quantity == pytest.approx(97.65625)
    assert d2.risk_amount == pytest.approx(1000, abs=0.01)  # the full 1% INCLUDING costs
    assert floor_to_step(0.12345678, LOT_STEP["crypto"]) == 0.123456 and floor_to_step(-1, 1) == 0


def test_total_risk_budget_trims_size_and_then_blocks():
    # 4.7k of the 5k total budget used -> only 300 left for the new trade
    held = [pos(i, f"X{i}/USDT", qty=940, entry=100, stop=95, mark=100) for i in range(1, 2)]
    d = evaluate(Proposal("binance", "SOL/USDT", "crypto", "long", 100.0, 90.0), state(positions=held), L, {1: 0.0})
    assert d.approved and d.sizing["risk_budget"] == pytest.approx(300)
    assert d.quantity == pytest.approx(300 / 10.24) and d.risk_amount == pytest.approx(300, abs=0.01)
    full = [pos(1, "X/USDT", qty=1000, entry=100, stop=95, mark=100)]  # 5000 open risk
    assert "total_risk" in failed(evaluate(BTC, state(positions=full), L))


@pytest.mark.parametrize("stop,why", [(None, "no stop"), (51_000.0, "wrong side"), (40_000.0, "distance")])
def test_stop_loss_mandatory_and_sane(stop, why):
    d = evaluate(Proposal("binance", "BTC/USDT", "crypto", "long", 50_000.0, stop), state(), L)
    assert not d.approved and "stop_loss" in failed(d) and d.quantity == 0
    assert why in next(c.message for c in d.checks if c.rule == "stop_loss")


def test_uneconomic_tight_stop_rejected():
    # BTC with a 0.3% stop: round-trip costs 0.24% of price = 80% of the stop distance
    tight = Proposal("binance", "BTC/USDT", "crypto", "long", 50_000.0, 49_850.0)
    d = evaluate(tight, state(), L)
    assert not d.approved and failed(d) == {"costs_vs_risk"}
    # the same stop in forex is cheap enough (costs 0.014% of price)
    fx = Proposal("twelvedata", "EUR/USD", "forex", "long", 1.1, 1.1 * 0.997)
    assert evaluate(fx, state(), L).approved


def test_short_stop_and_take_profit_sides():
    ok = Proposal("binance", "BTC/USDT", "crypto", "short", 50_000.0, 51_000.0, 48_000.0)
    assert evaluate(ok, state(), L).approved
    bad_tp = Proposal("binance", "BTC/USDT", "crypto", "short", 50_000.0, 51_000.0, 52_000.0)
    assert "take_profit" in failed(evaluate(bad_tp, state(), L))

# ---------------------------------------------------------------- account rules


def test_kill_switch_blocks_everything():
    d = evaluate(BTC, state(ks=True), L)
    assert not d.approved and failed(d) == {"kill_switch"} and d.quantity == 0


def test_daily_loss_and_drawdown():
    assert "daily_loss" in failed(evaluate(BTC, state(equity=96_900, day_start=100_000), L))
    assert evaluate(BTC, state(equity=97_100, day_start=100_000), L).approved
    assert "max_drawdown" in failed(evaluate(BTC, state(equity=89_000, peak=100_000), L))


def test_open_positions_and_duplicates():
    many = [pos(i, f"S{i}/USDT", qty=1, stop=99) for i in range(L.max_open_positions)]
    corr = {x.position_id: 0.0 for x in many}
    assert "open_positions" in failed(evaluate(BTC, state(positions=many), L, corr))
    dup = [pos(1, "BTC/USDT", qty=0.01, entry=50_000, stop=49_000, mark=50_000)]
    assert "no_duplicate" in failed(evaluate(BTC, state(positions=dup), L, {1: 1.0}))


def test_correlation_same_direction_vs_hedge_and_unknown():
    held = [pos(i, f"C{i}/USDT", qty=1, stop=99) for i in range(1, 4)]
    high = {1: 0.9, 2: 0.85, 3: 0.8}
    assert "correlation" in failed(evaluate(BTC, state(positions=held), L, high))
    low = {1: 0.9, 2: 0.2, 3: -0.1}
    assert evaluate(BTC, state(positions=held), L, low).approved
    hedges = [pos(i, f"H{i}/USDT", direction="short", qty=1, stop=101) for i in range(1, 4)]
    assert evaluate(BTC, state(positions=hedges), L, high).approved  # opposite direction = hedge
    # unknown correlation is counted as correlated (fail-safe)
    assert "correlation" in failed(evaluate(BTC, state(positions=held), L, {}))


def test_gross_exposure_cap():
    big = [pos(i, f"G{i}/USDT", qty=200, entry=100, stop=100, mark=100) for i in range(5)]  # 100k, 0 risk
    d = evaluate(BTC, state(positions=big), L, {i: 0.0 for i in range(5)})
    assert "gross_exposure" in failed(d)


def test_decision_is_deterministic():
    a, b = evaluate(BTC, state(), L), evaluate(BTC, state(), L)
    assert a.as_dict() == b.as_dict()


def test_limits_have_hard_caps_and_are_frozen():
    with pytest.raises(ValueError):
        RiskLimits(max_risk_per_trade_pct=5)
    with pytest.raises(ValueError):
        RiskLimits(max_gross_exposure_pct=500)
    with pytest.raises(ValueError):
        RiskLimits(decision_ttl_min=600)
    with pytest.raises(Exception):
        L.max_daily_loss_pct = 50  # type: ignore[misc]

# ---------------------------------------------------------------- kill switch


def test_kill_switch_persistence_and_permissions():
    create_schema()
    assert kill_switch.state()["active"] is False
    kill_switch.activate("manual test", "agent:risk_manager")
    first = kill_switch.state()
    assert first["active"] and first["actor"] == "agent:risk_manager"
    kill_switch.activate("second reason", "user")
    assert kill_switch.state()["reason"] == "manual test"  # keeps the original trigger
    for actor, confirm in (("agent:commander", "RESUME"), ("user", "yes"), ("user", "")):
        with pytest.raises(kill_switch.KillSwitchError):
            kill_switch.deactivate("ok now", actor, confirm)
    assert kill_switch.state()["active"]
    kill_switch.deactivate("reviewed", "user", "RESUME")
    assert kill_switch.state()["active"] is False
    with session_scope() as s:
        assert [e.rule for e in s.scalars(select(RiskEvent))] == ["kill_switch", "kill_switch"]

# ---------------------------------------------------------------- service + guard


@pytest.fixture
def db():
    create_schema()
    seed_candles("binance", "BTC/USDT", n=300, kind="trend", seed=1)
    seed_candles("binance", "ETH/USDT", n=300, kind="rw", seed=2)
    with session_scope() as s:
        return s.scalar(select(Instrument.id).where(Instrument.symbol == "BTC/USDT"))


def approve(entry=100.0, stop=95.0, signal_id=None):
    p = Proposal("binance", "BTC/USDT", "crypto", "long", entry, stop, entry * 1.1, "1h", signal_id)
    return service.assess(p, Settings(), L, "test")


def test_assess_persists_decision_events_and_signal_status(db):
    with session_scope() as s:
        sig = Signal(instrument_id=db, direction=Direction.long, timeframe="1h", confidence=0.6,
                     entry=Decimal(100), stop_loss=Decimal(95), take_profit=Decimal(110), inputs_hash="x",
                     status="validated")
        s.add(sig)
        s.flush()
        sid = sig.id
    d = approve(signal_id=sid)
    # 1000 / (5 stop + 0.24 costs) = 190.839694 (below the 200 notional cap)
    assert d["approved"] and d["decision_id"] and d["quantity"] == pytest.approx(190.839694)
    row = service.get_decision(d["decision_id"])
    assert row["usable"] and row["limits"]["max_risk_per_trade_pct"] == 1.0 and len(row["checks"]) >= 12
    with session_scope() as s:
        assert s.get(Signal, sid).status == "risk_approved"
        assert s.query(PortfolioSnapshot).count() == 1
    bad = service.assess(Proposal("binance", "BTC/USDT", "crypto", "long", 100.0, None), Settings(), L, "test")
    assert not bad["approved"] and "no stop-loss" in " ".join(bad["reasons"])
    with session_scope() as s:
        assert s.scalar(select(RiskEvent.rule).where(RiskEvent.blocked.is_(True))) in ("stop_loss", "size")
    what_if = service.assess(Proposal("binance", "BTC/USDT", "crypto", "long", 100.0, 95.0), Settings(), L,
                             "user", persist=False)
    assert what_if["approved"] and what_if["decision_id"] is None


def order(inst, decision_id, qty="1", stop="95", side=Side.buy, reduce_only=False):
    return Order(instrument_id=inst, side=side, quantity=Decimal(qty), stop_loss=Decimal(stop),
                 risk_decision_id=decision_id, reduce_only=reduce_only)


def test_guard_allows_only_valid_approved_orders(db):
    with pytest.raises(RiskViolation, match="without a Risk Engine decision"):
        with session_scope() as s:
            s.add(order(db, None))
    d = approve()
    did = d["decision_id"]
    for kw, msg in (({"qty": "500"}, "exceeds approved"), ({"stop": "90"}, "looser"),
                    ({"side": Side.sell, "stop": "105"}, "does not open")):
        with pytest.raises(RiskViolation, match=msg):
            with session_scope() as s:
                s.add(order(db, did, **kw))
    with session_scope() as s:
        s.add(order(db, did, qty="150", stop="96"))  # smaller and tighter: fine
    assert service.get_decision(did)["consumed_at"] is not None
    with pytest.raises(RiskViolation, match="already used"):
        with session_scope() as s:
            s.add(order(db, did))
    rejected = service.assess(Proposal("binance", "BTC/USDT", "crypto", "long", 100.0, 101.0), Settings(), L, "t")
    with pytest.raises(RiskViolation, match="not approved"):
        with session_scope() as s:
            s.add(order(db, rejected["decision_id"]))


def test_guard_expiry_kill_switch_and_reduce_only(db):
    d = approve()
    with session_scope() as s:
        s.execute(update(RiskDecision).values(expires_at=utc_now() - timedelta(seconds=1)))
    with pytest.raises(RiskViolation, match="expired"):
        with session_scope() as s:
            s.add(order(db, d["decision_id"]))
    d2 = approve()  # a new decision...
    assert d2["approved"]
    kill_switch.activate("test", "user")
    with pytest.raises(RiskViolation, match="kill switch"):  # ...is refused once the kill switch is on
        with session_scope() as s:
            s.add(order(db, d2["decision_id"]))
    assert not approve()["approved"]
    with session_scope() as s:  # exits are never blocked
        s.add(order(db, None, side=Side.sell, reduce_only=True))


def test_monitor_trips_kill_switch_on_daily_loss(db):
    st = Settings()
    service.monitor(st, L)  # snapshot at 100k
    with session_scope() as s:
        s.execute(update(PortfolioSnapshot).values(ts=utc_now() - timedelta(days=1)))
        o = Order(instrument_id=db, side=Side.sell, quantity=Decimal(1), reduce_only=True)
        s.add(o)
        s.flush()
        s.add(Trade(order_id=o.id, instrument_id=db, side=Side.sell, quantity=Decimal(1), price=Decimal(1),
                    realized_pnl=Decimal(-3500), price_source="test"))
    stt = service.monitor(st, L)
    assert stt.equity == pytest.approx(96_500) and stt.day_pnl_pct == pytest.approx(-3.5)
    ks = kill_switch.state()
    assert ks["active"] and ks["actor"] == "risk_engine" and "day P&L" in ks["reason"]


def test_open_position_marks_and_correlation(db):
    with session_scope() as s:
        eth = s.scalar(select(Instrument.id).where(Instrument.symbol == "ETH/USDT"))
        s.add(Position(instrument_id=eth, direction=Direction.long, quantity=Decimal(10),
                       avg_entry_price=Decimal(90), stop_loss=Decimal(85)))
    st = service.monitor(Settings(), L)
    p = st.positions[0]
    assert p.mark_source.startswith("candle:1h") and p.mark > 0
    assert st.equity == pytest.approx(100_000 + (p.mark - 90) * 10, abs=0.01)
    corr = service.correlations_for(BTC, st)
    assert set(corr) == {p.position_id} and corr[p.position_id] is not None and -1 <= corr[p.position_id] <= 1

# ---------------------------------------------------------------- API


def test_risk_api(client, db):
    st = client.get("/api/risk/status").json()
    assert st["kill_switch"]["active"] is False and st["portfolio"]["equity"] == 100_000
    assert st["limits"]["max_risk_per_trade_pct"] == 1.0 and st["utilization_pct"]["daily_loss"] == 0
    body = {"provider": "binance", "symbol": "BTC/USDT", "direction": "long", "entry": 100, "stop_loss": 95}
    w = client.post("/api/risk/check", json=body).json()
    assert w["approved"] and w["persisted"] is False and client.get("/api/risk/decisions").json() == []
    assert client.post("/api/risk/check", json={**body, "entry": -1}).status_code == 422
    r = client.post("/api/risk/kill-switch", json={"action": "activate", "reason": "test stop"})
    assert r.json()["active"]
    assert not client.post("/api/risk/check", json=body).json()["approved"]
    r = client.post("/api/risk/kill-switch", json={"action": "deactivate", "reason": "done"})
    assert r.status_code == 403
    r = client.post("/api/risk/kill-switch", json={"action": "deactivate", "reason": "done", "confirm": "RESUME"})
    assert r.json()["active"] is False
    ev = client.get("/api/risk/events").json()
    assert [e["rule"] for e in ev[:2]] == ["kill_switch", "kill_switch"]
    assert client.get("/api/risk/decisions/999").status_code == 404


def test_no_api_can_change_limits(client):
    for method in ("post", "put", "patch", "delete"):
        for path in ("/api/risk/limits", "/api/system/config", "/api/risk/status"):
            r = client.request(method.upper(), path, json={"max_risk_per_trade_pct": 2})
            assert r.status_code in (404, 405), (method, path)
    paths = set(client.app.openapi()["paths"])
    assert "/api/risk/status" in paths and not any("limit" in p for p in paths)
