"""Common shape of connectors."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from audit.engine.values import parse_date, parse_number


@dataclass
class Pull:
    """One answer of an external system: the original bytes and the records read from them."""
    name: str
    dataset: str
    raw: bytes
    ext: str
    records: list[dict[str, Any]] = field(default_factory=list)
    at: date | None = None  # balances: the complete state of the system on this day


class Connector(ABC):
    system: str
    datasets: dict[str, str]

    @abstractmethod
    async def test(self) -> str: ...

    @abstractmethod
    def pull(self, dataset: str, start: date, end: date) -> AsyncIterator[Pull]: ...

    async def __aenter__(self) -> Connector:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None


def num(v: Any) -> Decimal | None:
    """Systems write numbers with a decimal point: "1.250" is one and a quarter here, never 1250."""
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):
        return Decimal(v.strip())
    return parse_number(v)


def iso_date(v: Any) -> date | None:
    return parse_date(v)
