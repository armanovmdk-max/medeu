"""Database-level enforcement: no code path can open a position without
the Risk Engine. Every Order insert passes through this hook.

An opening order needs a risk decision that is approved, unexpired, unused,
for the same instrument and side, with quantity <= the approved quantity and
a stop at least as tight. The kill switch blocks every opening order.
Reduce-only orders (exits) are always allowed: closing risk is never blocked.
"""

from __future__ import annotations

from sqlalchemy import event, select, update

from astra.core.clock import utc_now
from astra.core.safety import LiveTradingForbidden
from astra.db.models import Direction, Order, RiskDecision, Side
from astra.risk import kill_switch


class RiskViolation(PermissionError):
    pass


@event.listens_for(Order, "before_insert")
def _guard_order(mapper, conn, o: Order) -> None:  # noqa: ARG001
    if (o.mode or "paper") != "paper":
        raise LiveTradingForbidden("only paper orders are allowed")
    if o.reduce_only:
        return
    if kill_switch.state_via(conn)["active"]:
        raise RiskViolation("kill switch is active: opening orders are refused")
    if o.risk_decision_id is None:
        raise RiskViolation("opening order without a Risk Engine decision")
    d = conn.execute(select(RiskDecision).where(RiskDecision.id == o.risk_decision_id)).mappings().first()
    if d is None:
        raise RiskViolation(f"risk decision {o.risk_decision_id} does not exist")
    why = []
    if not d["approved"]:
        why.append("decision was not approved")
    if d["consumed_at"] is not None:
        why.append("decision already used")
    if d["expires_at"] <= utc_now():
        why.append("decision expired")
    if d["instrument_id"] != o.instrument_id:
        why.append("instrument differs from the approved one")
    want = Side.buy if d["direction"] == Direction.long else Side.sell
    if o.side != want:
        why.append(f"side {o.side} does not open the approved {d['direction']}")
    if d["quantity"] is None or o.quantity > d["quantity"]:
        why.append(f"quantity {o.quantity} exceeds approved {d['quantity']}")
    if o.stop_loss is None:
        why.append("order has no stop-loss")
    elif d["stop_loss"] is not None:
        looser = o.stop_loss < d["stop_loss"] if want == Side.buy else o.stop_loss > d["stop_loss"]
        if looser:
            why.append(f"stop {o.stop_loss} is looser than approved {d['stop_loss']}")
    if why:
        raise RiskViolation(f"order refused by Risk Engine guard: {'; '.join(why)}")
    conn.execute(update(RiskDecision).where(RiskDecision.id == d["id"]).values(consumed_at=utc_now()))
