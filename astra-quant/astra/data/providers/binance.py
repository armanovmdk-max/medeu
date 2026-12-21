"""Binance public market data (spot). No API key, no trading endpoints.

Default base URL is data-api.binance.vision, Binance's official public
market-data host; api.binance.com refuses some regions with HTTP 451.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from astra.core.clock import utc_now
from astra.data.base import ProviderAdapter
from astra.data.http import ProviderError, ProviderHttp
from astra.data.providers._util import dec, from_ms, split_pair
from astra.data.schemas import InstrumentSpec, NormalizedCandle, NormalizedQuote, check_timeframe
from astra.data.ws import WsState, ws_messages
from astra.db.models import AssetClass

INTERVALS = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1h", "4h": "4h", "1d": "1d"}


class BinanceAdapter(ProviderAdapter):
    name = "binance"
    asset_classes = (AssetClass.crypto,)
    supports_websocket = True
    health_endpoint = "/api/v3/ping"

    def __init__(self, http: ProviderHttp, ws_url: str = "wss://data-stream.binance.vision"):
        super().__init__(http)
        self.ws_url = ws_url.rstrip("/")
        self.ws_state = WsState()

    def instrument(self, symbol: str) -> InstrumentSpec:
        base, quote = split_pair(symbol)
        return InstrumentSpec(f"{base}/{quote}", f"{base}{quote}", AssetClass.crypto, base, quote)

    async def fetch_candles(self, symbol: str, timeframe: str, limit: int = 200,
                            end_time_ms: int | None = None) -> list[NormalizedCandle]:
        """Most recent `limit` (<= 1000) klines, or those ending at `end_time_ms`."""
        spec = self.instrument(symbol)
        check_timeframe(timeframe)
        data, _ = await self._require().get_json(
            "/api/v3/klines",
            {"symbol": spec.provider_symbol, "interval": INTERVALS[timeframe], "limit": min(limit, 1000),
             "endTime": end_time_ms},
            cache_ttl=10)
        if not isinstance(data, list):
            raise ProviderError(self.name, f"unexpected klines payload: {str(data)[:200]}")
        now_ms = utc_now().timestamp() * 1000
        return [
            NormalizedCandle(
                provider=self.name, symbol=spec.symbol, timeframe=timeframe,
                open_time=from_ms(k[0]), open=dec(k[1], self.name, "open"),
                high=dec(k[2], self.name, "high"), low=dec(k[3], self.name, "low"),
                close=dec(k[4], self.name, "close"), volume=dec(k[5], self.name, "volume"),
                is_closed=k[6] < now_ms, source=f"{self.name}:/api/v3/klines")
            for k in data
        ]

    async def fetch_quote(self, symbol: str) -> NormalizedQuote:
        spec = self.instrument(symbol)
        data, _ = await self._require().get_json("/api/v3/ticker/bookTicker",
                                                 {"symbol": spec.provider_symbol}, cache_ttl=1)
        # bookTicker carries no timestamp: the receive time is recorded and labelled as such.
        return NormalizedQuote(self.name, spec.symbol, dec(data["bidPrice"], self.name, "bid"),
                               dec(data["askPrice"], self.name, "ask"), None, utc_now(), "received",
                               f"{self.name}:/api/v3/ticker/bookTicker")

    async def fetch_agg_trades(self, symbol: str, limit: int = 1000) -> list[dict]:
        """Recent aggregated trades: price, qty, time and which side was the
        aggressor (isBuyerMaker=True means a seller hit the bid)."""
        spec = self.instrument(symbol)
        data, _ = await self._require().get_json("/api/v3/aggTrades",
                                                 {"symbol": spec.provider_symbol, "limit": min(limit, 1000)})
        if not isinstance(data, list):
            raise ProviderError(self.name, f"unexpected aggTrades payload: {str(data)[:200]}")
        return [{"price": dec(t["p"], self.name, "price"), "qty": dec(t["q"], self.name, "qty"),
                 "time": from_ms(t["T"]), "aggressor": "sell" if t["m"] else "buy"} for t in data]

    async def stream_quotes(self, symbols: list[str]) -> AsyncIterator[NormalizedQuote]:
        specs = {self.instrument(s).provider_symbol: self.instrument(s) for s in symbols}
        streams = "/".join(f"{p.lower()}@bookTicker" for p in specs)
        async for msg in ws_messages(f"{self.ws_url}/stream?streams={streams}", state=self.ws_state):
            d = msg.get("data") if isinstance(msg, dict) else None
            if not d or d.get("s") not in specs:
                continue
            yield NormalizedQuote(self.name, specs[d["s"]].symbol, dec(d["b"], self.name, "bid"),
                                  dec(d["a"], self.name, "ask"), None, utc_now(), "received",
                                  f"{self.name}:ws:bookTicker")
