"""Strategy Builder and Backtest Agent."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select

from astra.agents.base import Agent, Blocked, fingerprint
from astra.agents.context import CycleContext, UniverseItem
from astra.analytics.backtest import passes
from astra.analytics.strategies import TEMPLATES, Template, fresh_entry
from astra.data.service import candles_frame
from astra.db.models import Direction, Instrument, Signal, Strategy
from astra.db.session import session_scope

ANALYST_FOR = {"crypto": "crypto_analyst", "forex": "forex_analyst", "commodity": "forex_analyst",
               "stock": "equity_analyst", "etf": "equity_analyst"}


def choose_template(regime: str | None, adx: float | None) -> tuple[Template | None, str]:
    if regime == "trending" or (adx is not None and adx >= 25):
        return TEMPLATES["trend_ema"], f"regime={regime}, ADX={adx}"
    if regime == "mean_reverting":
        return TEMPLATES["mean_reversion_rsi"], f"regime={regime}"
    return None, f"regime={regime}, ADX={adx}: no statistical edge assumed"


def confidence(direction: int, tech_score: float, analyst_bias: str | None,
               sentiment: str | None, macro_regime: str | None, asset_class: str) -> tuple[float, list[str]]:
    """0.5 base
    + 0.2 x (technical score in the trade direction, clipped to [-1, 1])
    +/- 0.10 analyst bias agrees / disagrees
    +/- 0.05 sentiment agrees / disagrees
    - 0.10 long risk asset (crypto/stock/etf) in a risk_off macro regime
    clipped to [0, 1]."""
    why = []
    c = 0.5 + 0.2 * max(-1.0, min(1.0, tech_score * direction))
    want = "bullish" if direction > 0 else "bearish"
    for label, bias, w in (("analyst", analyst_bias, 0.10), ("sentiment", sentiment, 0.05)):
        if bias in ("bullish", "bearish"):
            c += w if bias == want else -w
            why.append(f"{label} {bias} ({'+' if bias == want else '-'}{w})")
    if macro_regime == "risk_off" and direction > 0 and asset_class in ("crypto", "stock", "etf"):
        c -= 0.10
        why.append("macro risk_off on long risk asset (-0.1)")
    return round(max(0.0, min(1.0, c)), 3), why


def _strategy_ids() -> dict[str, int]:
    with session_scope() as s:
        ids = {}
        for t in TEMPLATES.values():
            row = s.scalars(select(Strategy).where(Strategy.name == t.name, Strategy.version == t.version)).first()
            if row is None:
                row = Strategy(name=t.name, version=t.version, description=t.description, style=t.style,
                               params={**t.params, "stop_atr": t.stop_atr, "reward_risk": t.reward_risk},
                               active=True)
                s.add(row)
                s.flush()
            ids[t.name] = row.id
        return ids


def _save_signal(sig: dict, strategy_id: int, agent_name: str) -> tuple[int, bool]:
    """Insert unless an identical signal (same inputs hash) exists. Returns (id, created)."""
    u = UniverseItem.parse(sig["key"])
    with session_scope() as s:
        existing = s.scalars(select(Signal).where(Signal.inputs_hash == sig["inputs_hash"])).first()
        if existing:
            return existing.id, False
        inst = s.scalar(select(Instrument.id).where(Instrument.provider == u.provider,
                                                    Instrument.symbol == u.symbol))
        row = Signal(instrument_id=inst, strategy_id=strategy_id, timeframe=u.timeframe,
                     direction=Direction(sig["direction"]), confidence=sig["confidence"],
                     entry=Decimal(str(sig["entry"])), stop_loss=Decimal(str(sig["stop_loss"])),
                     take_profit=Decimal(str(sig["take_profit"])), rationale=sig["rationale"],
                     inputs_hash=sig["inputs_hash"], status="candidate")
        s.add(row)
        s.flush()
        return row.id, True


class BuilderOutput(BaseModel):
    signals: list[dict[str, Any]]
    no_signal: list[dict[str, Any]]


class StrategyBuilder(Agent):
    id = "strategy_builder"
    name = "Strategy Builder"
    description = "Picks a strategy template per instrument and emits candidate signals."
    responsibilities = ["Match template to regime (trend-following vs mean-reversion)",
                        "Emit a signal only on a fresh entry (position started within 3 bars)",
                        "ATR-based stop-loss and take-profit on every signal",
                        "Deterministic confidence from technical, analyst, sentiment and macro agreement",
                        "Store signals with an inputs hash for reproducibility"]
    requires = ("market_scanner", "technical_analyst", "quant_researcher")
    uses = ("crypto_analyst", "forex_analyst", "equity_analyst", "sentiment_agent", "macro_analyst")
    Output = BuilderOutput

    async def execute(self, ctx: CycleContext) -> dict:
        scan = {i["key"]: i for i in ctx.out("market_scanner")["items"]}
        tech = ctx.out("technical_analyst")["instruments"]
        quant = ctx.out("quant_researcher")["instruments"]
        sent = ctx.out("sentiment_agent")
        macro = ctx.out("macro_analyst")
        self.input("technical", {k: t["score"] for k, t in tech.items()})
        self.input("quant_regimes", {k: q.get("regime") for k, q in quant.items()})
        strategy_ids = await asyncio.to_thread(_strategy_ids)
        signals, none = [], []
        for key in sorted(tech):
            ac = scan[key]["asset_class"]
            t, q = tech[key], quant.get(key, {})
            tmpl, why = choose_template(q.get("regime"), t["adx14"])
            if tmpl is None:
                none.append({"key": key, "reason": why})
                continue
            df = ctx.candles(UniverseItem.parse(key))
            pos = tmpl.positions(df)
            direction = fresh_entry(pos)
            if direction == 0:
                none.append({"key": key, "template": tmpl.name,
                             "reason": f"no fresh entry (desired position {int(pos.iloc[-1])})"})
                continue
            views = (ctx.out(ANALYST_FOR.get(ac, "")) or {}).get("views", {})
            conf, why_c = confidence(direction, t["score"], views.get(key, {}).get("bias"),
                                     ((sent or {}).get("by_asset_class", {}).get(ac) or {}).get("label"),
                                     macro["regime"] if macro else None, ac)
            entry, atr = t["close"], t["atr14"]
            d = tmpl.stop_atr * atr
            sig = {
                "key": key, "template": tmpl.name, "template_version": tmpl.version,
                "direction": "long" if direction > 0 else "short", "as_of": t["as_of"],
                "entry": round(entry, 8), "stop_loss": round(entry - direction * d, 8),
                "take_profit": round(entry + direction * d * tmpl.reward_risk, 8),
                "atr": atr, "confidence": conf, "status": "candidate",
            }
            sig["inputs_hash"] = fingerprint({"candles": fingerprint(df), "template": tmpl.name,
                                              "version": tmpl.version, "params": tmpl.params,
                                              "confidence_inputs": why_c, "tech_score": t["score"]})
            self.input(key, df, {"bars": len(df), "last": t["as_of"]})
            sig["rationale"] = (f"{tmpl.name} v{tmpl.version} ({why}); fresh {sig['direction']} entry at "
                                f"{t['as_of']}; stop {tmpl.stop_atr} ATR, target {tmpl.reward_risk}R; "
                                f"confidence {conf}: tech {t['score']:+.2f}" +
                                ("; " + "; ".join(why_c) if why_c else ""))
            sig["signal_id"], sig["new"] = await asyncio.to_thread(
                _save_signal, sig, strategy_ids[tmpl.name], self.name)
            signals.append(sig)
        self.note(f"{len(signals)} candidate signals, {len(none)} instruments without a signal")
        return {"signals": signals, "no_signal": none}


class BacktestOutput(BaseModel):
    results: list[dict[str, Any]]
    thresholds: dict[str, float]


def _update_signal(signal_id: int, status: str, note: str) -> None:
    with session_scope() as s:
        sig = s.get(Signal, signal_id)
        if sig is not None and sig.status in ("candidate", "validated", "rejected_backtest"):
            sig.status = status
            if note not in sig.rationale:
                sig.rationale = f"{sig.rationale} | {note}"


def wf_split(n_bars: int, warmup: int, folds: int) -> tuple[int, int] | None:
    """Split history into a warm-up window plus `folds` equal out-of-sample windows."""
    test = (n_bars - warmup) // folds
    return (warmup, test) if test >= 50 else None


def wf_passes(wf: dict, min_profitable_pct: float) -> list[str]:
    why = []
    pct = wf.get("profitable_folds_pct")
    if pct is None or pct < min_profitable_pct:
        why.append(f"walk-forward: {pct}% profitable OOS folds (< {min_profitable_pct}%)")
    pf = (wf.get("oos") or {}).get("profit_factor")
    if pf is None or pf < 1.0:
        why.append(f"walk-forward: OOS profit factor {pf} (< 1.0)")
    return why


class BacktestAgent(Agent):
    id = "backtest_agent"
    name = "Backtest Agent"
    description = ("Validates each candidate signal: full-history backtest of the exact template plus a "
                   "walk-forward robustness check; every run is stored in the Strategy Lab.")
    responsibilities = ["Run the exact template that produced the signal on up to ASTRA_BACKTEST_HISTORY_BARS bars",
                        "Apply acceptance thresholds: trades, profit factor, drawdown, return",
                        "Walk-forward with the signal's fixed parameters: share of profitable OOS folds, OOS PF",
                        "Persist both runs (linked to the signal) and mark it validated / rejected_backtest"]
    requires = ("strategy_builder",)
    Output = BacktestOutput

    async def execute(self, ctx: CycleContext) -> dict:
        from astra.services.lab import LabRequest, execute as lab_execute

        s = ctx.settings
        thr = {"min_trades": s.backtest_min_trades, "min_profit_factor": s.backtest_min_profit_factor,
               "max_drawdown_pct": s.backtest_max_drawdown_pct, "wf_folds": s.backtest_wf_folds,
               "wf_min_profitable_folds_pct": s.backtest_wf_min_profitable_folds_pct}
        results = []
        self.input("candidates", [s_["signal_id"] for s_ in ctx.out("strategy_builder")["signals"]])
        for sig in ctx.out("strategy_builder")["signals"]:
            item = UniverseItem.parse(sig["key"])
            df = await asyncio.to_thread(candles_frame, item.provider, item.symbol, item.timeframe,
                                         s.backtest_history_bars)
            if len(df) < s.agent_min_bars:
                raise Blocked(f"{sig['key']}: {len(df)} bars, too little history to backtest")
            self.input(sig["key"], df, {"bars": len(df)})
            base = dict(provider=item.provider, symbol=item.symbol, timeframe=item.timeframe,
                        template=sig["template"], bars=s.backtest_history_bars)
            single = await asyncio.to_thread(lab_execute, LabRequest(kind="single", **base),
                                             self.id, sig["signal_id"])
            stats = {"bars": single["bars"], **single["metrics"]}
            fails = passes(stats, s.backtest_min_trades, s.backtest_min_profit_factor,
                           s.backtest_max_drawdown_pct)
            run_ids = [single["id"]]
            wf_summary: dict[str, Any] | None = None
            split = wf_split(len(df), s.agent_min_bars, s.backtest_wf_folds)
            if split is None:
                fails.append(f"walk-forward: {len(df)} bars too few for {s.backtest_wf_folds} folds")
            else:
                wf = await asyncio.to_thread(lab_execute, LabRequest(
                    kind="walk_forward", train_bars=split[0], test_bars=split[1], optimize_params=False, **base),
                    self.id, sig["signal_id"])
                run_ids.append(wf["id"])
                wf_summary = {"folds": wf["extra"].get("folds"),
                              "profitable_folds_pct": wf["extra"].get("profitable_folds_pct"),
                              "oos_return_pct": wf["metrics"].get("return_pct"),
                              "oos_profit_factor": wf["metrics"].get("profit_factor"),
                              "oos_trades": wf["metrics"].get("trades")}
                fails += wf_passes({"profitable_folds_pct": wf_summary["profitable_folds_pct"],
                                    "oos": wf["metrics"]}, s.backtest_wf_min_profitable_folds_pct)
            status = "rejected_backtest" if fails else "validated"
            note = (f"backtest {stats['bars']} bars: return {stats['return_pct']}%, PF {stats['profit_factor']}, "
                    f"maxDD {stats['max_drawdown_pct']}%, trades {stats['trades']}"
                    + (f"; walk-forward {wf_summary['profitable_folds_pct']}% profitable folds, "
                       f"OOS PF {wf_summary['oos_profit_factor']}" if wf_summary else "")
                    + f" (lab runs {', '.join(map(str, run_ids))})")
            await asyncio.to_thread(_update_signal, sig["signal_id"], status, note)
            results.append({"signal_id": sig["signal_id"], "key": sig["key"], "direction": sig["direction"],
                            "confidence": sig["confidence"], "status": status, "fail_reasons": fails,
                            "stats": stats, "walk_forward": wf_summary, "lab_run_ids": run_ids})
        self.note(f"{sum(r['status'] == 'validated' for r in results)}/{len(results)} signals validated")
        return {"results": results, "thresholds": thr}
