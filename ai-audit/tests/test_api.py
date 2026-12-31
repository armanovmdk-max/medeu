"""HTTP API: access, CSRF, uploads, edits with history, dashboard drill-down, audit, exports, secrets."""

import io
import json
import time

import openpyxl
import pytest
from fastapi.testclient import TestClient

from audit.api import account
from audit.api.app import create_app
from audit.core import config, vault
from tests.claude_emulator import Emulator
from tests.conftest import xlsx

PW = "password-1"


@pytest.fixture
def server(env):
    account.throttle.__init__()
    opened = []

    def start(emulator=None, client=("127.0.0.1", 5000)):
        c = TestClient(create_app(emulator), base_url="http://127.0.0.1:8100", headers={"X-Audit": "1"}, client=client)
        c.__enter__()
        opened.append(c)
        return c
    yield start
    for c in opened:
        c.__exit__(None, None, None)


def admin(c):
    r = c.post("/api/setup", json={"login": "Boss", "password": PW})
    assert r.status_code == 200, r.text
    return c


def business(c, **kw):
    return c.post("/api/businesses", json={"name": "Кафе", "kind": "cafe", **kw}).json()["id"]


def wait(fn, ok, timeout=40):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        v = fn()
        if ok(v):
            return v
        time.sleep(0.05)
    raise AssertionError(f"timeout: {v}")


def upload(c, biz, *files, **form):
    r = c.post(f"/api/businesses/{biz}/documents", files=[("files", (n, b)) for n, b in files], data=form)
    assert r.status_code == 200, r.text
    for d in r.json()["accepted"]:
        wait(lambda i=d["id"]: c.get(f"/api/documents/{i}").json(), lambda x: x["status"] not in ("queued", "processing"))
    return r.json()


SALES = [("Дата", "Товар", "Количество", "Сумма"), ("01.10.2026", "Плов", 2, 4800), ("02.10.2026", "Чай", 3, 900)]


