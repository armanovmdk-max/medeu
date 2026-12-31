"""The program on a telephone: the door for Wi-Fi, sign-in by code, no secrets over the air."""

import asyncio
import json
import time

import httpx
import pytest
from starlette.testclient import TestClient

from audit.core import phone
from audit.core.config import get_settings
from audit.db.models import User
from audit.db.session import session_scope
from tests.server import ROOT, running
from tests.test_api import PW, admin, business, server  # noqa: F401


def _json(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def test_telephone_works_with_the_program_of_the_computer(tmp_path):
    """The real server: on, code, photo from the telephone, restart with the same address, off."""
    data = tmp_path / "data"
    with running(data) as (url, _):
        c = httpx.Client(base_url=url, trust_env=False, headers={"X-Audit": "1"})
        _json(c.post("/api/setup", json={"login": "owner", "password": PW}))
        b = _json(c.post("/api/businesses", json={"name": "Кафе"}))["id"]
        off = _json(c.get("/api/phone"))
        assert off == {"mode": "wifi", "on": False, "addresses": [], "switch": True}
        assert c.post("/api/phone/code", json={}).status_code == 409
        on = _json(c.put("/api/phone", json={"on": True}))
        assert on["on"] and all(a.startswith("http://") for a in on["addresses"])
        door = int(on["addresses"][0].rsplit(":", 1)[1]) if on["addresses"] else phone.FIRST_PORT
        base = on["addresses"][0] if on["addresses"] else f"http://127.0.0.1:{door}"  # a computer without a network
        if on["addresses"]:
            code = _json(c.post("/api/phone/code", json={}))
            assert code["items"][0]["address"] == base and len(code["code"]) == 8

            t = httpx.Client(base_url=base, trust_env=False, headers={"X-Audit": "1"})
            assert t.get("/").status_code == 200 and t.get("/api/businesses").status_code == 401
            s = _json(t.get("/api/session"))
            assert s["lan"] and s["user"] is None and not _json(c.get("/api/session"))["lan"]
            assert "Wi-Fi" in _json(t.post("/api/login", json={"login": "owner", "password": PW}), 403)["detail"]
            assert t.post("/api/pair", json={"code": "WRONG234"}).status_code == 401
            r = t.post("/api/pair", json={"code": f" {code['code'][:4].lower()}-{code['code'][4:]} "})
            assert _json(r)["login"] == "owner" and f"max-age={phone.DAYS * 86400}" in r.headers["set-cookie"].lower() and "httponly" in r.headers["set-cookie"].lower()

            assert [x["id"] for x in _json(t.get("/api/businesses"))] == [b]
            sent = _json(t.post(f"/api/businesses/{b}/documents", files={"files": ("касса.csv", "Дата;Выручка\n01.10.2026;1000\n".encode())}))
            assert len(sent["accepted"]) == 1
            for m, p, body in (("PUT", "/api/claude/key", {"key": "sk-ant-" + "x" * 30}), ("POST", f"/api/businesses/{b}/connections", {"system": "1c", "name": "1С", "base_url": "https://x.example", "password": "p", "read_only_user": True}),
                               ("PATCH", "/api/connections/1", {"password": "p"}), ("POST", "/api/users", {"login": "x", "password": PW}), ("PATCH", "/api/users/1", {"password": PW}), ("POST", "/api/password", {"old": PW, "new": PW}),
                               ("PUT", "/api/phone", {"on": False}), ("POST", "/api/phone/code", {}), ("POST", "/api/setup", {"login": "x", "password": PW})):
                assert "на самом компьютере" in _json(t.request(m, p, json=body), 403)["detail"], p
            assert not _json(c.get("/api/claude"))["key"]["set"]
            assert "Wi-Fi" in _json(c.get("/api/safety"))[0]["text"]
            keep = dict(t.cookies)
        port = int(url.rsplit(":", 1)[1])
    with running(data, port) as (url, _):  # after a restart the icon on the telephone still works
        c = httpx.Client(base_url=url, trust_env=False, headers={"X-Audit": "1"})
        _json(c.post("/api/login", json={"login": "owner", "password": PW}))
        again = _json(c.get("/api/phone"))
        assert again["on"] and (not on["addresses"] or base in again["addresses"])
        if on["addresses"]:
            assert _json(httpx.get(f"{base}/api/session", cookies=keep, trust_env=False))["user"]["login"] == "owner"
        assert not _json(c.put("/api/phone", json={"on": False}))["on"]
        with pytest.raises(httpx.TransportError):
            httpx.get(f"{base}/api/health", trust_env=False, timeout=3)
        assert _json(c.get("/api/health"))["ok"]
        assert {"phone.off"} <= {x["action"] for x in _json(c.get("/api/actions"))}


def test_only_home_networks_are_answered(server):  # noqa: F811
    for ip in ("192.168.1.7", "10.0.0.3", "172.20.10.2", "127.0.0.1", "fe80::1%en0", "::ffff:192.168.1.7"):
        assert phone.home(ip), ip
    for ip in ("8.8.8.8", "::ffff:8.8.8.8", "2a00:1450::1", "", "testclient", "0.0.0.0"):
        assert not phone.home(ip), ip
    app = server().app
    near = TestClient(app.state.door, base_url="http://192.168.1.5:8200", client=("192.168.1.7", 5000))
    far = TestClient(app.state.door, base_url="http://192.168.1.5:8200", client=("8.8.8.8", 5000))
    assert near.get("/api/health").status_code == 200 and far.get("/api/health").status_code == 403 and far.get("/").status_code == 403


def test_codes(monkeypatch):
    c = phone.Codes()
    a = c.new(1)
    assert [c.use(a) for _ in range(4)] == [1, 1, 1, None]
    old, other = c.new(1), c.new(2)
    new = c.new(1)
    assert c.use(old) is None and c.use(new) == 1 and c.use(other) == 2
    now = time.monotonic()
    monkeypatch.setattr(phone.time, "monotonic", lambda: now + phone.MINUTES * 60 + 5)
    assert c.use(new) is None and c.use("") is None


def test_the_telephone_gets_the_rights_of_its_owner(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phone, "addresses", lambda: ["192.168.1.5"])
    c = admin(server())
    mine, theirs = business(c, name="Своё"), business(c, name="Чужое")
    worker = _json(c.post("/api/users", json={"login": "cook", "password": PW, "role": "auditor", "businesses": [mine]}))["id"]
    _json(c.put("/api/phone", json={"on": True}))
    code = _json(c.post("/api/phone/code", json={"user_id": worker}))["code"]
    t = TestClient(c.app.state.door, base_url="http://192.168.1.5:8200", client=("192.168.1.7", 5000), headers={"X-Audit": "1"})
    assert _json(t.post("/api/pair", json={"code": code}))["login"] == "cook"
    assert [x["id"] for x in _json(t.get("/api/businesses"))] == [mine] and t.get(f"/api/businesses/{theirs}/documents").status_code == 404
    assert t.get("/api/users").status_code == 403

    c.post("/api/login", json={"login": "cook", "password": PW})
    assert c.post("/api/phone/code", json={"user_id": 1}).status_code == 403 and c.put("/api/phone", json={"on": False}).status_code == 403
    own = _json(c.post("/api/phone/code", json={}))["code"]
    with session_scope() as db:
        db.get(User, worker).active = False
    assert t.post("/api/pair", json={"code": own}).status_code == 401 and t.get("/api/businesses").status_code == 401

    wrong = [t.post("/api/pair", json={"code": f"AAAA{n:04d}"}).status_code for n in range(12)]
    assert wrong[0] == 401 and wrong[-1] == 429  # codes cannot be tried one after another
    c.post("/api/login", json={"login": "boss", "password": PW})
    _json(c.put("/api/phone", json={"on": False}))


def test_a_server_with_https_needs_no_door(server, monkeypatch):  # noqa: F811
    c = admin(server())
    monkeypatch.setattr(get_settings(), "host", "0.0.0.0")
    monkeypatch.setattr(get_settings(), "cookie_secure", True)
    c.cookies = {k: v for k, v in c.cookies.items()}
    p = _json(c.get("/api/phone", headers={"Host": "audit.example.kz"}))
    assert p == {"mode": "server", "on": True, "addresses": ["https://audit.example.kz"], "switch": False}
    assert c.put("/api/phone", json={"on": True}).status_code == 409
    code = _json(c.post("/api/phone/code", json={}, headers={"Host": "audit.example.kz"}))
    assert _json(c.post("/api/pair", json={"code": code["code"]}))["login"] == "boss"


def test_a_taken_port_is_not_shared():
    a = phone._listen(phone.FIRST_PORT + 5)
    b = phone._listen(a.getsockname()[1])
    assert a.getsockname()[1] != b.getsockname()[1]
    a.close()
    b.close()


def test_icon_of_the_program(server):  # noqa: F811
    c = server()
    m = c.get("/manifest.webmanifest")
    assert m.headers["content-type"] == "application/manifest+json"
    m = json.loads(m.content)
    assert m["display"] == "standalone" and m["start_url"] == "/"
    from io import BytesIO

    from PIL import Image

    for src, size in [(i["src"], i["sizes"]) for i in m["icons"]] + [("/img/app-180.png", "180x180")]:
        r = c.get(src)
        im = Image.open(BytesIO(r.content))
        assert r.headers["content-type"] == "image/png" and f"{im.width}x{im.height}" == size and "A" not in im.getbands()
    page = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "/manifest.webmanifest" in page and 'rel="apple-touch-icon" href="/img/app-180.png"' in page


def test_qr_is_a_square_with_three_corners():
    rows = phone.qr("http://192.168.1.5:8200/#pair=ABCD2345")
    n = len(rows)
    assert all(len(r) == n for r in rows) and (n - 17) % 4 == 0
    for y, x in ((0, 0), (0, n - 7), (n - 7, 0)):
        assert [r[x:x + 7] for r in rows[y:y + 7]] == ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"]


def test_closed_door_can_be_closed_again():
    asyncio.run(phone.Door(None).close())
