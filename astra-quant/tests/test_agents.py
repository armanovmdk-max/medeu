import json

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy import func, select

from astra.agents.base import Agent, AgentState, Blocked
from astra.agents.engine import AgentEngine, topo_order
from astra.agents.impl import strategy as strat
from astra.agents.registry import AGENT_CLASSES, build_agents
from astra.ai.provider import OpenAICompatibleProvider
from astra.core.config import RiskLimits, Settings
from astra.db.models import BacktestRun, AgentRun, AssetClass, Signal
from astra.db.session import create_schema, session_scope
from tests.fixtures_market import seed_candles, seed_macro

UNIVERSE = "test:AAA/USD:1h,test:BBB/USD:1h,test:CCC/USD:1h,test:FX/USD:1h"


def settings(**kw):
    kw.setdefault("universe", UNIVERSE)
    return Settings(agent_refresh_data=False, **kw)


def engine(ai=None, **kw):
    create_schema()
    return AgentEngine(build_agents(), settings(**kw), RiskLimits(), market=None, ai=ai)


@pytest.fixture
def market_db():
    seed_candles("test", "AAA/USD", kind="trend", seed=1)
    seed_candles("test", "BBB/USD", kind="sine", seed=2)
    seed_candles("test", "CCC/USD", kind="rw", seed=3)
    seed_candles("test", "FX/USD", kind="rw", seed=4, asset_class=AssetClass.forex, n=100)  # too short


# ------------------------------------------------------------------ agent contract
def test_sixteen_agents_with_required_attributes():
    agents = build_agents()
    assert len(agents) == 16 == len({a.id for a in agents})
    for a in agents:
        d = a.describe()
        for field in ("id", "name", "description", "responsibilities", "state", "last_run_at", "output_schema"):
            assert field in d, (a.id, field)
        assert d["responsibilities"] and d["state"] == "idle"
    names = {a.name for a in agents}
    assert {"Commander", "Market Scanner", "Crypto Analyst", "Forex Analyst", "Equity Analyst",
            "Macro Analyst", "Technical Analyst", "Fundamental Analyst", "Sentiment Agent", "Whale Tracker",
            "Quant Researcher", "Strategy Builder", "Backtest Agent", "Risk Manager", "Execution Agent",
            "Auditor"} == names


def test_topological_order():
    order = [a.id for a in topo_order(build_agents())]
    for cls in AGENT_CLASSES:
        for dep in (*cls.requires, *cls.uses):
            assert order.index(dep) < order.index(cls.id), (dep, cls.id)
    assert order[-1] == "auditor"


class _Out(BaseModel):
    x: int


def _agent(aid, behaviour, requires=()):
    async def execute(self, ctx):
        self.input("k", {"v": 1})
        return behaviour()

    cls = type(aid, (Agent,), {"id": aid, "name": aid, "description": "t", "responsibilities": ["t"],
                               "requires": requires, "Output": _Out, "execute": execute})
    return cls()


def test_cycle_detection():
    a, b = _agent("a", lambda: {"x": 1}, ("b",)), _agent("b", lambda: {"x": 1}, ("a",))
    with pytest.raises(ValueError, match="cycle"):
        topo_order([a, b])


async def test_failure_isolation_and_persistence():
    def boom():
        raise RuntimeError("kaput")

    def blocked():
        raise Blocked("no data")

    agents = [_agent("good", lambda: {"x": 1}), _agent("bad", boom), _agent("child", lambda: {"x": 2}, ("bad",)),
              _agent("invalid", lambda: {"x": "not-int"}), _agent("blk", blocked)]
    create_schema()
    e = AgentEngine(agents, settings(), RiskLimits())
    out = await e.run_cycle()
    st = {k: v["status"] for k, v in out["agents"].items()}
    assert st == {"good": "ok", "bad": "error", "child": "blocked", "invalid": "error", "blk": "blocked"}
    assert "kaput" in out["agents"]["bad"]["reason"]
    assert "bad (error)" in out["agents"]["child"]["reason"]
    assert "schema validation" in out["agents"]["invalid"]["reason"]
    assert e.agents["bad"].state == AgentState.error and e.agents["bad"].errors == 1
    with session_scope() as s:
        runs = s.scalars(select(AgentRun).where(AgentRun.cycle_id == out["cycle_id"])).all()
        assert len(runs) == 5 and all(r.log for r in runs)
        assert {r.agent_id: r.inputs_hash for r in runs}["good"] is not None


