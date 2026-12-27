"""Claude API prices, USD per million tokens (first-party API, December 2026).

Used for the budget and the cost log. The invoice in the Claude Console is
the source of truth; check the table when Anthropic changes prices.
"""

from __future__ import annotations

from decimal import Decimal

PRICES_AS_OF = "2026-12"
DEFAULT_MODEL = "claude-opus-5-6"
# model prefix -> (input, output, cache read, cache write 5m)
_P = {
    "claude-fable-5-2": (8, 40, "0.2", 10), "claude-fable-5": (10, 50, 1, "12.5"),
    "claude-opus-5-6": (4, 20, "0.2", 5), "claude-opus-5-5": (4, 20, "0.2", 5), "claude-opus-5": (5, 25, "0.5", "6.25"),
    "claude-opus-4": (5, 25, "0.5", "6.25"),
    "claude-sonnet-5": (2, 10, "0.1", "2.5"), "claude-sonnet-4": (3, 15, "0.3", "3.75"),
    "claude-haiku-5-5": ("0.5", "2.5", "0.05", "0.625"),  # rate for prompts over 100K: the safe side for a budget
    "claude-haiku-4": (1, 5, "0.1", "1.25"),
}
_HIGHEST = (10, 50, 1, "12.5")
# Models for which the API can re-run a declined request on another Claude model.
FALLBACK_MODELS = ("claude-fable-5", "claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6")


def price(model: str) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """An unknown model is priced at the highest known rate, so a budget is never exceeded silently."""
    key = max((k for k in _P if model.startswith(k)), key=len, default=None)
    return tuple(Decimal(str(x)) for x in (_P[key] if key else _HIGHEST))  # type: ignore[return-value]


def cost(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> Decimal:
    pi, po, pr, pw = price(model)
    return (pi * inp + po * out + pr * cache_read + pw * cache_write) / Decimal(1_000_000)
