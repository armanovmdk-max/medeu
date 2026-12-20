"""Builds provider adapters from settings. A provider without a required
key is still registered, as `unconfigured`, so its state is visible."""

from __future__ import annotations

import httpx

from astra.core.config import Settings
from astra.data.base import ProviderAdapter
from astra.data.http import ProviderHttp
from astra.data.providers.alpaca import AlpacaAdapter
from astra.data.providers.binance import BinanceAdapter
from astra.data.providers.fred import FredAdapter
from astra.data.providers.kraken import KrakenAdapter
from astra.data.providers.twelvedata import TwelveDataAdapter


def _secret(v) -> str | None:
    return v.get_secret_value() if v is not None else None


def build_adapters(s: Settings, transport: httpx.AsyncBaseTransport | None = None
                   ) -> dict[str, ProviderAdapter]:
    td_key = _secret(s.twelvedata_api_key)
    al_id, al_secret = _secret(s.alpaca_api_key_id), _secret(s.alpaca_api_secret_key)
    fred_key = _secret(s.fred_api_key)

    adapters: list[ProviderAdapter] = [
        # Binance: weight limit 6000/min; 10 req/s keeps us far below it.
        BinanceAdapter(ProviderHttp("binance", s.binance_base_url, rate=10, per=1,
                                    transport=transport), ws_url=s.binance_ws_url),
        # Kraken public endpoints: ~1 req/s sustained.
        KrakenAdapter(ProviderHttp("kraken", "https://api.kraken.com", rate=1, per=1.2,
                                   transport=transport)),
        TwelveDataAdapter(ProviderHttp(
            "twelvedata", "https://api.twelvedata.com", rate=s.twelvedata_rate_per_min, per=60,
            headers={"Authorization": f"apikey {td_key}"}, transport=transport) if td_key else None),
        AlpacaAdapter(ProviderHttp(
            "alpaca", "https://data.alpaca.markets", rate=180, per=60,
            headers={"APCA-API-KEY-ID": al_id, "APCA-API-SECRET-KEY": al_secret},
            transport=transport) if al_id and al_secret else None,
            feed=s.alpaca_feed, key_id=al_id, secret=al_secret),
        FredAdapter(ProviderHttp("fred", "https://api.stlouisfed.org/fred", rate=100, per=60,
                                 transport=transport) if fred_key else None, api_key=fred_key),
    ]
    return {a.name: a for a in adapters}
