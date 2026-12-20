"""Real network tests against provider APIs. Excluded by default.
Run with:  pytest -m live"""

import pytest

from astra.core.config import Settings
from astra.data.registry import build_adapters
from astra.data.validation import validate_candles

pytestmark = pytest.mark.live


@pytest.fixture
async def ads():
    a = build_adapters(Settings())
    yield a
    for x in a.values():
        await x.aclose()


@pytest.mark.parametrize("provider,symbol", [("binance", "BTC/USDT"), ("kraken", "BTC/USD")])
async def test_live_candles(ads, provider, symbol):
    cs = await ads[provider].fetch_candles(symbol, "1h", 50)
    good, rep = validate_candles(cs)
    assert len(good) >= 45, rep.as_dict()


@pytest.mark.parametrize("provider", ["binance", "kraken", "twelvedata", "alpaca", "fred"])
async def test_live_health(ads, provider):
    h = await ads[provider].health_check()
    if not ads[provider].configured:
        pytest.skip(f"{provider}: no API key in .env")
    assert h.status == "up", h.error
