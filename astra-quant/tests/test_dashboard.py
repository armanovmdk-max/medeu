"""Phase 7: dashboard read models (signals, memory, briefings, logs, summary),
static frontend serving and the 15 dashboard sections."""

import re

from sqlalchemy import select

from astra.agents.engine import AgentEngine
from astra.agents.impl import strategy as strat
from astra.agents.registry import build_agents
from astra.core.config import PROJECT_ROOT, RiskLimits, Settings
from astra.db.models import Signal
from astra.db.session import create_schema, session_scope
from astra.services import insights
from tests.fixtures_market import seed_candles
from tests.test_paper import FakeMarket, last_close

FRONTEND = PROJECT_ROOT / "frontend"
SECTIONS = ["command", "markets", "agents", "network", "signals", "memory", "portfolio", "risk", "paper",
            "history", "performance", "lab", "backtest", "logs", "settings"]


async def test_signal_lifecycle_memory_and_briefings(monkeypatch):
    create_schema()
    seed_candles("test", "AAA/USD", kind="trend", seed=1)
    monkeypatch.setattr(strat, "choose_template", lambda regime, adx: (strat.TEMPLATES["trend_ema"], "forced"))
    monkeypatch.setattr(strat, "fresh_entry", lambda pos, window=3: 1)
    monkeypatch.setattr(strat, "passes", lambda *a, **k: [])
    monkeypatch.setattr(strat, "wf_passes", lambda *a, **k: [])
    px, _ = last_close("AAA/USD", "test")
    e = AgentEngine(build_agents(), Settings(universe="test:AAA/USD:1h", agent_refresh_data=False), RiskLimits(),
                    market=FakeMarket({"AAA/USD": (px, px)}))
    await e.run_cycle()
    with session_scope() as s:
        sid = s.scalars(select(Signal.id)).one()

    d = insights.signal_detail(sid)
    assert d["status"] == "executed" and d["strategy"] == "trend_ema"
    assert {b["kind"] for b in d["backtests"]} >= {"single"}
    assert len(d["risk_decisions"]) == 1 and d["risk_decisions"][0]["approved"]
    assert len(d["positions"]) == 1 and d["positions"][0]["status"] == "open"
    assert insights.signal_detail(sid + 999) is None

    m = insights.memory_signals()
    st = m[0]["stages"]
    assert st["backtest"] is not None and st["risk"]["approved"] and st["position"]["status"] == "open"

    lessons = insights.lessons()
    assert lessons[0]["strategy"] == "trend_ema" and lessons[0]["signals"] == 1
    assert lessons[0]["passed_backtest"] == 1 and lessons[0]["closed_trades"] == 0

    b = insights.briefings()
    assert len(b) == 1 and b[0]["audit_passed"] is True and b[0]["summary"]


def test_log_tail_filters_and_redacts(tmp_path):
    import json
    import logging

    from astra.core.logging import JsonFormatter

    fmt = JsonFormatter()
    recs = [logging.LogRecord("astra.t", lvl, __file__, 1, msg, None, None) for lvl, msg in
            [(logging.INFO, "hello dashboard"), (logging.WARNING, "api_key=SUPERSECRET123 leaked?"),
             (logging.ERROR, "boom")]]
    (tmp_path / "astra.log").write_text("\n".join(fmt.format(r) for r in recs) + "\n"
                                        + json.dumps({"ts": "x", "level": "INFO", "msg": "token=RAWSECRET9"}) + "\n",
                                        encoding="utf-8")
    rows = insights.log_tail(tmp_path, 50)
    assert [r["msg"] for r in rows][-1] == "hello dashboard"  # newest first
    assert "SUPERSECRET123" not in str(rows) and "RAWSECRET9" not in str(rows)
    assert [r["level"] for r in insights.log_tail(tmp_path, 50, level="warning")] == ["ERROR", "WARNING"]
    assert [r["msg"] for r in insights.log_tail(tmp_path, 50, contains="HELLO")] == ["hello dashboard"]
    assert len(insights.log_tail(tmp_path, 2)) == 2
    assert insights.log_tail(tmp_path / "missing", 10) == []


def test_dashboard_api(client):
    s = client.get("/api/dashboard/summary").json()
    assert set(s) >= {"portfolio", "kill_switch", "utilization_pct", "positions", "agents", "providers",
                      "risk_events", "monitor", "last_cycle", "last_briefing"}
    assert len(s["agents"]["states"]) == 16 and s["portfolio"]["equity"] > 0
    assert client.get("/api/signals/12345").status_code == 404
    for path in ("/api/memory/signals", "/api/memory/lessons", "/api/memory/briefings", "/api/system/logs"):
        r = client.get(path)
        assert r.status_code == 200 and isinstance(r.json(), list), path
    assert client.get("/api/system/logs", params={"lines": 0}).status_code == 422


def test_candles_window(client):
    seed_candles("binance", "BTC/USDT", n=50, kind="trend", seed=1)
    allc = client.get("/api/data/candles", params={"provider": "binance", "symbol": "BTC/USDT", "limit": 50}).json()
    t = [c["time"] for c in allc["candles"]]
    assert len(t) == 50 and t == sorted(t)
    from datetime import UTC, datetime

    start, end = (datetime.fromtimestamp(x, UTC).isoformat() for x in (t[10], t[19]))
    win = client.get("/api/data/candles", params={"provider": "binance", "symbol": "BTC/USDT", "limit": 1000,
                                                  "start": start, "end": end}).json()["candles"]
    assert [c["time"] for c in win] == t[10:20]


def test_frontend_served_with_module_mime_types(client):
    r = client.get("/")
    assert r.status_code == 200 and "PAPER TRADING ONLY" in r.text
    assert "lightweight-charts.standalone.production.js" in r.text and 'type="module"' in r.text
    js = client.get("/js/app.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert "css" in client.get("/css/terminal.css").headers["content-type"]
    assert client.get("/vendor/lightweight-charts/lightweight-charts.standalone.production.js").status_code == 200


def test_all_sections_exist_and_use_known_endpoints(client):
    app_js = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    routes = re.findall(r'id: "(\w+)", title', app_js)
    assert routes == SECTIONS
    paths = set(client.app.openapi()["paths"])
    pattern = re.compile(r"""(?:get|post)\(\s*[`"'](/api/[^`"'?$]+)""")
    for name in SECTIONS:
        src = (FRONTEND / "js" / "views" / f"{name}.js").read_text(encoding="utf-8")
        assert "export default async function" in src, name
        for p in pattern.findall(src):
            p = p.rstrip("/")
            ok = p in paths or any(re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", k), p + "x") or k.startswith(p + "/{")
                                   for k in paths)
            assert ok, f"{name}.js calls unknown endpoint {p}"


def test_frontend_never_handles_secrets():
    for f in FRONTEND.rglob("*.js"):
        if "vendor" in f.parts:
            continue
        txt = f.read_text(encoding="utf-8").lower()
        for bad in ("api_key", "apikey", "secret_key", "api-secret", "localstorage", "x-mbx-apikey", "authorization"):
            assert bad not in txt, f"{f.name} mentions {bad}"