def test_setup_login_and_csrf(server):
    c = server()
    assert c.get("/api/session").json() | {"version": ""} == {"version": "", "setup": True, "setup_token": False, "user": None, "lan": False}
    assert c.get("/api/businesses").status_code == 401
    assert c.post("/api/setup", json={"login": "a", "password": "short"}).status_code == 422
    admin(c)
    assert c.post("/api/setup", json={"login": "b", "password": PW}).status_code == 409
    assert "httponly" in c.post("/api/login", json={"login": "boss", "password": PW}).headers["set-cookie"].lower()
    c.headers.pop("X-Audit")
    assert c.post("/api/businesses", json={"name": "x"}).status_code == 403
    assert c.post("/api/businesses", json={"name": "x"}, headers={"X-Audit": "1", "Origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/businesses", json={"name": "x"}, headers={"X-Audit": "1", "Origin": "http://127.0.0.1:8100"}).status_code == 200
    c.headers["X-Audit"] = "1"
    for _ in range(8):
        assert c.post("/api/login", json={"login": "boss", "password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"login": "boss", "password": PW}).status_code == 429
    h = c.get("/").headers
    assert "script-src 'self'" in h["content-security-policy"] and h["x-frame-options"] == "DENY"


def test_remote_setup_needs_a_token(server, monkeypatch):
    monkeypatch.setenv("AUDIT_SETUP_TOKEN", "t-123456")
    config.get_settings.cache_clear()
    c = server(client=("10.0.0.7", 5000))
    assert c.get("/api/session").json()["setup_token"] is True
    assert c.post("/api/setup", json={"login": "b", "password": PW}).status_code == 403
    assert c.post("/api/setup", json={"login": "b", "password": PW, "token": "t-123456"}).status_code == 200


def test_foreign_host_name_cannot_create_the_admin(server):
    c = server()
    assert c.post("http://evil.example/api/setup", json={"login": "b", "password": PW}).status_code == 403


def test_roles_and_isolation_of_businesses(server):
    c = admin(server())
    a, b = business(c), business(c, name="Чужой")
    up = upload(c, b, ("продажи.xlsx", xlsx(*SALES)))["accepted"][0]["id"]
    c.post("/api/users", json={"login": "eye", "password": PW, "role": "viewer", "businesses": [a]})
    c.post("/api/users", json={"login": "aud", "password": PW, "role": "auditor", "businesses": [a]})
    c.post("/api/login", json={"login": "eye", "password": PW})
    assert [x["id"] for x in c.get("/api/businesses").json()] == [a]
    for url in (f"/api/businesses/{b}/documents", f"/api/documents/{up}", f"/api/documents/{up}/file", f"/api/documents/{up}/records", f"/api/businesses/{b}/metrics", f"/api/events?business_id={b}", "/api/records/1"):
        assert c.get(url).status_code == 404, url
    assert c.get("/api/events").json() == []
    for url in ("/api/users", "/api/claude", "/api/claude/calls", "/api/actions", "/api/backups"):
        assert c.get(url).status_code == 403, url
    assert c.post(f"/api/businesses/{a}/audits", json={}).status_code == 403
    c.post("/api/login", json={"login": "aud", "password": PW})
    assert c.put(f"/api/businesses/{a}/consent", json={"data": True, "images": False, "person": "x"}).status_code == 403
    assert c.post(f"/api/businesses/{a}/connections", json={"system": "1c", "name": "x", "base_url": "https://x.example", "read_only_user": True}).status_code == 403
    c.post("/api/login", json={"login": "boss", "password": PW})
    uid = next(x["id"] for x in c.get("/api/users").json() if x["login"] == "boss")
    assert c.patch(f"/api/users/{uid}", json={"role": "viewer"}).status_code == 409


def test_key_is_write_only(server, env):
    c = admin(server(Emulator(lambda b: {"json": {"ok": True}})))
    key = "sk-ant-api03-SECRETSECRETSECRET"
    assert c.put("/api/claude/key", json={"key": "hello"}).status_code == 422
    r = c.put("/api/claude/key", json={"key": key})
    assert r.json()["key"]["set"] and r.json()["key"]["fingerprint"] == vault.fingerprint(key)
    assert c.post("/api/claude/test").json()["ok"] is True
    everything = "".join(c.get(u).text for u in ("/api/claude", "/api/claude/calls", "/api/actions", "/api/claude/status", "/api/events")) + r.text
    assert "SECRET" not in everything
    for p in env.data_dir.rglob("*"):
        if p.is_file():
            assert b"SECRETSECRET" not in p.read_bytes(), p
    assert c.patch("/api/claude", json={"month_budget_usd": 3, "effort": "low"}).json()["settings"]["month_budget_usd"] == 3
    assert c.patch("/api/claude", json={"model": "claude-unknown"}).status_code == 422
    assert c.delete("/api/claude/key").json()["key"]["set"] is False


def test_upload_edit_and_drilldown(server, env):
    c = admin(server())
    biz = business(c)
    data = xlsx(*SALES).getvalue()
    r = upload(c, biz, ("продажи.xlsx", data), ("вирус.exe", b"MZ123"))
    assert len(r["accepted"]) == 1 and "не поддерживается" in r["rejected"][0]["error"]
    did = r["accepted"][0]["id"]
    again = upload(c, biz, ("другое имя.xlsx", data))
    assert again["accepted"] == [] and again["rejected"][0]["document_id"] == did
    d = c.get(f"/api/documents/{did}").json()
    assert d["status"] == "done" and d["doc_type"] == "sales" and d["record_count"] == 2 and d["sheets"][0]["dataset"] == "sales"
    f = c.get(f"/api/documents/{did}/file")
    assert f.content == data and "attachment" in f.headers["content-disposition"] and c.get(f"/api/documents/{did}/verify").json()["ok"]
    rows = c.get(f"/api/documents/{did}/records").json()["rows"]
    m = c.get(f"/api/businesses/{biz}/metrics").json()
    assert m["metrics"]["revenue"]["value"] == 5700 and m["metrics"]["net_profit"]["value"] is None, "no costs: profit is unknown, not zero"
    drill = c.get(f"/api/businesses/{biz}/metrics/revenue").json()
    assert drill["total"] == 2 and drill["rows"][0]["document"] == "продажи.xlsx" and drill["formula"]
    # a correction keeps history and changes the metric; the file stays the same
    rid = rows[0]["id"]
    assert c.patch(f"/api/records/{rid}", json={"amount": None}).status_code == 422, "a confirmed row needs an amount"
    assert c.patch(f"/api/records/{rid}", json={"amount": 5000, "text": "по чеку"}).json()["amount"] == 5000
    h = c.get(f"/api/records/{rid}").json()["history"]
    assert [(x["field"], x["old"], x["new"], x["user"]) for x in h][0] == ("amount", "4800.00", "5000", "boss")
    assert c.get(f"/api/businesses/{biz}/metrics").json()["metrics"]["revenue"]["value"] == 5900
    assert c.get(f"/api/documents/{did}/file").content == data
    # repeated processing keeps the correction
    c.post(f"/api/documents/{did}/process")
    wait(lambda: c.get(f"/api/documents/{did}").json(), lambda x: x["status"] == "done")
    assert c.get(f"/api/businesses/{biz}/metrics").json()["metrics"]["revenue"]["value"] == 5900
    c.post(f"/api/documents/{did}/reject")
    assert c.get(f"/api/businesses/{biz}/metrics").json()["metrics"]["revenue"]["value"] is None
    c.post(f"/api/documents/{did}/restore")
    assert c.get(f"/api/businesses/{biz}/metrics?from=2026-10-02").json()["metrics"]["revenue"]["value"] == 900


def test_mapping_by_hand_and_manual_rows(server):
    c = admin(server())
    biz = business(c)
    did = upload(c, biz, ("что-то.xlsx", xlsx(("a", "b", "c"), ("05.10.2026", "x", 1000), ("06.10.2026", "y", 2000))))["accepted"][0]["id"]
    d = c.get(f"/api/documents/{did}").json()
    assert d["status"] == "review" and d["record_count"] == 0
    r = c.put(f"/api/documents/{did}/mapping", json={"name": d["sheets"][0]["name"], "header_row": 0, "dataset": "expenses", "columns": {"0": "date", "1": "text", "2": "amount"}})
    assert r.status_code == 200, r.text
    d = wait(lambda: c.get(f"/api/documents/{did}").json(), lambda x: x["record_count"] == 2)
    r = c.post(f"/api/documents/{did}/records", json={"kind": "expense", "date": "2026-10-07", "amount": 300, "status": "confirmed", "page_id": d["pages"][0]["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["manual"] is True and c.get(f"/api/documents/{did}").json()["record_count"] == 3
    assert c.post(f"/api/documents/{did}/records", json={"kind": "expense", "status": "confirmed"}).status_code == 422


def test_consent_needs_a_person(server):
    c = admin(server())
    biz = business(c)
    assert c.put(f"/api/businesses/{biz}/consent", json={"data": True, "images": False}).status_code == 422
    assert c.put(f"/api/businesses/{biz}/consent", json={"data": False, "images": True, "person": "Клиент"}).status_code == 422
    r = c.put(f"/api/businesses/{biz}/consent", json={"data": True, "images": True, "person": "Клиент"}).json()
    assert r["by"] == "boss" and c.get("/api/businesses").json()[0]["consent"]["images"] is True


def test_demo_audit_report_and_exports(server):
    c = admin(server())
    biz = c.post("/api/demo").json()["id"]
    wait(lambda: c.get(f"/api/businesses/{biz}/documents").json(), lambda ds: len(ds) == 19 and all(d["status"] not in ("queued", "processing") for d in ds))
    aid = c.post(f"/api/businesses/{biz}/audits", json={}).json()["id"]
    a = wait(lambda: c.get(f"/api/audits/{aid}").json(), lambda x: x["status"] == "done")
    assert len(a["tasks"]) == 14 and a["progress"]["done"] == 14 and a["report_at"] and a["claude"]["problem"]
    t = c.get(f"/api/tasks/{next(x['id'] for x in a['tasks'] if x['key'] == 'cash')}").json()
    assert t["cards"] and t["document_list"] and t["handed_to"] and t["records"] > 0 and t["say"].startswith("Докладываю по кассе. Проверено записей:")
    chief = c.get(f"/api/tasks/{next(x['id'] for x in a['tasks'] if x['key'] == 'report')}").json()
    assert chief["say"].startswith("Отчёт готов") and "Подтверждённые потери: " in chief["say"]
    fs = c.get(f"/api/audits/{aid}/findings").json()["items"]
    f = c.get(f"/api/findings/{next(x['id'] for x in fs if x['rule'] == 'PUR-01')}").json()
    assert f["evidence"][0]["document"] and f["alternatives"] and f["checks"] and f["formula"]
    assert c.post(f"/api/findings/{f['id']}/decision", json={"decision": "dismissed"}).status_code == 422
    assert c.post(f"/api/findings/{f['id']}/decision", json={"decision": "dismissed", "note": "две разные поставки"}).status_code == 200
    first = c.get(f"/api/audits/{aid}/report").json()["report_id"]
    c.post(f"/api/audits/{aid}/report")
    rep = wait(lambda: c.get(f"/api/audits/{aid}/report").json(), lambda x: x["report_id"] != first)
    assert any(w["number"] == f["number"] and w["why"] == "две разные поставки" for w in rep["withdrawn"])
    wait(lambda: c.get(f"/api/audits/{aid}").json(), lambda x: x["status"] == "done")
    recs = c.get(f"/api/audits/{aid}/recommendations").json()
    r = next(x for x in recs if x["saving_month"])
    assert c.patch(f"/api/recommendations/{r['id']}", json={"cost": 100000}).json()["payback"] != r["payback"]
    pdf = c.get(f"/api/audits/{aid}/report/pdf").content
    assert pdf[:4] == b"%PDF" and len(pdf) > 50_000
    wb = openpyxl.load_workbook(io.BytesIO(c.get(f"/api/audits/{aid}/report/xlsx").content))
    assert wb["Карточки"]["A1"].value.startswith("DEMO") and wb["Доказательства"].max_row > 20
    assert c.get(f"/api/audits/{aid}/report/docx").content[:2] == b"PK"
    assert json.loads(c.get(f"/api/audits/{aid}/report/json").content)["head"]["demo"] is True
    assert c.get(f"/api/audits/{aid}/report/exe").status_code == 404
    ev = c.get(f"/api/events?business_id={biz}&limit=500").json()
    assert {"document.received", "document.conclusion", "agent.handoff", "audit.finished"} <= {e["type"] for e in ev}
    for step in ("day", "week", "month"):
        assert c.get(f"/api/businesses/{biz}/metrics?step={step}&supplier=x").status_code == 200
    assert c.delete(f"/api/businesses/{business(c)}").status_code == 409
    assert c.delete(f"/api/businesses/{biz}").status_code == 200 and c.get(f"/api/documents/{f['documents'][0]}").status_code == 404


def test_formula_injection_is_text(server):
    c = admin(server())
    from audit.reports import export
    d = {"head": {"title": "=1+1", "business": "@x", "demo": False, "period_from": None, "period_to": None}, "summary": "+cmd", "totals": {k: {"amount": 0} for k in ("confirmed_loss", "deviation", "suspicious")},
         "saving": {"confirmed": 0, "forecast": 0}, "limits": [], "sections": [], "evidence": [], "recommendations": [], "plan": {"days_7": [], "days_30": [], "days_90": []}, "documents": [{"name": "=HYPERLINK(1)", "sha256": "x"}]}
    ws = openpyxl.load_workbook(io.BytesIO(export.to_xlsx(d)))["Документы"]
    assert ws["A2"].value == "=HYPERLINK(1)" and ws["A2"].data_type == "s" and c


def test_connection_password_is_not_reused_for_another_address(server):
    c = admin(server())
    biz = business(c)
    body = {"system": "1c", "name": "1С", "base_url": "https://1c.example/base", "login": "audit", "password": "qwerty-secret"}
    assert c.post(f"/api/businesses/{biz}/connections", json=body).status_code == 422
    r = c.post(f"/api/businesses/{biz}/connections", json={**body, "read_only_user": True})
    cid = r.json()["id"]
    assert "qwerty" not in r.text + c.get(f"/api/businesses/{biz}/connections").text + c.get("/api/actions").text
    assert c.patch(f"/api/connections/{cid}", json={"base_url": "https://evil.example"}).status_code == 422
    assert c.patch(f"/api/connections/{cid}", json={"base_url": "https://new.example", "password": "p2"}).status_code == 200
    assert c.post(f"/api/connections/{cid}/sync", json={"period_from": "2026-10-01", "period_to": "2026-09-01"}).status_code == 422
    assert c.delete(f"/api/connections/{cid}").status_code == 200 and vault.get(f"connection:{cid}") is None


def test_backup_and_restore(server, env):
    from audit.core import backup
    from audit.db import session
    c = admin(server())
    biz = business(c)
    did = upload(c, biz, ("продажи.xlsx", xlsx(*SALES)))["accepted"][0]["id"]
    name = c.post("/api/backups").json()["name"]
    assert c.get("/api/backups").json()["items"][0]["name"] == name
    business(c, name="После копии")
    assert not list((env.backups_dir).rglob("master.key"))
    session.engine().dispose()
    backup.restore(name)
    session.init_engine(env.resolved_database_url)
    assert [b["name"] for b in c.get("/api/businesses").json()] == ["Кафе"] and c.get(f"/api/documents/{did}/verify").json()["ok"]


def test_banya_backup_import(server):
    c = admin(server())
    biz = business(c, kind="banya")
    E = lambda i, **k: {"id": f"e{i}", "status": "confirmed", "kind": "income", "category": "visits", "history": [], "flags": [], **k}  # noqa: E731
    # the same synthetic fixture as banya-audit/test/core.test.mjs
    rows = [E(1, date="2024-01-05", amount=10000, visitors=10), E(2, date="2024-01-06", amount=12000, visitors=12), E(3, date="2024-01-07", amount=8000, visitors=8), E(4, date="2024-01-31", kind="expense", category="electricity", amount=5000),
            E(5, date="2024-01-31", kind="expense", category="salary", amount=3000), E(6, date="2024-02-10", amount=20000, visitors=15), E(7, date="2024-02-11", amount=10000, visitors=10),
            E(8, date="2024-02-28", kind="expense", category="electricity", amount=4000), E(9, date="2024-03-01", amount=5000), E(10, date="2025-01-10", amount=15000, visitors=10),
            E(11, date="2025-01-31", kind="expense", category="electricity", amount=6000), E(12, date="2024-01-08", amount=99999, status="review"), E(13, date="2024-01-09", amount=77777, status="rejected"),
            E(14, date=None, amount=55555, status="review", history=[{"at": 1700000000000, "field": "amount", "from": 5, "to": 55555}])]
    data = json.dumps({"app": "banya-audit", "schema": 1, "exportedAt": "2026-01-01", "settings": {}, "pages": [{"id": "p1", "fileName": "стр1.jpg", "entries": rows}]}).encode()
    assert upload(c, biz, ("bad.json", b"{}"))["accepted"] == []
    did = upload(c, biz, ("banya-audit-backup.json", data))["accepted"][0]["id"]
    m = c.get(f"/api/businesses/{biz}/metrics").json()
    v = {k: x["value"] for k, x in m["metrics"].items()}
    assert v["revenue"] == 80000 and v["opex"] == 18000 and v["guests"] == 65
    full = [x for x in m["monthly"] if x["complete"]]
    assert len(full) == 3 and sum(x["profit"] for x in full) == 57000, "the same result as banya-audit"
    assert c.get(f"/api/documents/{did}").json()["records"]["review"] == 2
    r = next(x for x in c.get(f"/api/documents/{did}/records").json()["rows"] if x["amount"] == 55555)
    assert c.get(f"/api/records/{r['id']}").json()["history"][0]["old"] == "5"


def test_event_stream_replays_missed_events(server):
    c = admin(server())
    biz = business(c)
    upload(c, biz, ("продажи.xlsx", xlsx(*SALES)))
    ev = c.get(f"/api/events?business_id={biz}").json()
    assert [e["type"] for e in ev][:2] == ["document.received", "document.stored"] and ev[-1]["type"] == "document.conclusion"
