"""Read models for the dashboard: signal lifecycle ("AI memory"), briefing
history, lessons per strategy, log tail and the command-center summary.
Everything is derived from stored records; nothing is generated."""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from astra.core.logging import redact
from astra.db.models import (AgentRun, BacktestRun, Instrument, Position, PositionStatus, RiskDecision, RiskEvent,
                             Signal, Strategy)
from astra.db.session import session_scope


def _f(x):
    return float(x) if x is not None else None


def _signal_row(sg: Signal, inst: Instrument, strat: Strategy | None) -> dict[str, Any]:
    return {"id": sg.id, "provider": inst.provider, "symbol": inst.symbol, "timeframe": sg.timeframe,
            "direction": sg.direction.value, "confidence": sg.confidence, "entry": _f(sg.entry),
            "stop_loss": _f(sg.stop_loss), "take_profit": _f(sg.take_profit), "status": sg.status,
            "strategy": strat.name if strat else None, "strategy_version": strat.version if strat else None,
            "rationale": sg.rationale, "inputs_hash": sg.inputs_hash, "created_at": sg.created_at.isoformat()}


def signal_detail(signal_id: int) -> dict[str, Any] | None:
    with session_scope() as s:
        row = s.execute(select(Signal, Instrument, Strategy).join(Instrument, Signal.instrument_id == Instrument.id)
                        .outerjoin(Strategy, Signal.strategy_id == Strategy.id).where(Signal.id == signal_id)).first()
        if row is None:
            return None
        out = _signal_row(*row)
        out["backtests"] = [{"id": b.id, "kind": b.kind, "bars": b.bars, "metrics": {
            k: b.metrics.get(k) for k in ("return_pct", "profit_factor", "max_drawdown_pct", "trades", "sharpe")},
            "profitable_folds_pct": (b.extra or {}).get("profitable_folds_pct"), "data_hash": b.data_hash,
            "created_at": b.created_at.isoformat()}
            for b in s.scalars(select(BacktestRun).where(BacktestRun.signal_id == signal_id).order_by(BacktestRun.id))]
        out["risk_decisions"] = [{"id": d.id, "approved": d.approved, "quantity": _f(d.quantity),
                                  "risk_pct": d.risk_pct, "actor": d.actor, "created_at": d.created_at.isoformat(),
                                  "reasons": [c["message"] for c in d.checks if c.get("blocking") and not c["passed"]]}
                                 for d in s.scalars(select(RiskDecision).where(RiskDecision.signal_id == signal_id))]
        out["positions"] = [{"id": p.id, "status": p.status.value, "entry": _f(p.avg_entry_price),
                             "quantity": _f(p.quantity), "exit": _f(p.exit_price), "exit_reason": p.exit_reason,
                             "realized_pnl": _f(p.realized_pnl) if p.status == PositionStatus.closed else None,
                             "r_multiple": round(float(p.realized_pnl) / float(p.initial_risk), 3)
                             if p.status == PositionStatus.closed and p.initial_risk else None,
                             "opened_at": p.opened_at.isoformat(),
                             "closed_at": p.closed_at.isoformat() if p.closed_at else None}
                            for p in s.scalars(select(Position).where(Position.signal_id == signal_id))]
        return out


def memory_signals(limit: int = 100) -> list[dict[str, Any]]:
    """Each signal with the verdict of every stage after it."""
    with session_scope() as s:
        rows = s.execute(select(Signal, Instrument, Strategy).join(Instrument, Signal.instrument_id == Instrument.id)
                         .outerjoin(Strategy, Signal.strategy_id == Strategy.id)
                         .order_by(Signal.id.desc()).limit(limit)).all()
        ids = [r[0].id for r in rows]
        bts: dict[int, list] = {}
        for b in s.scalars(select(BacktestRun).where(BacktestRun.signal_id.in_(ids))):
            bts.setdefault(b.signal_id, []).append(b)
        decs: dict[int, RiskDecision] = {}
        for d in s.scalars(select(RiskDecision).where(RiskDecision.signal_id.in_(ids)).order_by(RiskDecision.id)):
            decs[d.signal_id] = d
        poss: dict[int, Position] = {p.signal_id: p for p in s.scalars(
            select(Position).where(Position.signal_id.in_(ids)))}
        out = []
        for sg, inst, st in rows:
            d = _signal_row(sg, inst, st)
            single = next((b for b in bts.get(sg.id, []) if b.kind == "single"), None)
            wf = next((b for b in bts.get(sg.id, []) if b.kind == "walk_forward"), None)
            dec, pos = decs.get(sg.id), poss.get(sg.id)
            d["stages"] = {
                "backtest": None if single is None else {"return_pct": single.metrics.get("return_pct"),
                                                         "profit_factor": single.metrics.get("profit_factor"),
                                                         "trades": single.metrics.get("trades")},
                "walk_forward": None if wf is None else {"profitable_folds_pct": (wf.extra or {}).get(
                    "profitable_folds_pct"), "oos_profit_factor": wf.metrics.get("profit_factor")},
                "risk": None if dec is None else {"approved": dec.approved, "quantity": _f(dec.quantity),
                                                  "reasons": [c["message"] for c in dec.checks
                                                              if c.get("blocking") and not c["passed"]]},
                "position": None if pos is None else {"id": pos.id, "status": pos.status.value,
                                                      "exit_reason": pos.exit_reason,
                                                      "net_pnl": _f(pos.realized_pnl)
                                                      if pos.status == PositionStatus.closed else None}}
            out.append(d)
        return out


