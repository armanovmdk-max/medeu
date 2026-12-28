"""The server as the user starts it: `python -m audit serve`."""

import json
import threading
import time

import httpx

from tests.server import running


def _read(url, cookies, got, stop, after=0):
    with httpx.Client(trust_env=False, cookies=cookies, timeout=20) as c, c.stream("GET", f"{url}/api/stream", params={"after": after}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("data: "):
                got.append(json.loads(line[6:]))
                if stop(got[-1]):
                    return


def test_live_stream_restart_and_shutdown(tmp_path):
    data = tmp_path / "data"
    with running(data) as (url, proc):
        c = httpx.Client(base_url=url, trust_env=False, headers={"X-Audit": "1"})
        page = c.get("/")
        assert page.status_code == 200 and "script-src 'self'" in page.headers["content-security-policy"]
        assert c.get("/js/app.js").headers["content-type"].startswith("text/javascript")
        for secret in ("/../data/audit.db", "/%2e%2e/.env", "/..%2f..%2f.env"):
            assert c.get(secret).status_code == 404
        assert c.get("/api/stream").status_code == 401
        assert c.post("/api/setup", json={"login": "a", "password": "password-1"}).status_code == 200
        biz = c.post("/api/businesses", json={"name": "Т"}).json()["id"]

        got: list[dict] = []
        t = threading.Thread(target=_read, args=(url, dict(c.cookies), got, lambda e: e["type"] == "document.conclusion"), daemon=True)
        t.start()
        time.sleep(0.5)
        csv = "Дата;Выручка\n01.10.2026;1000\n02.10.2026;2000\n".encode()
        doc = c.post(f"/api/businesses/{biz}/documents", files={"files": ("в.csv", csv)}).json()["accepted"][0]
        t.join(15)
        assert not t.is_alive()
        types = [e["type"] for e in got]
        assert types[0] == "document.received" and {"document.stored", "document.table", "document.conclusion"} <= set(types)

        missed: list[dict] = []  # a tab that slept asks for what it did not see
        first = got[0]["id"]
        _read(url, dict(c.cookies), missed, lambda e: e["type"] == "document.conclusion", after=first)
        assert [e["id"] for e in missed if e["id"]] == [e["id"] for e in got if e["id"] and e["id"] > first]

        idle: list[dict] = []  # an open stream must not keep the server from stopping
        hang = threading.Thread(target=lambda: _quiet(_read, url, dict(c.cookies), idle, lambda e: False), daemon=True)
        hang.start()
        time.sleep(0.3)
        t0 = time.time()
        proc.terminate()
        proc.wait(12)
        assert time.time() - t0 < 10

    with running(data) as (url, _):  # everything is on the disk
        c = httpx.Client(base_url=url, trust_env=False, headers={"X-Audit": "1"})
        assert c.get("/api/session").json()["setup"] is False
        assert c.post("/api/login", json={"login": "a", "password": "password-1"}).status_code == 200
        d = c.get(f"/api/documents/{doc['id'] if isinstance(doc, dict) else doc}").json()
        assert d["status"] == "done" and d["record_count"] == 2


def _quiet(fn, *a):
    try:
        fn(*a)
    except httpx.HTTPError:
        pass
