from decimal import Decimal

import pytest
from sqlalchemy import func, select

from astra.core.config import Settings
from astra.data.http import ProviderError, RateLimiter
from astra.data.registry import build_adapters
from astra.data.service import MarketDataService, latest_health, stored_candles, stored_instruments, stored_macro
from astra.db.models import AuditLog, Candle, ProviderHealth, Quote
from astra.db.session import create_schema, session_scope
from tests.fixtures_http import binance_klines, router


@pytest.fixture
def svc_factory():
    create_schema()
    made = []

    def make(routes, **env):
        s = MarketDataService(build_adapters(Settings(**env), transport=router(routes)))
        made.append(s)
        return s
    return make


async def test_ingest_stores_with_source_and_dedupes(svc_factory):
    svc = svc_factory({"/api/v3/klines": binance_klines(5)})
    r = await svc.ingest_candles("binance", "BTC/USDT", "1h", 5)
    assert r["received"] == 5 and r["inserted"] == 5 and r["already_stored"] == 0
    svc.adapters["binance"].http.cache = type(svc.adapters["binance"].http.cache)()  # bypass cache
    r2 = await svc.ingest_candles("binance", "BTC/USDT", "1h", 5)
    assert r2["inserted"] == 0 and r2["already_stored"] == 5
    with session_scope() as s:
        assert s.scalar(select(func.count(Candle.id))) == 5
        assert s.scalar(select(Candle.source)) == "binance:/api/v3/klines"
        assert s.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "candles_ingested")) == 2
    rows = stored_candles("binance", "btc/usdt", "1h")
    assert len(rows) == 5 and rows[0]["time"] < rows[-1]["time"]
    assert stored_instruments()[0]["asset_class"] == "crypto"


async def test_invalid_candles_not_stored(svc_factory):
    k = binance_klines(3)
    k[1][2] = "1.0"  # high below low -> invalid
    svc = svc_factory({"/api/v3/klines": k})
    r = await svc.ingest_candles("binance", "BTC/USDT", "1h", 3)
    assert r["inserted"] == 2 and len(r["validation"]["rejected"]) == 1


async def test_quote_persisted_and_rejected(svc_factory):
    svc = svc_factory({"/api/v3/ticker/bookTicker": {"bidPrice": "10", "askPrice": "11"}})
    r = await svc.quote("binance", "BTC/USDT")
    assert r["stored_id"] and r["ts_source"] == "received"
    crossed = svc_factory({"/api/v3/ticker/bookTicker": {"bidPrice": "12", "askPrice": "11"}})
    with pytest.raises(ProviderError, match="crossed"):
        await crossed.quote("binance", "BTC/USDT")
    with session_scope() as s:
        assert s.scalar(select(func.count(Quote.id))) == 1
        assert s.scalar(select(Quote.source)).endswith("#received")


async def test_health_recorded_and_isolated(svc_factory):
    svc = svc_factory({"/api/v3/ping": {}, "/0/public/SystemStatus": (503, {})})
    svc.adapters["kraken"].http.backoff_base = 0.001
    svc.adapters["kraken"].http.limiter = RateLimiter(100, 1)  # real limit is ~1 req/s
    res = {r["provider"]: r["status"] for r in await svc.health()}
    assert res == {"binance": "up", "kraken": "down", "twelvedata": "unconfigured",
                   "alpaca": "unconfigured", "fred": "unconfigured"}
    with session_scope() as s:
        assert s.scalar(select(func.count(ProviderHealth.id))) == 5
    assert {h["provider"]: h["status"] for h in latest_health()}["kraken"] == "down"


async def test_macro_ingest_dedupes(svc_factory):
    obs = {"observations": [{"date": "2026-11-01", "value": "."}, {"date": "2026-12-01", "value": "4.33"}]}
    svc = svc_factory({"/fred/series/observations": obs}, fred_api_key="k")
    r = await svc.ingest_macro("FEDFUNDS", 2)
    assert r["inserted"] == 2 and r["missing_values"] == 1
    svc2 = svc_factory({"/fred/series/observations": obs}, fred_api_key="k")
    assert (await svc2.ingest_macro("fedfunds", 2))["inserted"] == 0
    assert stored_macro("FEDFUNDS")[-1] == {"date": "2026-12-01", "value": "4.3300000000",
                                             "source": "fred:/series/observations"} or \
        Decimal(stored_macro("FEDFUNDS")[-1]["value"]) == Decimal("4.33")
