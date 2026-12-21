def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["database"] == "ok"
    assert body["trading_mode"] == "paper" and body["live_trading_enabled"] is False
    assert "X-Request-ID" in r.headers


def test_config_is_read_only_and_secret_free(client, monkeypatch):
    r = client.get("/api/system/config")
    assert r.status_code == 200
    assert r.json()["risk_limits"]["require_stop_loss"] is True
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/system/config").status_code in (404, 405)


def test_no_secret_leak(monkeypatch):
    monkeypatch.setenv("ASTRA_ALPACA_API_SECRET_KEY", "alpaca-very-secret")
    from fastapi.testclient import TestClient

    from astra.api.app import create_app
    from astra.core.config import get_settings

    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        for path in ("/api/health", "/api/system/config", "/api/system/info", "/api/system/audit"):
            assert "alpaca-very-secret" not in c.get(path).text


def test_system_info_lists_tables(client):
    tables = client.get("/api/system/info").json()["tables"]
    assert "orders" in tables and "provider_health" in tables


def test_startup_is_audited(client):
    actions = [a["action"] for a in client.get("/api/system/audit").json()]
    assert "system_start" in actions


def test_env_check_endpoint(client):
    rows = client.get("/api/system/env-check").json()
    names = {r["name"] for r in rows}
    assert {"python", "os", "sqlite", "config"} <= names
    assert next(r for r in rows if r["name"] == "network")["status"] == "skip"


def test_dashboard_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "ASTRA QUANT" in r.text


def test_unhandled_error_returns_json_without_internals(client):
    from astra.api.app import create_app
    from fastapi.testclient import TestClient

    app = create_app()

    @app.get("/api/_boom")
    def boom():
        raise RuntimeError("secret internal detail")

    app.router.routes.insert(0, app.router.routes.pop())  # before the static mount
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/_boom")
    assert r.status_code == 500
    assert "secret internal detail" not in r.text