async def test_state_restored_after_restart():
    create_schema()
    e = AgentEngine([_agent("good", lambda: {"x": 1})], settings(), RiskLimits())
    await e.run_cycle()
    e2 = AgentEngine([_agent("good", lambda: {"x": 1})], settings(), RiskLimits())
    assert e2.agents["good"].state == AgentState.ok and e2.agents["good"].last_run_at is not None


# ------------------------------------------------------------------ full cycle
async def test_full_cycle_offline(market_db):
    e = engine()
    out = await e.run_cycle()
    st = {k: v["status"] for k, v in out["agents"].items()}
    assert len(st) == 16
    for ok in ("market_scanner", "technical_analyst", "quant_researcher", "whale_tracker", "crypto_analyst",
               "sentiment_agent", "strategy_builder", "backtest_agent", "risk_manager", "execution_agent", "commander", "auditor"):
        assert st[ok] == "ok", (ok, out["agents"][ok]["reason"])
    for blk in ("macro_analyst", "forex_analyst", "equity_analyst", "fundamental_analyst"):
        assert st[blk] == "blocked" and out["agents"][blk]["reason"], blk
    scan = e.last_ctx.out("market_scanner")
    by_key = {i["key"]: i for i in scan["items"]}
    assert by_key["test:FX/USD:1h"]["status"] == "insufficient_data"
    assert scan["watchlist"] == ["test:AAA/USD:1h", "test:BBB/USD:1h", "test:CCC/USD:1h"]
    assert out["audit"]["passed"], out["audit"]
    assert out["briefing"]["coverage"] == {**out["briefing"]["coverage"], "universe": 4, "eligible": 3}
    assert out["briefing"]["narrative_source"] == "deterministic"
    whale = e.last_ctx.out("whale_tracker")
    assert whale["large_trades"] == {} and any("unavailable" in n or "Large trades" in n for n in whale["notes"])
    assert "no news" in e.last_ctx.out("sentiment_agent")["source"]


async def test_stale_data_excluded():
    seed_candles("test", "AAA/USD", kind="rw", seed=1, age_bars=10)
    e = engine(universe="test:AAA/USD:1h")
    out = await e.run_cycle()
    assert out["agents"]["market_scanner"]["status"] == "blocked"
    assert "last closed candle" in out["agents"]["market_scanner"]["reason"]
    assert out["agents"]["technical_analyst"]["status"] == "blocked"


async def test_macro_regime(market_db):
    seed_macro({"VIXCLS": [30.0] * 30, "T10Y2Y": [-0.4] * 30, "DTWEXBGS": list(range(100, 130)),
                "FEDFUNDS": [5.0] * 30})
    e = engine()
    await e.run_cycle()
    m = e.last_ctx.out("macro_analyst")
    assert m["regime"] == "risk_off" and m["components"]["vix"] == -1.0 and m["components"]["curve"] == -0.5


