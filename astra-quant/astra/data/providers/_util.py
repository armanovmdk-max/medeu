from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from astra.data.http import ProviderError


def dec(value, provider: str, field: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError) as e:
        raise ProviderError(provider, f"invalid number in {field}: {value!r}") from e
    if not d.is_finite():
        raise ProviderError(provider, f"non-finite number in {field}: {value!r}")
    return d


def dec_or_none(value, provider: str, field: str) -> Decimal | None:
    return None if value in (None, "", ".") else dec(value, provider, field)


def from_ms(ms: int | float) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def from_s(s: int | float) -> datetime:
    return datetime.fromtimestamp(float(s), tz=timezone.utc)


def parse_rfc3339(s: str) -> datetime:
    """Parse RFC3339 incl. nanosecond fractions (Alpaca) into aware UTC."""
    s = s.replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        frac, tz = rest[:-6], rest[-6:]
        s = f"{head}.{frac[:6].ljust(6, '0')}{tz}"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def split_pair(symbol: str) -> tuple[str, str]:
    if "/" not in symbol:
        raise ValueError(f"expected a BASE/QUOTE pair, got {symbol!r}")
    base, quote = symbol.upper().split("/", 1)
    return base, quote
