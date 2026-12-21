"""Risk service: evaluates proposals against the current portfolio, stores
every decision with all rule results, records risk events and trips the
kill switch automatically on a daily-loss or drawdown breach."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from astra.core.clock import utc_now
from astra.core.config import RiskLimits, Settings
from astra.db.models import Direction, Instrument, RiskDecision, RiskEvent, Signal
from astra.db.session import session_scope
from astra.risk import kill_switch
from astra.risk.engine import Decision, PortfolioState, Proposal, breach_checks, evaluate
from astra.risk.portfolio import load_state, record_snapshot, return_correlation
from astra.services.audit import audit


def _dec(x: float | None) -> Decimal | None:
    return None if x is None else Decimal(str(x))


def monitor(settings: Settings, limits: RiskLimits, actor: str = "risk_engine") -> PortfolioState:
    """Load state, store a snapshot, trip the kill switch on a breach."""
    st = load_state(settings)
    record_snapshot(st)
    breaches = [c for c in breach_checks(st, limits) if not c.passed]
    if breaches and not st.kill_switch.get("active"):
        st.kill_switch = kill_switch.activate(
            "; ".join(c.message for c in breaches), actor="risk_engine",
            details={"rules": [c.rule for c in breaches], "state": st.summary()})
    return st


def correlations_for(p: Proposal, st: PortfolioState) -> dict[int, float | None]:
    tf = p.timeframe or "1h"
    return {x.position_id: return_correlation((p.provider, p.symbol), (x.provider, x.symbol), tf)
            for x in st.positions}


def assess(p: Proposal, settings: Settings, limits: RiskLimits, actor: str,
           persist: bool = True) -> dict[str, Any]:
    """Evaluate a proposal. With persist=False nothing is stored and the
    result can never be used to place an order (what-if only)."""
    st = monitor(settings, limits) if persist else load_state(settings)
    corr = correlations_for(p, st)
    d: Decision = evaluate(p, st, limits, corr, settings.trading_mode)
    out = {"proposal": p.__dict__, **d.as_dict(), "state": st.summary(), "correlations": corr,
           "decision_id": None, "persisted": persist}
    if not persist:
        return out
    now = utc_now()
    with session_scope() as s:
        inst = s.scalar(select(Instrument.id).where(Instrument.provider == p.provider,
                                                    Instrument.symbol == p.symbol))
        row = RiskDecision(
            signal_id=p.signal_id, instrument_id=inst, provider=p.provider, symbol=p.symbol,
            timeframe=p.timeframe, asset_class=p.asset_class, direction=Direction(p.direction)
            if p.direction in ("long", "short") else Direction.flat, entry=_dec(p.entry),
            stop_loss=_dec(p.stop_loss), take_profit=_dec(p.take_profit), approved=d.approved,
            quantity=_dec(d.quantity) if d.approved else None, notional=_dec(d.notional),
            risk_amount=_dec(d.risk_amount), risk_pct=d.risk_pct, checks=out["checks"], sizing=d.sizing,
            state=st.summary(), limits=limits.model_dump(), actor=actor, created_at=now,
            expires_at=now + timedelta(minutes=limits.decision_ttl_min))
        if d.approved and inst is None:  # the guard matches by instrument, so it must exist
            row.approved, row.quantity = False, None
            d.approved = False
            out["approved"], out["reasons"] = False, ["instrument not stored; cannot approve"]
        s.add(row)
        s.flush()
        out["decision_id"] = row.id
        for c in d.checks:
            if c.blocking and not c.passed:
                s.add(RiskEvent(rule=c.rule, severity="warning", blocked=True,
                                message=f"{p.provider}:{p.symbol} {p.direction}: {c.message}",
                                details={"decision_id": row.id, "signal_id": p.signal_id,
                                         "value": c.value, "limit": c.limit}))
        if p.signal_id is not None:
            sig = s.get(Signal, p.signal_id)
            if sig is not None and sig.status == "validated":
                sig.status = "risk_approved" if out["approved"] else "risk_rejected"
    audit("risk_decision", actor=actor, entity="risk_decision", entity_id=out["decision_id"],
          level="info" if out["approved"] else "warning",
          details={"instrument": f"{p.provider}:{p.symbol}", "direction": p.direction,
                   "approved": out["approved"], "quantity": out["quantity"], "risk_pct": out["risk_pct"],
                   "reasons": out["reasons"], "signal_id": p.signal_id})
    return out


def decision_to_dict(r: RiskDecision) -> dict[str, Any]:
    f = lambda x: float(x) if x is not None else None  # noqa: E731
    return {"id": r.id, "signal_id": r.signal_id, "provider": r.provider, "symbol": r.symbol,
            "timeframe": r.timeframe, "asset_class": r.asset_class, "direction": r.direction.value,
            "entry": f(r.entry), "stop_loss": f(r.stop_loss), "take_profit": f(r.take_profit),
            "approved": r.approved, "quantity": f(r.quantity), "notional": f(r.notional),
            "risk_amount": f(r.risk_amount), "risk_pct": r.risk_pct, "checks": r.checks, "sizing": r.sizing,
            "state": r.state, "limits": r.limits, "actor": r.actor, "created_at": r.created_at.isoformat(),
            "expires_at": r.expires_at.isoformat(),
            "consumed_at": r.consumed_at.isoformat() if r.consumed_at else None,
            "usable": bool(r.approved and r.consumed_at is None and r.expires_at > utc_now())}


def decisions(limit: int = 50, approved: bool | None = None) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = select(RiskDecision).order_by(RiskDecision.id.desc()).limit(limit)
        if approved is not None:
            q = q.where(RiskDecision.approved == approved)
        return [decision_to_dict(r) for r in s.scalars(q)]


def get_decision(decision_id: int) -> dict[str, Any] | None:
    with session_scope() as s:
        r = s.get(RiskDecision, decision_id)
        return decision_to_dict(r) if r else None


def events(limit: int = 100) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.scalars(select(RiskEvent).order_by(RiskEvent.id.desc()).limit(limit)).all()
        return [{"id": e.id, "ts": e.ts.isoformat(), "rule": e.rule, "severity": e.severity,
                 "blocked": e.blocked, "message": e.message, "details": e.details} for e in rows]


def status(settings: Settings, limits: RiskLimits) -> dict[str, Any]:
    st = monitor(settings, limits)
    eq = st.equity

    def use(v: float, lim: float) -> float | None:
        return round(v / lim * 100, 2) if lim else None
    s = st.summary()
    return {
        "kill_switch": kill_switch.state(), "portfolio": s, "limits": limits.model_dump(),
        "utilization_pct": {
            "daily_loss": use(max(0.0, -st.day_pnl_pct), limits.max_daily_loss_pct),
            "drawdown": use(max(0.0, -st.drawdown_pct), limits.max_drawdown_pct),
            "total_risk": use(st.open_risk / eq * 100 if eq > 0 else 0, limits.max_total_risk_pct),
            "gross_exposure": use(st.gross_exposure / eq * 100 if eq > 0 else 0, limits.max_gross_exposure_pct),
            "open_positions": use(len(st.positions), limits.max_open_positions)},
        "positions": [{**p.__dict__, "notional": round(p.notional, 2), "risk": round(p.risk, 2),
                       "unrealized": round(p.unrealized, 2)} for p in st.positions],
        "breaches": [c.__dict__ for c in breach_checks(st, limits) if not c.passed],
    }
