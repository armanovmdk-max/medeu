"""Trading-cost assumptions shared by the backtester, the Risk Engine and the
paper broker, so all three price a trade the same way.

commission: fraction of notional per side. spread: fraction of price
(backtests pay it on entry). slippage_bps: market-order slippage in basis
points per side (paper fills and stop exits).
"""

from __future__ import annotations

COSTS: dict[str, dict[str, float]] = {
    "crypto": {"commission": 0.001, "spread": 0.0002},
    "forex": {"commission": 0.00002, "spread": 0.0001},
    "commodity": {"commission": 0.0001, "spread": 0.0003},
    "stock": {"commission": 0.0005, "spread": 0.0002},
    "etf": {"commission": 0.0005, "spread": 0.0001},
}
SLIPPAGE_BPS: dict[str, float] = {"crypto": 2.0, "forex": 0.5, "stock": 2.0, "etf": 1.0, "commodity": 3.0}


def round_trip_cost_per_unit(price: float, asset_class: str) -> float:
    """Expected cost of entering and exiting one unit at a market order:
    commission on both sides plus slippage on both sides."""
    c = COSTS.get(asset_class, COSTS["crypto"])["commission"]
    sl = SLIPPAGE_BPS.get(asset_class, 2.0) / 10_000
    return price * 2 * (c + sl)
