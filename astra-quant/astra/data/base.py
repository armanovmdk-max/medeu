"""Provider adapter interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime

from astra.core.clock import utc_now
from astra.data.http import ProviderError, ProviderHttp
from astra.data.schemas import InstrumentSpec, NormalizedCandle, NormalizedQuote
from astra.db.models import AssetClass


@dataclass
class HealthResult:
    provider: str
    status: str  # up | down | degraded | unconfigured
    endpoint: str
    http_status: int | None
    latency_ms: float | None
    error: str | None
    checked_at: datetime

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        d["checked_at"] = self.checked_at.isoformat()
        return d


class NotConfigured(ProviderError):
    pass


class ProviderAdapter(ABC):
    name: str
    asset_classes: tuple[AssetClass, ...]
    requires_key: bool = False
    supports_websocket: bool = False
    health_endpoint: str = "/"
    # Whether candle open times are expected on exact timeframe boundaries.
    aligned_candles: bool = True

    def __init__(self, http: ProviderHttp | None):
        self.http = http

    @property
    def configured(self) -> bool:
        return self.http is not None

    def _require(self) -> ProviderHttp:
        if self.http is None:
            raise NotConfigured(self.name, "no API key configured")
        return self.http

    @abstractmethod
    def instrument(self, symbol: str) -> InstrumentSpec:
        """Map a canonical symbol to the provider's spelling."""

    @abstractmethod
    async def fetch_candles(self, symbol: str, timeframe: str, limit: int = 200) -> list[NormalizedCandle]:
        ...

    @abstractmethod
    async def fetch_quote(self, symbol: str) -> NormalizedQuote:
        ...

    async def stream_quotes(self, symbols: list[str]) -> AsyncIterator[NormalizedQuote]:
        raise NotImplementedError(f"{self.name} has no WebSocket stream")
        yield  # pragma: no cover

    async def _ping(self) -> tuple[int, float]:
        """Cheapest authenticated-or-public call proving the API works."""
        _, ms = await self._require().get_json(self.health_endpoint)
        return 200, ms

    async def health_check(self) -> HealthResult:
        endpoint = f"{self.http.base_url if self.http else ''}{self.health_endpoint}"
        if not self.configured:
            return HealthResult(self.name, "unconfigured", endpoint, None, None,
                                "no API key configured", utc_now())
        try:
            status, ms = await self._ping()
            return HealthResult(self.name, "up", endpoint, status, round(ms, 1), None, utc_now())
        except ProviderError as e:
            state = "degraded" if e.status == 429 else "down"
            return HealthResult(self.name, state, endpoint, e.status, None, str(e)[:500], utc_now())
        except Exception as e:  # never let a health check crash the caller
            return HealthResult(self.name, "down", endpoint, None, None,
                                f"{type(e).__name__}: {e}"[:500], utc_now())

    async def aclose(self) -> None:
        if self.http:
            await self.http.aclose()
