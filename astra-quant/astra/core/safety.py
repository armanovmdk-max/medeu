"""Paper-trading guard.

Every code path that could create an order must call ``assert_paper_mode``.
On top of this, the database enforces ``mode = 'paper'`` with CHECK
constraints on orders, positions and trades.
"""

from __future__ import annotations

from astra.core.config import get_settings


class LiveTradingForbidden(RuntimeError):
    pass


def assert_paper_mode(mode: str = "paper") -> None:
    if mode != "paper" or get_settings().trading_mode != "paper":
        raise LiveTradingForbidden("Only paper trading is allowed in this build.")