def lessons() -> list[dict[str, Any]]:
    """Per strategy template: how its signals fared at each stage."""
    with session_scope() as s:
        rows = s.execute(select(Strategy.name, Signal.status, func.count(Signal.id))
                         .join(Strategy, Signal.strategy_id == Strategy.id)
                         .group_by(Strategy.name, Signal.status)).all()
        closed = s.execute(select(Strategy.name, Position.realized_pnl, Position.initial_risk)
                           .join(Signal, Position.signal_id == Signal.id)
                           .join(Strategy, Signal.strategy_id == Strategy.id)
                           .where(Position.status == PositionStatus.closed)).all()
    by: dict[str, dict[str, Any]] = {}
    for name, status, n in rows:
        by.setdefault(name, {"strategy": name, "signals": 0, "statuses": {}})
        by[name]["signals"] += n
        by[name]["statuses"][status] = n
    for name, pnl, risk in closed:
        e = by.setdefault(name, {"strategy": name, "signals": 0, "statuses": {}})
        e.setdefault("_r", []).append(float(pnl) / float(risk) if risk else 0.0)
        e.setdefault("_pnl", []).append(float(pnl))
    out = []
    for e in by.values():
        st = e["statuses"]
        passed_bt = sum(v for k, v in st.items() if k not in ("candidate", "rejected_backtest", "new"))
        r = e.pop("_r", [])
        pnl = e.pop("_pnl", [])
        e.update(passed_backtest=passed_bt, backtest_pass_rate_pct=round(passed_bt / e["signals"] * 100, 1)
                 if e["signals"] else None, closed_trades=len(r),
                 win_rate_pct=round(sum(x > 0 for x in pnl) / len(pnl) * 100, 1) if pnl else None,
                 avg_r=round(sum(r) / len(r), 3) if r else None, net_pnl=round(sum(pnl), 2))
        out.append(e)
    return sorted(out, key=lambda x: -x["signals"])


def briefings(limit: int = 30) -> list[dict[str, Any]]:
    """Commander briefings and Auditor verdicts persisted per cycle."""
    with session_scope() as s:
        cmd = s.scalars(select(AgentRun).where(AgentRun.agent_id == "commander")
                        .order_by(AgentRun.id.desc()).limit(limit)).all()
        cycle_ids = [c.cycle_id for c in cmd]
        aud = {a.cycle_id: a for a in s.scalars(select(AgentRun).where(AgentRun.agent_id == "auditor",
                                                                      AgentRun.cycle_id.in_(cycle_ids)))}
        out = []
        for c in cmd:
            o = c.outputs or {}
            a = aud.get(c.cycle_id)
            out.append({"cycle_id": c.cycle_id, "at": c.started_at.isoformat(), "status": c.status,
                        "summary": o.get("summary"), "key_points": o.get("key_points", []),
                        "narrative_source": o.get("narrative_source"),
                        "audit_passed": (a.outputs or {}).get("passed") if a else None,
                        "audit_failures": (a.outputs or {}).get("failures") if a else None})
        return out


_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


def log_tail(log_dir: Path, lines: int = 200, level: str | None = None, contains: str | None = None
             ) -> list[dict[str, Any]]:
    """Last lines of the JSON application log (newest first, `level` = minimum
    level), re-redacted before returning."""
    path = log_dir / "astra.log"
    if not path.exists():
        return []
    buf: deque[str] = deque(maxlen=max(lines * 5, 1000))
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            buf.append(line)
    out = []
    for raw in reversed(buf):
        raw = redact(raw.strip())
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            rec = {"msg": raw, "level": "INFO"}
        if level and _LEVELS.get(str(rec.get("level", "INFO")).upper(), 20) < _LEVELS.get(level.upper(), 0):
            continue
        if contains and contains.lower() not in raw.lower():
            continue
        out.append(rec)
        if len(out) >= lines:
            break
    return out


def risk_event_counts() -> dict[str, int]:
    with session_scope() as s:
        return {r: n for r, n in s.execute(select(RiskEvent.rule, func.count(RiskEvent.id))
                                           .group_by(RiskEvent.rule)).all()}
