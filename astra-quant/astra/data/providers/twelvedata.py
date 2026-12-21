"""Twelve Data: Forex, stocks, ETFs, commodities. Requires an API key, sent
in the Authorization header so it never appears in URLs or logs."""

from __future__ import annotations

from datetime import datetime, timezone

from astra.core.clock import utc_now
from astra.data.base import ProviderAdapter
from astra.data.http import ProviderError
from astra.data.providers._util import dec, dec_or_none, from_s
from astra.data.schemas import (
    TIMEFRAMES, InstrumentSpec, NormalizedCandle, NormalizedQuote, check_timeframe,
)
from astra.db.models import AssetClass

INTERVALS = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h",
             "4h": "4h", "1d": "1day"}
COMMODITY_BASES = {"XAU", "XAG", "XPT", "XPD", "WTI", "BRENT", "NG", "XCU"}
KNOWN_ETFS = {"SPY", "QQQ", "IWM", "DIA", "VTI", "VOO", "GLD", "SLV", "TLT", "IEF", "HYG",
              "LQD", "EEM", "EFA", "XLE", "XLF", "XLK", "XLV", "USO", "UNG", "ARKK", "SMH"}


def classify(symbol: str) -> AssetClass:
    if "/" in symbol:
        base = symbol.split("/")[0].upper()
        return AssetClass.commodity if base in COMMODITY_BASES else AssetClass.forex
    return AssetClass.etf if symbol.upper() in KNOWN_ETFS else AssetClass.stock


def _parse_dt(s: str) -> datetime:
    fmt = "%Y-%m-%d %H:%M:%S" if " " in s else "%Y-%m-%d"
    return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)


class TwelveDataAdapter(ProviderAdapter):
    name = "twelvedata"
    asset_classes = (AssetClass.forex, AssetClass.stock, AssetClass.etf, AssetClass.commodity)
    requires_key = True
    health_endpoint = "/api_usage"
    aligned_candles = False  # equity sessions open at :30

    def instrument(self, symbol: str) -> InstrumentSpec:
        s = symbol.upper()
        ac = classify(s)
        base, quote = (s.split("/") + [None])[:2] if "/" in s else (s, None)
        return InstrumentSpec(s, s, ac, base, quote)

    def _check(self, data: dict, path: str) -> dict:
        if isinstance(data, dict) and data.get("status") == "error":
            raise ProviderError(self.name, f"{path}: {data.get('code')} {data.get('message', '')[:200]}",
                                data.get("code"))
        return data

    async def fetch_candles(self, symbol: str, timeframe: str, limit: int = 200) -> list[NormalizedCandle]:
        spec = self.instrument(symbol)
        check_timeframe(timeframe)
        data, _ = await self._require().get_json(
            "/time_series",
            {"symbol": spec.provider_symbol, "interval": INTERVALS[timeframe],
             "outputsize": min(limit, 5000), "timezone": "UTC", "order": "ASC"},
            cache_ttl=30)
        self._check(data, "/time_series")
        step = TIMEFRAMES[timeframe]
        now = utc_now()
        out = []
        for v in data.get("values", []):
            t = _parse_dt(v["datetime"])
            out.append(NormalizedCandle(
                provider=self.name, symbol=spec.symbol, timeframe=timeframe, open_time=t,
                open=dec(v["open"], self.name, "open"), high=dec(v["high"], self.name, "high"),
                low=dec(v["low"], self.name, "low"), close=dec(v["close"], self.name, "close"),
                volume=dec_or_none(v.get("volume"), self.name, "volume"),
                is_closed=t + step <= now, source=f"{self.name}:/time_series"))
        return out

    async def fetch_quote(self, symbol: str) -> NormalizedQuote:
        spec = self.instrument(symbol)
        data, _ = await self._require().get_json("/quote", {"symbol": spec.provider_symbol},
                                                 cache_ttl=5)
        self._check(data, "/quote")
        ts = data.get("last_quote_at") or data.get("timestamp")
        if ts is None:
            raise ProviderError(self.name, "/quote without timestamp")
        return NormalizedQuote(self.name, spec.symbol, None, None, dec(data["close"], self.name, "close"),
                               from_s(ts), "exchange", f"{self.name}:/quote")

    async def _ping(self) -> tuple[int, float]:
        data, ms = await self._require().get_json(self.health_endpoint)
        self._check(data, self.health_endpoint)
        return 200, ms
