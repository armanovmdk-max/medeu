"""The server as the user starts it: `python -m audit serve`."""

import contextlib
import json
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time

import httpx

from tests.server import ROOT, running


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


def test_double_click_starts_once(tmp_path):
    """Two quick clicks start one program on the next free port; a slow one is waited for, never started twice."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AUDIT_", "ANTHROPIC_"))} | {"AUDIT_DATA_DIR": str(tmp_path / "data"), "AUDIT_BACKUP_HOURS": "0", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    logs = [tmp_path / f"{i}.txt" for i in range(2)]
    text = [""] * 2
    with socket.socket() as other:
        for port in random.sample(range(20000, 30000), 50):  # below the ports the system gives to the tests running beside
            with contextlib.suppress(OSError):
                other.bind(("127.0.0.1", port))
                break
        other.listen()
        env["AUDIT_PORT"] = str(other.getsockname()[1])
        cmd = [sys.executable, "-m", "audit", "start", "--no-browser"]
        with logs[0].open("wb") as a, logs[1].open("wb") as b:
            both = [subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=f, stderr=f) for f in (a, b)]
            try:
                for _ in range(900):
                    text = [x.read_text(encoding="utf-8") for x in logs]
                    if any("Готово" in t for t in text) and any(p.poll() is not None for p in both):
                        break
                    time.sleep(0.1)
                main = 0 if "Готово" in text[0] else 1
                assert both[main].poll() is None and both[1 - main].poll() == 0, text
                url = re.search(r"http://127\.0\.0\.1:(\d+)", text[main])
                assert int(url[1]) > int(env["AUDIT_PORT"]) and f"уже работает: {url[0]}" in text[1 - main]
                assert httpx.get(f"{url[0]}/api/health", trust_env=False).json()["app"] == "ai-audit"
                third = subprocess.run([*cmd[:3], "serve"], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
                assert third.returncode == 1 and url[0] in third.stdout
            finally:
                for p in both:
                    p.kill()
                    p.wait(20)


def test_another_program_on_the_port_is_not_ours():
    """An answer that is not HTTP must not stop the wait for our server: the browser would never open."""
    from audit.cli import _answers

    with socket.create_server(("127.0.0.1", 0)) as other:
        def echo() -> None:
            conn, _ = other.accept()
            with conn:
                conn.sendall(conn.recv(4096))

        t = threading.Thread(target=echo, daemon=True)
        t.start()
        assert _answers(f"http://127.0.0.1:{other.getsockname()[1]}") is False
        t.join(5)
