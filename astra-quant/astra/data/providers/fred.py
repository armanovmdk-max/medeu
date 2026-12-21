"""FRED (Federal Reserve Economic Data): macro series, not market prices."""

from __future__ import annotations

from datetime import datetime, timezone

from astra.data.base import ProviderAdapter
from astra.data.http import ProviderError, ProviderHttp  # noqa: F401
from astra.data.providers._util import dec_or_none
from astra.data.schemas import InstrumentSpec, MacroObservation, NormalizedCandle, NormalizedQuote
from astra.db.models import AssetClass

# A starting set for the Macro Analyst; any FRED series id works.
DEFAULT_SERIES = {
    "FEDFUNDS": "Effective Federal Funds Rate",
    "DGS10": "10-Year Treasury Yield",
    "DGS2": "2-Year Treasury Yield",
    "T10Y2Y": "10Y-2Y Treasury Spread",
    "CPIAUCSL": "CPI, All Urban Consumers",
    "UNRATE": "Unemployment Rate",
    "DTWEXBGS": "Trade-Weighted US Dollar Index",
    "VIXCLS": "CBOE VIX",
}


class FredAdapter(ProviderAdapter):
    name = "fred"
    asset_classes = (AssetClass.macro,)
    requires_key = True
    health_endpoint = "/series"

    def __init__(self, http: ProviderHttp | None, api_key: str | None = None):
        super().__init__(http)
        self._key = api_key  # FRED only accepts the key as a query parameter

    def instrument(self, symbol: str) -> InstrumentSpec:
        return InstrumentSpec(symbol.upper(), symbol.upper(), AssetClass.macro)

    async def fetch_candles(self, symbol: str, timeframe: str, limit: int = 200) -> list[NormalizedCandle]:
        raise ProviderError(self.name, "FRED provides macro series, not OHLC candles")

    async def fetch_quote(self, symbol: str) -> NormalizedQuote:
        raise ProviderError(self.name, "FRED provides macro series, not quotes")

    async def fetch_series(self, series_id: str, limit: int = 100) -> list[MacroObservation]:
        sid = series_id.upper()
        data, _ = await self._require().get_json(
            "/series/observations",
            {"series_id": sid, "api_key": self._key, "file_type": "json",
             "sort_order": "desc", "limit": min(limit, 100000)},
            cache_ttl=300)
        if "observations" not in data:
            raise ProviderError(self.name, f"unexpected payload: {str(data)[:200]}")
        out = [MacroObservation(self.name, sid,
                                datetime.strptime(o["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc),
                                dec_or_none(o["value"], self.name, "value"),
                                f"{self.name}:/series/observations")
               for o in data["observations"]]
        return sorted(out, key=lambda o: o.date)

    async def _ping(self) -> tuple[int, float]:
        data, ms = await self._require().get_json(
            self.health_endpoint, {"series_id": "GDP", "api_key": self._key, "file_type": "json"})
        if "seriess" not in data:
            raise ProviderError(self.name, f"unexpected payload: {str(data)[:200]}")
        return 200, ms