async def test_signal_path_reproducible(market_db, monkeypatch):
    """Force the template choice and a fresh entry to exercise signal storage,
    backtesting and the auditor; then check a re-run is identical."""
    monkeypatch.setattr(strat, "choose_template", lambda regime, adx: (strat.TEMPLATES["trend_ema"], "forced"))
    monkeypatch.setattr(strat, "fresh_entry", lambda pos, window=3: 1)
    e = engine()
    out = await e.run_cycle()
    sigs = e.last_ctx.out("strategy_builder")["signals"]
    assert len(sigs) == 3
    for s_ in sigs:
        assert s_["stop_loss"] < s_["entry"] < s_["take_profit"] and 0 <= s_["confidence"] <= 1
    bt = {r["signal_id"]: r["status"] for r in e.last_ctx.out("backtest_agent")["results"]}
    assert set(bt.values()) <= {"validated", "rejected_backtest"} and len(bt) == 3
    assert out["audit"]["passed"]
    with session_scope() as s:
        stored = {x.id: x.status for x in s.scalars(select(Signal))}
    risk = e.last_ctx.out("risk_manager")["decisions"]
    assert {d["signal_id"] for d in risk} == {k for k, v in bt.items() if v == "validated"}
    expect = {k: v if v != "validated" else
              ("risk_approved" if next(d for d in risk if d["signal_id"] == k)["approved"] else "risk_rejected")
              for k, v in bt.items()}
    assert stored == expect
    for r in e.last_ctx.out("backtest_agent")["results"]:
        assert len(r["lab_run_ids"]) == 2 and r["walk_forward"]["folds"] == 4
    with session_scope() as s:
        kinds = sorted((x.kind, x.signal_id is not None) for x in s.scalars(select(BacktestRun)))
    assert kinds == [("single", True)] * 3 + [("walk_forward", True)] * 3
    assert out["agents"]["risk_manager"]["status"] == "ok"
    ex = e.last_ctx.out("execution_agent")
    # approved decisions need a FRESH live quote; the offline fixture has none -> not executed, with a reason
    assert ex["executed"] == [] and len(ex["not_executed"]) == sum(d["approved"] for d in risk)
    assert all("no fresh price" in x["reason"] for x in ex["not_executed"])

    out2 = await e.run_cycle()
    sigs2 = e.last_ctx.out("strategy_builder")["signals"]
    assert [x["inputs_hash"] for x in sigs2] == [x["inputs_hash"] for x in sigs]
    assert all(not x["new"] for x in sigs2)
    with session_scope() as s:
        assert s.scalar(select(func.count(Signal.id))) == 3  # no duplicates
    assert out2["agents"]["technical_analyst"]["inputs_hash"] == out["agents"]["technical_analyst"]["inputs_hash"]


def test_confidence_formula():
    c, why = strat.confidence(1, 0.5, "bullish", "bearish", "risk_off", "crypto")
    assert c == pytest.approx(0.5 + 0.1 + 0.1 - 0.05 - 0.1) and len(why) == 3
    assert strat.confidence(-1, -2.0, None, None, None, "forex")[0] == pytest.approx(0.7)


async def test_commander_ai_narrative(market_db):
    def handle(req):
        content = json.dumps({"summary": "AI summary of the facts.", "key_points": ["a", "b"]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    ai = OpenAICompatibleProvider("local", "http://ai.test/v1", "m", transport=httpx.MockTransport(handle))
    e = engine(ai=ai)
    out = await e.run_cycle()
    assert out["briefing"]["summary"] == "AI summary of the facts."
    assert out["briefing"]["narrative_source"] == "ai:local:m"


async def test_commander_ai_failure_falls_back(market_db):
    ai = OpenAICompatibleProvider("local", "http://ai.test/v1", "m",
                                  transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    e = engine(ai=ai)
    out = await e.run_cycle()
    assert out["briefing"]["narrative_source"] == "deterministic"
    assert e.last_ctx.results["commander"].warnings


async def test_stopping_scheduler_does_not_abort_cycle(market_db):
    import asyncio

    e = engine()
    e.start_scheduler(60)
    await asyncio.sleep(0.05)  # scheduler has started its first cycle
    assert e.busy
    e.stop_scheduler()
    while e.busy:
        await asyncio.sleep(0.05)
    assert len(e.history) == 1 and sum(e.history[0]["counts"].values()) == 16
    assert all(a.state != AgentState.running for a in e.agents.values())


async def test_cancelled_cycle_leaves_no_running_agent(market_db):
    import asyncio

    e = engine()
    task = asyncio.create_task(e.run_cycle())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert all(a.state != AgentState.running for a in e.agents.values())
    assert not e.busy
