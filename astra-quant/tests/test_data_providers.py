from datetime import datetime, timezone
from decimal import Decimal

import pytest

from astra.core.config import Settings
from astra.data.http import ProviderError
from astra.data.registry import build_adapters
from astra.db.models import AssetClass
from tests.fixtures_http import T0, binance_klines, router


def adapters(transport, **env):
    return build_adapters(Settings(**env), transport=transport)


async def test_binance_candles_and_closed_flag():
    a = adapters(router({"/api/v3/klines": binance_klines(3)}))["binance"]
    cs = await a.fetch_candles("btc/usdt", "1h", 3)
    assert cs[0].symbol == "BTC/USDT" and cs[0].open == Decimal("100.0")
    assert cs[0].open_time == datetime(2026, 12, 1, 0, tzinfo=timezone.utc)
    assert all(c.is_closed for c in cs)  # fixture times are in the past
    assert cs[0].source == "binance:/api/v3/klines"


async def test_binance_request_params():
    t = router({"/api/v3/klines": binance_klines(1)})
    await adapters(t)["binance"].fetch_candles("ETH/USDT", "4h", 50)
    p = t.calls[0].url.params
    assert p["symbol"] == "ETHUSDT" and p["interval"] == "4h" and p["limit"] == "50"
    assert t.calls[0].url.host == "data-api.binance.vision"


async def test_binance_quote_marks_receive_time():
    a = adapters(router({"/api/v3/ticker/bookTicker": {"symbol": "BTCUSDT", "bidPrice": "1.5",
                                                        "bidQty": "1", "askPrice": "1.6", "askQty": "1"}}))["binance"]
    q = await a.fetch_quote("BTC/USDT")
    assert q.bid == Decimal("1.5") and q.ts_source == "received"


async def test_kraken_candles_and_symbol_mapping():
    t = router({"/0/public/OHLC": {"error": [], "result": {
        "XXBTZUSD": [[T0 // 1000, "1", "2", "0.5", "1.5", "1.2", "10", 5]], "last": 0}}})
    a = adapters(t)["kraken"]
    cs = await a.fetch_candles("BTC/USD", "1h")
    assert t.calls[0].url.params["pair"] == "XBTUSD" and t.calls[0].url.params["interval"] == "60"
    assert cs[0].symbol == "BTC/USD" and cs[0].volume == Decimal("10") and cs[0].close == Decimal("1.5")


async def test_kraken_error_list_raises():
    a = adapters(router({"/0/public/OHLC": {"error": ["EQuery:Unknown asset pair"]}}))["kraken"]
    with pytest.raises(ProviderError, match="Unknown asset pair"):
        await a.fetch_candles("FOO/BAR", "1h")


async def test_kraken_health_requires_online():
    a = adapters(router({"/0/public/SystemStatus": {"error": [], "result": {"status": "maintenance"}}}))["kraken"]
    h = await a.health_check()
    assert h.status == "down" and "maintenance" in h.error


async def test_twelvedata_key_in_header_not_url():
    t = router({"/time_series": {"meta": {}, "status": "ok", "values": [
        {"datetime": "2026-12-18 14:30:00", "open": "1.1", "high": "1.2", "low": "1.0", "close": "1.15"},
        {"datetime": "2026-12-18 15:30:00", "open": "1.15", "high": "1.25", "low": "1.1", "close": "1.2",
         "volume": "100"}]}})
    a = adapters(t, twelvedata_api_key="TDKEY123")["twelvedata"]
    cs = await a.fetch_candles("eur/usd", "1h", 2)
    req = t.calls[0]
    assert req.headers["Authorization"] == "apikey TDKEY123" and "TDKEY123" not in str(req.url)
    assert req.url.params["timezone"] == "UTC" and req.url.params["interval"] == "1h"
    assert cs[0].volume is None and cs[1].volume == Decimal("100")
    assert cs[0].open_time == datetime(2026, 12, 18, 14, 30, tzinfo=timezone.utc)


async def test_twelvedata_error_payload_raises():
    a = adapters(router({"/time_series": {"code": 400, "message": "symbol not found", "status": "error"}}),
                 twelvedata_api_key="k")["twelvedata"]
    with pytest.raises(ProviderError, match="symbol not found"):
        await a.fetch_candles("NOPE", "1d")


def test_twelvedata_classification():
    a = adapters(router({}), twelvedata_api_key="k")["twelvedata"]
    assert a.instrument("EUR/USD").asset_class == AssetClass.forex
    assert a.instrument("XAU/USD").asset_class == AssetClass.commodity
    assert a.instrument("SPY").asset_class == AssetClass.etf
    assert a.instrument("AAPL").asset_class == AssetClass.stock


async def test_alpaca_bars_nanoseconds_and_headers():
    t = router({"/v2/stocks/bars": {"bars": {"AAPL": [
        {"t": "2026-12-18T15:00:00Z", "o": 2, "h": 3, "l": 1.5, "c": 2.5, "v": 100},
        {"t": "2026-12-18T14:00:00.123456789Z", "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 50}]},
        "next_page_token": None}})
    a = adapters(t, alpaca_api_key_id="ID1", alpaca_api_secret_key="SEC1")["alpaca"]
    cs = await a.fetch_candles("AAPL", "1h", 2)
    assert [c.close for c in cs] == [Decimal("1.5"), Decimal("2.5")]  # reversed to ascending
    assert cs[0].open_time.microsecond == 123456
    assert t.calls[0].headers["APCA-API-KEY-ID"] == "ID1" and t.calls[0].url.params["feed"] == "iex"


async def test_alpaca_rejects_pairs():
    a = adapters(router({}), alpaca_api_key_id="a", alpaca_api_secret_key="b")["alpaca"]
    with pytest.raises(ValueError):
        a.instrument("EUR/USD")


async def test_fred_series_missing_values():
    t = router({"/fred/series/observations": {"observations": [
        {"date": "2026-12-01", "value": "4.33"}, {"date": "2026-11-01", "value": "."}]}})
    a = adapters(t, fred_api_key="FK")["fred"]
    obs = await a.fetch_series("fedfunds", 2)
    assert [o.value for o in obs] == [None, Decimal("4.33")]
    assert obs[1].series_id == "FEDFUNDS"
    with pytest.raises(ProviderError):
        await a.fetch_candles("FEDFUNDS", "1d")


async def test_unconfigured_providers():
    ads = adapters(router({}))
    for name in ("twelvedata", "alpaca", "fred"):
        assert not ads[name].configured
        assert (await ads[name].health_check()).status == "unconfigured"
    assert ads["binance"].configured and ads["kraken"].configured


async def test_health_down_on_server_error():
    a = adapters(router({"/api/v3/ping": (500, {})}))["binance"]
    a.http.backoff_base = 0.001
    h = await a.health_check()
    assert h.status == "down" and h.http_status == 500


async def test_health_degraded_on_rate_limit():
    a = adapters(router({"/api/v3/ping": (429, {})}))["binance"]
    a.http.backoff_base = 0.001
    assert (await a.health_check()).status == "degraded"
