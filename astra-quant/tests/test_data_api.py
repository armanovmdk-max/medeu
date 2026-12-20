from astra.core.config import Settings
from astra.data.registry import build_adapters
from astra.data.service import MarketDataService
from tests.fixtures_http import binance_klines, router


def use_mock(client, routes, **env):
    client.app.state.market_data = MarketDataService(build_adapters(Settings(**env), transport=router(routes)))
    client.app.state.streams.service = client.app.state.market_data


def test_providers_listing(client):
    body = client.get("/api/data/providers").json()
    names = {p["provider"]: p for p in body["providers"]}
    assert set(names) == {"binance", "kraken", "twelvedata", "alpaca", "fred"}
    assert names["binance"]["configured"] and not names["fred"]["configured"]


def test_error_mapping(client):
    assert client.get("/api/data/quote", params={"provider": "nope", "symbol": "X"}).status_code == 404
    assert client.get("/api/data/quote", params={"provider": "alpaca", "symbol": "AAPL"}).status_code == 409
    r = client.post("/api/data/candles/ingest", json={"provider": "binance", "symbol": "BTC/USDT",
                                                      "timeframe": "7m"})
    assert r.status_code == 400
    r = client.post("/api/data/streams/start", json={"provider": "fred", "symbols": ["GDP"]})
    assert r.status_code == 400


def test_ingest_and_read_back(client):
    use_mock(client, {"/api/v3/klines": binance_klines(4)})
    r = client.post("/api/data/candles/ingest", json={"provider": "binance", "symbol": "ETH/USDT",
                                                      "timeframe": "1h", "limit": 4})
    assert r.status_code == 200 and r.json()["inserted"] == 4
    c = client.get("/api/data/candles", params={"provider": "binance", "symbol": "ETH/USDT"}).json()
    assert c["count"] == 4
    assert client.get("/api/data/instruments").json()[0]["symbol"] == "ETH/USDT"


def test_upstream_failure_is_502(client):
    use_mock(client, {"/api/v3/klines": (500, {})})
    client.app.state.market_data.adapters["binance"].http.backoff_base = 0.001
    r = client.post("/api/data/candles/ingest", json={"provider": "binance", "symbol": "BTC/USDT"})
    assert r.status_code == 502
    assert client.get("/api/health").json()["status"] == "ok"  # system keeps running


def test_health_endpoint(client):
    use_mock(client, {"/api/v3/ping": {}, "/0/public/SystemStatus": {"error": [], "result": {"status": "online"}}})
    rows = client.post("/api/data/providers/health").json()
    assert {r["provider"]: r["status"] for r in rows}["kraken"] == "up"
    assert len(client.get("/api/data/providers").json()["last_health"]) == 5
