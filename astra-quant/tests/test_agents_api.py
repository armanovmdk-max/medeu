import pytest


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("ASTRA_AGENT_REFRESH_DATA", "false")
    from astra.core.config import get_settings
    get_settings.cache_clear()


def test_list_agents(offline, client):
    d = client.get("/api/agents").json()
    assert len(d["agents"]) == 16 and d["busy"] is False
    assert all(a["state"] == "idle" for a in d["agents"])


def test_cycle_with_empty_db(offline, client):
    r = client.post("/api/agents/cycle", json={"wait": True})
    assert r.status_code == 200
    body = r.json()
    assert body["agents"]["market_scanner"]["status"] == "blocked"
    assert body["agents"]["auditor"]["status"] == "ok" and body["audit"]["passed"]
    assert sum(body["counts"].values()) == 16
    assert client.get("/api/agents/cycles").json()[0]["cycle_id"] == body["cycle_id"]
    runs = client.get("/api/agents/runs", params={"cycle_id": body["cycle_id"]}).json()
    assert len(runs) == 16
    detail = client.get(f"/api/agents/runs/{runs[0]['id']}").json()
    assert "outputs" in detail and "log" in detail
    a = client.get("/api/agents/market_scanner").json()
    assert a["state"] == "blocked" and a["log"] and a["last_run"]["reason"]


def test_unknown_agent_and_run(offline, client):
    assert client.get("/api/agents/nope").status_code == 404
    assert client.get("/api/agents/runs/999999").status_code == 404


def test_scheduler_toggle(offline, client):
    assert client.post("/api/agents/scheduler", json={"interval_min": 60}).json()["scheduler_interval_min"] == 60
    assert client.post("/api/agents/scheduler", json={"interval_min": 0}).json()["scheduler_interval_min"] == 0
    assert client.post("/api/agents/scheduler", json={"interval_min": -1}).status_code == 422


def test_signals_endpoint(offline, client):
    assert client.get("/api/signals").json() == []
