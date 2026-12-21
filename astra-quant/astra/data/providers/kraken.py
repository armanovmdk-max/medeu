"""Kraken public market data (spot). No API key, no trading endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from astra.core.clock import utc_now
from astra.data.base import ProviderAdapter
from astra.data.http import ProviderError, ProviderHttp
from astra.data.providers._util import dec, from_s, split_pair
from astra.data.schemas import (
    TIMEFRAMES, InstrumentSpec, NormalizedCandle, NormalizedQuote, check_timeframe,
)
from astra.data.ws import WsState, ws_messages
from astra.db.models import AssetClass

INTERVALS = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
# Kraken's REST API spells some assets differently from the market convention.
TO_KRAKEN = {"BTC": "XBT", "DOGE": "XDG"}


class KrakenAdapter(ProviderAdapter):
    name = "kraken"
    asset_classes = (AssetClass.crypto,)
    supports_websocket = True
    health_endpoint = "/0/public/SystemStatus"

    def __init__(self, http: ProviderHttp, ws_url: str = "wss://ws.kraken.com/v2"):
        super().__init__(http)
        self.ws_url = ws_url
        self.ws_state = WsState()

    def instrument(self, symbol: str) -> InstrumentSpec:
        base, quote = split_pair(symbol)
        rest = f"{TO_KRAKEN.get(base, base)}{TO_KRAKEN.get(quote, quote)}"
        return InstrumentSpec(f"{base}/{quote}", rest, AssetClass.crypto, base, quote)

    async def _public(self, path: str, params: dict, cache_ttl: float = 0) -> Any:
        data, _ = await self._require().get_json(path, params, cache_ttl=cache_ttl)
        if data.get("error"):
            raise ProviderError(self.name, f"{path}: {data['error']}")
        result = data.get("result")
        if result is None:
            raise ProviderError(self.name, f"{path}: missing result")
        return result

    async def _ping(self) -> tuple[int, float]:
        result = await self._public(self.health_endpoint, {})
        if result.get("status") != "online":
            raise ProviderError(self.name, f"exchange status {result.get('status')!r}")
        return 200, self._require().stats.last_latency_ms or 0.0

    async def fetch_candles(self, symbol: str, timeframe: str, limit: int = 200) -> list[NormalizedCandle]:
        spec = self.instrument(symbol)
        check_timeframe(timeframe)
        result = await self._public("/0/public/OHLC",
                                    {"pair": spec.provider_symbol, "interval": INTERVALS[timeframe]},
                                    cache_ttl=10)
        rows = next((v for k, v in result.items() if k != "last"), None)
        if rows is None:
            raise ProviderError(self.name, "OHLC payload without data")
        step = TIMEFRAMES[timeframe]
        now = utc_now()
        out = []
        for r in rows[-limit:]:
            t = from_s(r[0])
            out.append(NormalizedCandle(
                provider=self.name, symbol=spec.symbol, timeframe=timeframe, open_time=t,
                open=dec(r[1], self.name, "open"), high=dec(r[2], self.name, "high"),
                low=dec(r[3], self.name, "low"), close=dec(r[4], self.name, "close"),
                volume=dec(r[6], self.name, "volume"), is_closed=t + step <= now,
                source=f"{self.name}:/0/public/OHLC"))
        return out

    async def fetch_quote(self, symbol: str) -> NormalizedQuote:
        spec = self.instrument(symbol)
        result = await self._public("/0/public/Ticker", {"pair": spec.provider_symbol}, cache_ttl=1)
        t = next(iter(result.values()))
        # The REST ticker has no timestamp: the receive time is recorded and labelled as such.
        return NormalizedQuote(self.name, spec.symbol, dec(t["b"][0], self.name, "bid"),
                               dec(t["a"][0], self.name, "ask"), dec(t["c"][0], self.name, "last"),
                               utc_now(), "received", f"{self.name}:/0/public/Ticker")

    async def stream_quotes(self, symbols: list[str]) -> AsyncIterator[NormalizedQuote]:
        wanted = {self.instrument(s).symbol for s in symbols}
        sub = {"method": "subscribe", "params": {"channel": "ticker", "symbol": sorted(wanted)}}
        async for msg in ws_messages(self.ws_url, lambda: [sub], state=self.ws_state):
            if not isinstance(msg, dict) or msg.get("channel") != "ticker":
                continue
            for d in msg.get("data", []):
                if d.get("symbol") in wanted:
                    yield NormalizedQuote(self.name, d["symbol"], dec(d["bid"], self.name, "bid"),
                                          dec(d["ask"], self.name, "ask"),
                                          dec(d["last"], self.name, "last"), utc_now(), "received",
                                          f"{self.name}:ws:ticker")
