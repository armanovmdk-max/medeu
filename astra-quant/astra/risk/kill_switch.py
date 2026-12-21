"""Persistent kill switch.

When active, the Risk Engine rejects every new position and the order guard
refuses every opening order; exits (reduce-only) stay possible. Anyone,
including agents and the automatic breach monitor, may ACTIVATE it. Only
a user may deactivate it, with a reason and an explicit confirmation.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from astra.core.clock import utc_now
from astra.db.models import RiskEvent, SystemState
from astra.db.session import session_scope
from astra.services.audit import audit

KEY = "kill_switch"
CONFIRM_PHRASE = "RESUME"
OFF: dict[str, Any] = {"active": False, "reason": None, "actor": None, "since": None}


class KillSwitchError(PermissionError):
    pass


def state() -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(SystemState, KEY)
        return dict(row.value) if row else dict(OFF)


def state_via(conn: Connection) -> dict[str, Any]:
    """Read inside an ongoing flush/transaction (used by the order guard)."""
    v = conn.execute(select(SystemState.value).where(SystemState.key == KEY)).scalar()
    return dict(v) if v else dict(OFF)


def _write(value: dict[str, Any]) -> None:
    with session_scope() as s:
        row = s.get(SystemState, KEY)
        if row is None:
            s.add(SystemState(key=KEY, value=value))
        else:
            row.value = value


def activate(reason: str, actor: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    cur = state()
    if cur["active"]:
        return cur  # already on: keep the original reason and time
    value = {"active": True, "reason": reason, "actor": actor, "since": utc_now().isoformat()}
    _write(value)
    with session_scope() as s:
        s.add(RiskEvent(rule="kill_switch", severity="critical", blocked=True,
                        message=f"kill switch ACTIVATED by {actor}: {reason}", details=details or {}))
    audit("kill_switch_activated", actor=actor, entity="risk", entity_id=KEY, level="critical",
          details={"reason": reason, **(details or {})})
    return value


def deactivate(reason: str, actor: str, confirm: str) -> dict[str, Any]:
    if actor != "user":
        raise KillSwitchError("only a user can deactivate the kill switch")
    if confirm != CONFIRM_PHRASE:
        raise KillSwitchError(f"confirmation phrase must be exactly {CONFIRM_PHRASE!r}")
    if not reason or len(reason.strip()) < 3:
        raise KillSwitchError("a reason is required")
    cur = state()
    if not cur["active"]:
        return cur
    _write(dict(OFF))
    with session_scope() as s:
        s.add(RiskEvent(rule="kill_switch", severity="warning", blocked=False,
                        message=f"kill switch deactivated by {actor}: {reason}",
                        details={"was": cur}))
    audit("kill_switch_deactivated", actor=actor, entity="risk", entity_id=KEY, level="warning",
          details={"reason": reason, "was": cur})
    return dict(OFF)
