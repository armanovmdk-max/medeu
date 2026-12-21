"""Risk Manager, Execution Agent, Commander and Auditor."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from astra.agents.base import Agent, Blocked, fingerprint
from astra.agents.context import CycleContext, UniverseItem
from astra.agents.impl.analysts import technical_snapshot
from astra.ai.provider import AIResponseError, AIUnavailable
from astra.core.safety import assert_paper_mode
from astra.db.models import Order, RiskDecision, Signal
from astra.db.session import session_scope
from astra.services.audit import audit


class EmptyOutput(BaseModel):
    pass


class RiskOutput(BaseModel):
    portfolio: dict[str, Any]
    kill_switch: dict[str, Any]
    decisions: list[dict[str, Any]]


class RiskManager(Agent):
    id = "risk_manager"
    name = "Risk Manager"
    description = ("Submits backtest-validated signals to the independent Risk Engine, which sizes them "
                   "and approves or rejects them. The agent cannot override the engine.")
    responsibilities = ["Run the breach monitor (daily loss, drawdown -> automatic kill switch)",
                        "Position sizing from risk per trade and stop distance, capped by notional and exposure",
                        "Daily loss, drawdown, total risk, open positions and correlation limits",
                        "Store every decision with all rule results; honour the kill switch"]
    requires = ("backtest_agent",)
    uses = ("strategy_builder", "market_scanner")
    Output = RiskOutput

    async def execute(self, ctx: CycleContext) -> dict:
        from astra.risk import service
        from astra.risk.engine import Proposal

        st = await asyncio.to_thread(service.monitor, ctx.settings, ctx.risk_limits, self.id)
        self.input("portfolio", st.summary())
        validated = [r for r in ctx.out("backtest_agent")["results"] if r["status"] == "validated"]
        sigs = {x["signal_id"]: x for x in (ctx.out("strategy_builder") or {"signals": []})["signals"]}
        scan = {i["key"]: i for i in (ctx.out("market_scanner") or {"items": []})["items"]}
        self.input("validated_signals", [r["signal_id"] for r in validated])
        out = []
        for r in validated:
            sig = sigs[r["signal_id"]]
            u = UniverseItem.parse(sig["key"])
            p = Proposal(u.provider, u.symbol, (scan.get(sig["key"]) or {}).get("asset_class") or "crypto",
                         sig["direction"], sig["entry"], sig["stop_loss"], sig["take_profit"], u.timeframe,
                         r["signal_id"])
            d = await asyncio.to_thread(service.assess, p, ctx.settings, ctx.risk_limits, f"agent:{self.id}")
            out.append({"signal_id": r["signal_id"], "key": sig["key"], "decision_id": d["decision_id"],
                        "approved": d["approved"], "quantity": d["quantity"], "risk_pct": d["risk_pct"],
                        "reasons": d["reasons"]})
            self.note(f"{sig['key']} {sig['direction']}: {'APPROVED qty ' + str(d['quantity']) if d['approved'] else 'rejected: ' + '; '.join(d['reasons'])}")
        if st.kill_switch.get("active"):
            self.note(f"kill switch active: {st.kill_switch.get('reason')}", "warning")
        self.note(f"{sum(d['approved'] for d in out)}/{len(out)} validated signal(s) approved; "
                  f"equity {st.equity:.2f}, day {st.day_pnl_pct:.2f}%, drawdown {st.drawdown_pct:.2f}%")
        return {"portfolio": st.summary(), "kill_switch": st.kill_switch, "decisions": out}


class ExecutionOutput(BaseModel):
    executed: list[dict[str, Any]]
    not_executed: list[dict[str, Any]]
    closed: list[dict[str, Any]]
    notes: list[str]


class ExecutionAgent(Agent):
    id = "execution_agent"
    name = "Execution Agent"
    description = ("Places risk-approved decisions with the PAPER broker on live quotes and manages open "
                   "paper positions (stops/targets). Never live.")
    responsibilities = ["Execute only Risk Engine approvals (the order guard refuses anything else)",
                        "Fill on a fresh real quote: ask for buys, bid for sells, plus slippage and fees",
                        "Skip a fill that drifted beyond a quarter of the stop distance",
                        "Close positions whose stop-loss or take-profit was hit; record price sources"]
    requires = ("risk_manager",)
    Output = ExecutionOutput

    async def execute(self, ctx: CycleContext) -> dict:
        from astra.paper import service as paper

        assert_paper_mode()
        approved = [d for d in ctx.out("risk_manager")["decisions"] if d["approved"]]
        self.input("approved_decisions", [d["decision_id"] for d in approved])
        executed, skipped = [], []
        if not ctx.settings.paper_auto_execute:
            skipped = [{"decision_id": d["decision_id"], "reason": "ASTRA_PAPER_AUTO_EXECUTE=false"} for d in approved]
        else:
            for d in approved:
                try:
                    f = await paper.execute_decision(ctx.market, d["decision_id"], f"agent:{self.id}")
                    executed.append(f)
                    self.note(f"filled {f['direction']} {f['quantity']} {f['symbol']} @ {f['fill']} "
                              f"(stop {f['stop_loss']}, risk {f['initial_risk']})")
                except Exception as e:  # noqa: BLE001 - one decision must not stop the others
                    skipped.append({"decision_id": d["decision_id"], "reason": f"{type(e).__name__}: {e}"})
                    self.note(f"decision {d['decision_id']} not executed: {e}", "warning")
        m = await paper.manage_all(ctx.market, ctx.settings, ctx.risk_limits, f"agent:{self.id}",
                                   refresh=ctx.settings.agent_refresh_data)
        for c in m["closed"]:
            self.note(f"closed {c['symbol']} by {c['reason']} @ {c['exit']}: net {c['net_pnl']}")
        return {"executed": executed, "not_executed": skipped, "closed": m["closed"], "notes": m["notes"]}


# ---------------------------------------------------------------- commander
class Narrative(BaseModel):
    summary: str = Field(max_length=1200)
    key_points: list[str] = Field(max_length=8)


class CommanderOutput(BaseModel):
    agents: dict[str, dict[str, Any]]
    coverage: dict[str, Any]
    market: dict[str, Any]
    opportunities: list[dict[str, Any]]
    blocked_capabilities: list[dict[str, Any]]
    summary: str
    key_points: list[str]
    narrative_source: str


ALL_WORKERS = ("market_scanner", "macro_analyst", "technical_analyst", "quant_researcher", "whale_tracker",
               "crypto_analyst", "forex_analyst", "equity_analyst", "fundamental_analyst", "sentiment_agent",
               "strategy_builder", "backtest_agent", "risk_manager", "execution_agent")


class Commander(Agent):
    id = "commander"
    name = "Commander"
    description = "Coordinates the cycle and produces the briefing: regime, opportunities, gaps."
    responsibilities = ["Aggregate every agent's status and output",
                        "Rank validated opportunities by confidence",
                        "List capabilities that are blocked and why",
                        "Write the briefing (deterministic; AI-worded if a provider is configured)"]
    uses = ALL_WORKERS
    Output = CommanderOutput

    async def execute(self, ctx: CycleContext) -> dict:
        agents = {k: {"status": ctx.status(k), "reason": ctx.results[k].reason if k in ctx.results else None}
                  for k in ALL_WORKERS}
        self.input("agent_statuses", agents)
        scan = ctx.out("market_scanner")
        if scan is None:
            raise Blocked(f"market scanner {ctx.status('market_scanner')}: "
                          f"{agents['market_scanner']['reason']}")
        coverage = {"universe": len(scan["items"]), "eligible": len(scan["watchlist"]),
                    "excluded": [{"key": i["key"], "status": i["status"], "reason": i["reason"]}
                                 for i in scan["items"] if i["status"] != "eligible"]}
        macro, sent = ctx.out("macro_analyst"), ctx.out("sentiment_agent")
        market = {"macro_regime": macro["regime"] if macro else None,
                  "sentiment": sent["overall"]["label"] if sent else None,
                  "sentiment_index": sent["overall"]["index"] if sent else None,
                  "basis": ((ctx.out("crypto_analyst") or {}).get("context") or {}).get("basis")}
        bt = ctx.out("backtest_agent") or {"results": []}
        sb = ctx.out("strategy_builder") or {"signals": []}
        by_id = {s["signal_id"]: s for s in sb["signals"]}
        opps = sorted(
            ({"signal_id": r["signal_id"], "key": r["key"], "direction": r["direction"],
              "confidence": r["confidence"], "entry": by_id[r["signal_id"]]["entry"],
              "stop_loss": by_id[r["signal_id"]]["stop_loss"], "take_profit": by_id[r["signal_id"]]["take_profit"],
              "backtest": {k: r["stats"][k] for k in ("return_pct", "profit_factor", "max_drawdown_pct", "trades")},
              "status": r["status"]} for r in bt["results"] if r["status"] == "validated"),
            key=lambda o: (-o["confidence"], o["key"]))
        blocked = [{"agent": k, "status": v["status"], "reason": v["reason"]}
                   for k, v in agents.items() if v["status"] in ("blocked", "error")]
        n_cand = len(sb["signals"])
        points = [
            f"Data: {coverage['eligible']}/{coverage['universe']} instruments eligible",
            f"Regime: macro {market['macro_regime'] or 'unknown (no macro data)'}, "
            f"sentiment {market['sentiment'] or 'unknown'}",
            f"Signals: {n_cand} candidate(s), {len(opps)} passed backtest",
            _risk_point(agents, ctx.out("risk_manager")),
        ]
        if blocked:
            points.append("Blocked/failed agents: " + ", ".join(b["agent"] for b in blocked))
        summary = (f"Cycle {ctx.cycle_id}: {coverage['eligible']} of {coverage['universe']} instruments had "
                   f"fresh data; {n_cand} candidate signal(s), {len(opps)} validated by backtest. "
                   "Paper trading only; nothing executed.")
        source = "deterministic"
        if ctx.ai is not None and ctx.ai.enabled:
            facts = {"coverage": {k: v for k, v in coverage.items() if k != "excluded"}, "market": market,
                     "opportunities": opps[:5], "blocked": blocked, "points": points}
            try:
                n = await ctx.ai.complete_json(
                    "You are the Commander of a paper-trading research desk. Summarise ONLY the facts "
                    "given. Do not add prices, numbers or recommendations that are not in the facts.",
                    f"Facts (JSON): {facts}", Narrative)
                summary, points, source = n.summary, n.key_points, f"ai:{ctx.ai.name}:{ctx.ai.model}"
            except (AIUnavailable, AIResponseError) as e:
                self.note(f"AI narrative unavailable, deterministic briefing used: {e}", "warning")
        return {"agents": agents, "coverage": coverage, "market": market, "opportunities": opps,
                "blocked_capabilities": blocked, "summary": summary, "key_points": points,
                "narrative_source": source}


# ---------------------------------------------------------------- auditor
class AuditOutput(BaseModel):
    checks: list[dict[str, Any]]
    passed: bool
    failures: int


def _risk_point(agents: dict, rm: dict | None) -> str:
    if agents["risk_manager"]["status"] != "ok" or not rm:
        return "No signal is risk-approved: " + (agents["risk_manager"]["reason"] or "risk manager did not run")
    pf, ks = rm["portfolio"], rm["kill_switch"]
    return (f"Risk: {sum(d['approved'] for d in rm['decisions'])}/{len(rm['decisions'])} validated signal(s) "
            f"approved; kill switch {'ON (' + str(ks.get('reason')) + ')' if ks.get('active') else 'off'}; "
            f"paper equity {pf['equity']}, day {pf['day_pnl_pct']}%, drawdown {pf['drawdown_pct']}%")


class Auditor(Agent):
    id = "auditor"
    name = "Auditor"
    description = "Independently checks the cycle: traceability, signal sanity, reproducibility, paper mode."
    responsibilities = ["Every successful agent has an inputs fingerprint; blocked/failed ones a reason",
                        "Every signal has a stop on the correct side and a valid confidence",
                        "Recompute a technical snapshot and compare (reproducibility)",
                        "Every opening order has a Risk Engine decision; the kill switch was honoured",
                        "Confirm paper mode and that no non-paper order exists"]
    uses = ALL_WORKERS + ("commander",)
    Output = AuditOutput

    async def execute(self, ctx: CycleContext) -> dict:
        checks: list[dict[str, Any]] = []

        def check(name: str, ok: bool, detail: str, severity: str = "error") -> None:
            checks.append({"check": name, "passed": bool(ok), "severity": severity, "detail": detail})

        results = {k: r for k, r in ctx.results.items()}
        self.input("results", {k: (r.status.value, r.inputs_hash) for k, r in results.items()})
        no_hash = [k for k, r in results.items() if r.status.value == "ok" and not r.inputs_hash]
        check("inputs_fingerprinted", not no_hash, f"ok agents without inputs hash: {no_hash or 'none'}")
        no_reason = [k for k, r in results.items() if r.status.value in ("blocked", "error") and not r.reason]
        check("failures_explained", not no_reason, f"blocked/error without reason: {no_reason or 'none'}")
        errors = [k for k, r in results.items() if r.status.value == "error"]
        check("no_agent_errors", not errors, f"agents in error: {errors or 'none'}", "warning")

        bad = []
        for sig in (ctx.out("strategy_builder") or {"signals": []})["signals"]:
            e, sl, tp, d = sig["entry"], sig["stop_loss"], sig["take_profit"], sig["direction"]
            long_ok = d == "long" and sl < e < tp
            short_ok = d == "short" and tp < e < sl
            if not (long_ok or short_ok) or not 0 <= sig["confidence"] <= 1:
                bad.append(sig["signal_id"])
        check("signals_sane", not bad, f"signals with bad stop/target/confidence: {bad or 'none'}")

        with session_scope() as s:
            unguarded = s.scalar(select(func.count(Order.id)).where(
                Order.reduce_only.is_(False), Order.risk_decision_id.is_(None)))
            non_paper = s.scalar(select(func.count(Order.id)).where(Order.mode != "paper"))
            bad_dec = s.scalar(select(func.count(RiskDecision.id)).where(
                RiskDecision.approved.is_(True),
                (RiskDecision.quantity.is_(None)) | (RiskDecision.stop_loss.is_(None))))
            # executed/closed signals must trace back to an approved Risk Engine decision
            approved_sig = select(RiskDecision.signal_id).where(RiskDecision.approved.is_(True),
                                                                RiskDecision.signal_id.is_not(None))
            stray = s.scalar(select(func.count(Signal.id)).where(
                Signal.status.in_(("approved", "executed", "closed")), Signal.id.not_in(approved_sig)))
        check("no_unapproved_execution", unguarded == 0 and stray == 0,
              f"opening orders without a risk decision: {unguarded}; signals approved outside the Risk Engine: {stray}",
              "critical")
        check("risk_decisions_consistent", bad_dec == 0,
              f"approved decisions without quantity or stop: {bad_dec}", "critical")
        rm = ctx.out("risk_manager")
        if rm:
            dec = rm["decisions"]
            ks = rm["kill_switch"].get("active")
            check("kill_switch_honoured", not (ks and any(d["approved"] for d in dec)),
                  f"kill switch {'ON' if ks else 'off'}; approvals this cycle: {sum(d['approved'] for d in dec)}",
                  "critical")
        check("paper_mode", ctx.settings.trading_mode == "paper" and non_paper == 0,
              f"trading_mode={ctx.settings.trading_mode}, non-paper orders={non_paper}", "critical")

        tech = ctx.out("technical_analyst")
        if tech and tech["instruments"]:
            key = sorted(tech["instruments"])[0]
            again = technical_snapshot(ctx.candles(UniverseItem.parse(key)))
            same = fingerprint(again) == fingerprint(tech["instruments"][key])
            check("reproducible_technical", same, f"recomputed {key}: {'identical' if same else 'DIFFERENT'}")
        else:
            check("reproducible_technical", True, "skipped: technical analyst produced no output", "info")

        failures = sum(not c["passed"] and c["severity"] in ("error", "critical") for c in checks)
        audit("cycle_audit", actor="agent:auditor", entity="cycle", entity_id=ctx.cycle_id,
              level="info" if failures == 0 else "error",
              details={"failures": failures, "failed": [c["check"] for c in checks if not c["passed"]]})
        return {"checks": checks, "passed": failures == 0, "failures": failures}
