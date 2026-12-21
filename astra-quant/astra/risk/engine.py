"""Pure risk rules. No I/O: the same inputs always give the same decision.

Sizing: quantity = risk budget / stop distance, where the risk budget is
the smaller of the per-trade risk and the unused total-risk budget. The
quantity is then capped by the per-position notional limit and by the
remaining gross exposure, and rounded DOWN to the asset class lot step.
A trade is approved only if every blocking rule passes.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from astra.core.config import RiskLimits
from astra.core.costs import round_trip_cost_per_unit

# Smallest tradable increment per asset class (rounded down, never up).
LOT_STEP = {"crypto": 1e-6, "forex": 1.0, "stock": 1.0, "etf": 1.0, "commodity": 0.01}


@dataclass(frozen=True)
class Proposal:
    provider: str
    symbol: str
    asset_class: str
    direction: str  # long | short
    entry: float
    stop_loss: float | None
    take_profit: float | None = None
    timeframe: str | None = None
    signal_id: int | None = None

    @property
    def sign(self) -> int:
        return 1 if self.direction == "long" else -1


@dataclass(frozen=True)
class OpenPosition:
    position_id: int
    provider: str
    symbol: str
    asset_class: str
    direction: str
    quantity: float
    entry: float
    stop_loss: float
    mark: float  # latest known price
    mark_source: str = "unknown"

    @property
    def notional(self) -> float:
        return abs(self.quantity * self.mark)

    @property
    def risk(self) -> float:
        """Loss if the stop is hit from the current mark (0 once the stop locks in profit)."""
        per_unit = (self.mark - self.stop_loss) if self.direction == "long" else (self.stop_loss - self.mark)
        return max(0.0, per_unit * self.quantity)

    @property
    def unrealized(self) -> float:
        s = 1 if self.direction == "long" else -1
        return s * (self.mark - self.entry) * self.quantity


@dataclass
class PortfolioState:
    equity: float
    cash: float
    peak_equity: float
    day_start_equity: float
    positions: list[OpenPosition]
    kill_switch: dict[str, Any]
    as_of: datetime
    warnings: list[str] = field(default_factory=list)
    realized_pnl: float = 0.0

    @property
    def open_risk(self) -> float:
        return sum(p.risk for p in self.positions)

    @property
    def gross_exposure(self) -> float:
        return sum(p.notional for p in self.positions)

    @property
    def day_pnl_pct(self) -> float:
        return (self.equity / self.day_start_equity - 1) * 100 if self.day_start_equity > 0 else 0.0

    @property
    def drawdown_pct(self) -> float:
        return (self.equity / self.peak_equity - 1) * 100 if self.peak_equity > 0 else 0.0

    def summary(self) -> dict[str, Any]:
        eq = self.equity
        return {"equity": round(eq, 2), "cash": round(self.cash, 2), "peak_equity": round(self.peak_equity, 2),
                "day_start_equity": round(self.day_start_equity, 2), "day_pnl_pct": round(self.day_pnl_pct, 4),
                "drawdown_pct": round(self.drawdown_pct, 4), "open_positions": len(self.positions),
                "open_risk": round(self.open_risk, 2),
                "open_risk_pct": round(self.open_risk / eq * 100, 4) if eq > 0 else None,
                "gross_exposure": round(self.gross_exposure, 2),
                "gross_exposure_pct": round(self.gross_exposure / eq * 100, 4) if eq > 0 else None,
                "kill_switch": self.kill_switch.get("active", False), "as_of": self.as_of.isoformat(),
                "warnings": self.warnings}


@dataclass
class Check:
    rule: str
    passed: bool
    message: str
    value: Any = None
    limit: Any = None
    blocking: bool = True


@dataclass
class Decision:
    approved: bool
    quantity: float
    notional: float
    risk_amount: float
    risk_pct: float
    checks: list[Check]
    sizing: dict[str, Any]

    @property
    def reasons(self) -> list[str]:
        return [c.message for c in self.checks if c.blocking and not c.passed]

    def as_dict(self) -> dict[str, Any]:
        return {"approved": self.approved, "quantity": self.quantity, "notional": self.notional,
                "risk_amount": self.risk_amount, "risk_pct": self.risk_pct, "reasons": self.reasons,
                "checks": [asdict(c) for c in self.checks], "sizing": self.sizing}


def floor_to_step(qty: float, step: float) -> float:
    if qty <= 0 or not math.isfinite(qty):
        return 0.0
    n = math.floor(qty / step + 1e-9)
    return round(n * step, 10)


def breach_checks(state: PortfolioState, limits: RiskLimits) -> list[Check]:
    """Account-level rules that also trigger the kill switch when breached."""
    return [
        Check("daily_loss", state.day_pnl_pct > -limits.max_daily_loss_pct,
              f"day P&L {state.day_pnl_pct:.2f}% (limit -{limits.max_daily_loss_pct}%)",
              round(state.day_pnl_pct, 4), -limits.max_daily_loss_pct),
        Check("max_drawdown", state.drawdown_pct > -limits.max_drawdown_pct,
              f"drawdown {state.drawdown_pct:.2f}% from peak (limit -{limits.max_drawdown_pct}%)",
              round(state.drawdown_pct, 4), -limits.max_drawdown_pct),
    ]


def evaluate(p: Proposal, state: PortfolioState, limits: RiskLimits,
             correlations: dict[int, float | None] | None = None, trading_mode: str = "paper") -> Decision:
    """Evaluate a proposed NEW position. `correlations` maps open position id ->
    return correlation with the proposed instrument (None = unknown)."""
    correlations = correlations or {}
    checks: list[Check] = []
    add = checks.append
    eq = state.equity

    ks = state.kill_switch or {}
    add(Check("kill_switch", not ks.get("active", False),
              f"kill switch active: {ks.get('reason')}" if ks.get("active") else "kill switch off"))
    add(Check("paper_mode", trading_mode == "paper", f"trading mode {trading_mode}"))
    add(Check("equity_positive", eq > 0, f"equity {eq:.2f}", round(eq, 2), "> 0"))
    add(Check("direction", p.direction in ("long", "short"), f"direction {p.direction}"))
    add(Check("entry_price", p.entry is not None and p.entry > 0 and math.isfinite(p.entry), f"entry {p.entry}"))

    # Stop-loss is mandatory, must be on the losing side and not absurdly far.
    stop_ok, stop_msg, dist = False, "no stop-loss", 0.0
    if p.stop_loss is not None and p.entry and p.entry > 0:
        dist = (p.entry - p.stop_loss) * p.sign
        dist_pct = dist / p.entry * 100
        if dist <= 0:
            stop_msg = f"stop {p.stop_loss} is on the wrong side of entry {p.entry} for a {p.direction}"
        elif dist_pct > limits.max_stop_distance_pct:
            stop_msg = f"stop distance {dist_pct:.2f}% > {limits.max_stop_distance_pct}%"
        else:
            stop_ok, stop_msg = True, f"stop distance {dist_pct:.3f}% of entry"
    add(Check("stop_loss", stop_ok, stop_msg, round(dist, 10) if dist else None, f"<= {limits.max_stop_distance_pct}%"))
    if p.take_profit is not None and p.entry:
        tp_ok = (p.take_profit - p.entry) * p.sign > 0
        add(Check("take_profit", tp_ok, f"take-profit {p.take_profit} {'beyond' if tp_ok else 'NOT beyond'} entry"))

    checks.extend(breach_checks(state, limits))
    add(Check("open_positions", len(state.positions) < limits.max_open_positions,
              f"{len(state.positions)} open (limit {limits.max_open_positions})",
              len(state.positions), limits.max_open_positions))
    dup = [x.position_id for x in state.positions if x.provider == p.provider and x.symbol == p.symbol]
    add(Check("no_duplicate", not dup, f"already open on {p.provider}:{p.symbol} (position {dup})" if dup
              else "no open position on this instrument"))

    # Correlation: same-direction exposure to correlated instruments. A position
    # in the opposite direction of a positively correlated one is a hedge.
    # Unknown correlation is counted as correlated (fail-safe).
    correlated, unknown = [], []
    for x in state.positions:
        c = correlations.get(x.position_id)
        if c is None:
            unknown.append(x.position_id)
            correlated.append(x.position_id)
            continue
        same = 1 if x.direction == p.direction else -1
        if c * same >= limits.correlation_threshold:
            correlated.append(x.position_id)
    add(Check("correlation", len(correlated) < limits.max_correlated_positions,
              f"{len(correlated)} correlated open position(s) (|rho|>={limits.correlation_threshold}, same direction; "
              f"{len(unknown)} with unknown correlation counted as correlated; limit {limits.max_correlated_positions})",
              len(correlated), limits.max_correlated_positions))

    # Sizing.
    per_trade = eq * limits.max_risk_per_trade_pct / 100
    total_left = eq * limits.max_total_risk_pct / 100 - state.open_risk
    add(Check("total_risk", total_left > 0,
              f"open risk {state.open_risk:.2f} of budget {eq * limits.max_total_risk_pct / 100:.2f}",
              round(state.open_risk, 2), round(eq * limits.max_total_risk_pct / 100, 2)))
    gross_left = eq * limits.max_gross_exposure_pct / 100 - state.gross_exposure
    add(Check("gross_exposure", gross_left > 0,
              f"gross exposure {state.gross_exposure:.2f} of {eq * limits.max_gross_exposure_pct / 100:.2f}",
              round(state.gross_exposure, 2), round(eq * limits.max_gross_exposure_pct / 100, 2)))

    # Costs: the risk budget must cover the stop distance PLUS expected
    # round-trip fees and slippage, otherwise "1% risk" would really be more.
    cost_unit = round_trip_cost_per_unit(p.entry, p.asset_class) if p.entry and p.entry > 0 else 0.0
    if stop_ok:
        share = cost_unit / dist * 100
        add(Check("costs_vs_risk", share <= limits.max_cost_to_risk_pct,
                  f"expected round-trip costs {share:.1f}% of the stop distance (limit {limits.max_cost_to_risk_pct}%)",
                  round(share, 2), limits.max_cost_to_risk_pct))

    qty = 0.0
    sizing: dict[str, Any] = {"per_trade_risk": round(per_trade, 2), "total_risk_left": round(total_left, 2),
                              "gross_exposure_left": round(gross_left, 2)}
    if stop_ok and eq > 0:
        risk_budget = max(0.0, min(per_trade, total_left))
        caps = {"risk": risk_budget / (dist + cost_unit),
                "position_notional": eq * limits.max_position_notional_pct / 100 / p.entry,
                "gross_exposure": max(0.0, gross_left) / p.entry}
        binding = min(caps, key=caps.get)
        step = LOT_STEP.get(p.asset_class, 1.0)
        qty = floor_to_step(caps[binding], step)
        sizing.update({"stop_distance": round(dist, 10), "cost_per_unit": round(cost_unit, 10),
                       "risk_budget": round(risk_budget, 2),
                       "qty_caps": {k: round(v, 8) for k, v in caps.items()}, "binding_cap": binding,
                       "lot_step": step})
        add(Check("size", qty > 0, f"quantity {qty} (binding cap: {binding}, lot step {step})", qty, f">= {step}"))
    else:
        add(Check("size", False, "cannot size without a valid stop and positive equity"))

    approved = all(c.passed for c in checks if c.blocking)
    if not approved:
        qty = 0.0
    risk_amount = qty * (dist + cost_unit) if approved else 0.0  # loss at the stop, costs included
    notional = qty * p.entry if approved else 0.0
    return Decision(approved, qty, round(notional, 2), round(risk_amount, 2),
                    round(risk_amount / eq * 100, 4) if eq > 0 else 0.0, checks, sizing)
