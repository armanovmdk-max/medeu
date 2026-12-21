"""Alpaca Market Data (US stocks & ETFs, IEX feed). Market data only:
this adapter has no access to Alpaca's trading API."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

from astra.core.clock import utc_now
from astra.data.base import ProviderAdapter
from astra.data.http import ProviderError, ProviderHttp
from astra.data.providers._util import dec, parse_rfc3339
from astra.data.providers.twelvedata import KNOWN_ETFS
from astra.data.schemas import (
    TIMEFRAMES, InstrumentSpec, NormalizedCandle, NormalizedQuote, check_timeframe,
)
from astra.data.ws import WsState, ws_messages
from astra.db.models import AssetClass

INTERVALS = {"1m": "1Min", "5m": "5Min", "15m": "15Min", "30m": "30Min", "1h": "1Hour",
             "4h": "4Hour", "1d": "1Day"}


class AlpacaAdapter(ProviderAdapter):
    name = "alpaca"
    asset_classes = (AssetClass.stock, AssetClass.etf)
    requires_key = True
    supports_websocket = True
    health_endpoint = "/v2/stocks/SPY/quotes/latest"
    aligned_candles = False

    def __init__(self, http: ProviderHttp | None, feed: str = "iex", key_id: str | None = None,
                 secret: str | None = None, ws_url: str = "wss://stream.data.alpaca.markets/v2"):
        super().__init__(http)
        self.feed = feed
        self._key_id, self._secret = key_id, secret
        self.ws_url = f"{ws_url.rstrip('/')}/{feed}"
        self.ws_state = WsState()

    def instrument(self, symbol: str) -> InstrumentSpec:
        s = symbol.upper()
        if "/" in s:
            raise ValueError("Alpaca adapter serves US stocks/ETFs; use a ticker such as AAPL")
        return InstrumentSpec(s, s, AssetClass.etf if s in KNOWN_ETFS else AssetClass.stock)

    async def fetch_candles(self, symbol: str, timeframe: str, limit: int = 200) -> list[NormalizedCandle]:
        spec = self.instrument(symbol)
        check_timeframe(timeframe)
        step = TIMEFRAMES[timeframe]
        # The market trades ~6.5 h/day, 5 days/week: look back far enough to get `limit` bars.
        lookback = step * limit * (1 if step >= timedelta(days=1) else 4) * 1.5 + timedelta(days=4)
        now = utc_now()
        data, _ = await self._require().get_json(
            "/v2/stocks/bars",
            {"symbols": spec.provider_symbol, "timeframe": INTERVALS[timeframe],
             "start": (now - lookback).strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": min(limit, 10000),
             "feed": self.feed, "adjustment": "raw", "sort": "desc"},
            cache_ttl=30)
        bars = (data.get("bars") or {}).get(spec.provider_symbol, [])
        out = []
        for b in reversed(bars):
            t = parse_rfc3339(b["t"])
            out.append(NormalizedCandle(
                provider=self.name, symbol=spec.symbol, timeframe=timeframe, open_time=t,
                open=dec(b["o"], self.name, "open"), high=dec(b["h"], self.name, "high"),
                low=dec(b["l"], self.name, "low"), close=dec(b["c"], self.name, "close"),
                volume=dec(b["v"], self.name, "volume"), is_closed=t + step <= now,
                source=f"{self.name}:/v2/stocks/bars?feed={self.feed}"))
        return out

    async def fetch_quote(self, symbol: str) -> NormalizedQuote:
        spec = self.instrument(symbol)
        data, _ = await self._require().get_json(f"/v2/stocks/{spec.provider_symbol}/quotes/latest",
                                                 {"feed": self.feed}, cache_ttl=1)
        q = data.get("quote")
        if not q:
            raise ProviderError(self.name, "latest quote payload without quote")
        return NormalizedQuote(self.name, spec.symbol, dec(q["bp"], self.name, "bid"),
                               dec(q["ap"], self.name, "ask"), None, parse_rfc3339(q["t"]),
                               "exchange", f"{self.name}:/v2/stocks/quotes/latest?feed={self.feed}")

    async def stream_quotes(self, symbols: list[str]) -> AsyncIterator[NormalizedQuote]:
        if not (self._key_id and self._secret):
            raise ProviderError(self.name, "WebSocket needs ASTRA_ALPACA_API_KEY_ID/SECRET_KEY in .env")
        syms = [self.instrument(s).symbol for s in symbols]

        def on_open() -> list[dict]:
            return [{"action": "auth", "key": self._key_id, "secret": self._secret},
                    {"action": "subscribe", "quotes": syms}]

        async for msg in ws_messages(self.ws_url, on_open, state=self.ws_state):
            for m in msg if isinstance(msg, list) else [msg]:
                if m.get("T") == "error":
                    self.ws_state.last_error = f"{m.get('code')}: {m.get('msg')}"
                if m.get("T") == "q" and m.get("S") in syms:
                    yield NormalizedQuote(self.name, m["S"], dec(m["bp"], self.name, "bid"),
                                          dec(m["ap"], self.name, "ask"), None,
                                          parse_rfc3339(m["t"]), "exchange", f"{self.name}:ws:quotes")
