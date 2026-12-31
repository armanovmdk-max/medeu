"""Every API operation is tried as a stranger, as a viewer and as a person from another business."""

import mimetypes
import re
from pathlib import Path

from audit.core.config import get_settings
from audit.db.models import Business, Document, Record
from audit.db.session import session_scope
from tests.conftest import xlsx
from tests.test_api import PW, SALES, admin, business, server, upload, wait  # noqa: F401

OPEN = {("GET", "/api/health"), ("GET", "/api/session"), ("POST", "/api/setup"), ("POST", "/api/login"), ("POST", "/api/pair"), ("POST", "/api/logout"), ("GET", "/api/{rest}")}
OWN = {("POST", "/api/password"), ("POST", "/api/phone/code")}  # a viewer may change their own password and connect their own telephone
BODY = {
    ("PUT", "/api/businesses/{business_id}/consent"): {"data": True, "images": True, "person": "x"},
    ("POST", "/api/businesses/{business_id}/journals"): {"title": "x"},
    ("PATCH", "/api/journals/{journal_id}"): {"title": "x"},
    ("PUT", "/api/documents/{document_id}/mapping"): {"name": "Лист1", "header_row": 0, "dataset": "sales", "columns": {"0": "date", "3": "amount"}},
    ("POST", "/api/findings/{finding_id}/decision"): {"decision": "confirmed", "comment": "x"},
    ("POST", "/api/businesses/{business_id}/connections"): {"system": "1c", "name": "x", "base_url": "https://x.example", "read_only_user": True},
    ("PUT", "/api/phone"): {"on": True},
    ("PUT", "/api/connections/{connection_id}/control"): {"month": "2026-10", "kind": "sale", "value": 1},
    ("POST", "/api/businesses/{business_id}/erase"): {"name": "Чужое"},
    ("POST", "/api/connections/{connection_id}/sync"): {"period_from": "2026-10-01", "period_to": "2026-10-02"},
}


def operations(c):
    for path, methods in ((p, x) for p, x in c.app.openapi()["paths"].items() if p.startswith("/api/")):
        for m in methods:
            yield m.upper(), path


def call(c, method, path, ids):
    url = path
    for name in re.findall(r"{(\w+)}", path):
        default = {"key": "revenue", "fmt": "json", "rest": "x"}.get(name, 1)
        if name == "action":
            default = "reprocess" if "documents" in path else "stop"
        url = url.replace("{" + name + "}", str(ids.get(name, default)))
    kw = {"files": [("files", ("x.csv", b"a;b\n1;2"))]} if (method, path) == ("POST", "/api/businesses/{business_id}/documents") \
        else {} if method == "GET" else {"json": BODY.get((method, path), {})}
    return c.request(method, url, **kw)


def test_every_operation_checks_who_asks(server):  # noqa: F811
    c = admin(server())
    theirs, mine = business(c, name="Чужое"), business(c, name="Своё")
    doc = upload(c, theirs, ("продажи.xlsx", xlsx(*SALES)))["accepted"][0]["id"]
    upload(c, theirs, ("закуп.xlsx", xlsx(("Дата", "Поставщик", "Товар", "Количество", "Цена", "Сумма"), ("01.10.2026", "ТОО А", "Мясо", 10, 3000, 45000))))
    c.post(f"/api/businesses/{theirs}/journals", json={"title": "Касса"})
    c.post(f"/api/businesses/{theirs}/connections", json=BODY["POST", "/api/businesses/{business_id}/connections"])
    audit = c.post(f"/api/businesses/{theirs}/audits", json={}).json()["id"]
    a = wait(lambda: c.get(f"/api/audits/{audit}").json(), lambda x: x["status"] in ("done", "review"))
    ids = {"business_id": theirs, "document_id": doc, "audit_id": audit, "task_id": a["tasks"][0]["id"],
           "record_id": c.get(f"/api/documents/{doc}/records").json()["rows"][0]["id"], "page_id": c.get(f"/api/documents/{doc}").json()["pages"][0]["id"]}
    found = c.get(f"/api/audits/{audit}/findings").json()
    ids["finding_id"] = next(x["id"] for x in found["items"])
    for login, role in (("eye", "viewer"), ("aud", "auditor")):
        c.post("/api/users", json={"login": login, "password": PW, "role": role, "businesses": [mine]})
    ops = list(operations(c))
    assert len(ops) > 60

    c.post("/api/logout")
    for m, p in ops:
        if (m, p) not in OPEN:
            assert call(c, m, p, ids).status_code == 401, f"без входа: {m} {p}"

    c.post("/api/login", json={"login": "eye", "password": PW})
    for m, p in ops:
        if m != "GET" and (m, p) not in OPEN | OWN:
            assert call(c, m, p, {**ids, "business_id": mine}).status_code in (403, 404), f"просмотр: {m} {p}"

    c.post("/api/login", json={"login": "aud", "password": PW})
    for m, p in ops:
        if re.search(r"{\w+_id}", p):
            assert call(c, m, p, ids).status_code in (403, 404), f"чужое предприятие: {m} {p}"

    c.post("/api/login", json={"login": "boss", "password": PW})
    for m, p in ops:  # a page of another site cannot act through the browser of a user
        if m != "GET":
            r = c.request(m, re.sub(r"{\w+}", "1", p), json={}, headers={"X-Audit": ""})
            assert r.status_code == 403, f"без заголовка: {m} {p}"
            assert c.request(m, re.sub(r"{\w+}", "1", p), json={}, headers={"Origin": "https://evil.example"}).status_code == 403, f"чужой сайт: {m} {p}"
    with session_scope() as db:
        assert db.get(Business, theirs).name == "Чужое" and db.get(Document, doc).status == "done" and db.query(Record).count() == 3


def test_code_never_writes_to_connected_systems_or_calls_other_models():
    root = Path(__file__).parents[1]
    code = {p: p.read_text(encoding="utf-8") for d in ("audit", "frontend") for p in (root / d).rglob("*") if p.suffix in (".py", ".js", ".html")}
    for p, text in code.items():
        assert not re.search(r"openai|gpt-\d|gemini|mistral|langchain", text, re.I), p
        assert not re.search(r"sk-ant-[a-z0-9]{8}", text), p
        if p.suffix == ".js":
            assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", text), p
            assert not re.search(r"(fetch|EventSource|from|import)\s*\(?\s*['\"`]https?:", text), p
        if "connectors" in p.parts and p.name != "transport.py":
            assert not re.search(r"\.(put|patch|delete|request)\(|httpx\.(get|post|Client|AsyncClient)", text), p


def test_uploaded_file_is_never_run_as_a_page(server):  # noqa: F811
    c = admin(server())
    b = business(c)
    r = c.post(f"/api/businesses/{b}/documents", files=[("files", ("x.html", b"<script>alert(1)</script>")), ("files", ("../../evil.csv", "Дата;Выручка\n01.10.2026;5".encode()))]).json()
    assert [x["name"] for x in r["rejected"]] == ["x.html"]
    d = r["accepted"][0]
    assert "/" not in d["name"] and ".." not in d["name"]
    f = c.get(f"/api/documents/{d['id']}/file")
    assert f.headers["x-content-type-options"] == "nosniff" and f.headers["content-disposition"].startswith("attachment")


def test_interface_does_not_depend_on_file_types_of_the_computer(server, monkeypatch):  # noqa: F811
    """Windows keeps file types in the registry. With `text/plain` for .js the browser refuses to run the interface."""
    mimetypes.init()
    monkeypatch.setitem(mimetypes.types_map, ".js", "text/plain")
    monkeypatch.setitem(mimetypes.types_map, ".css", "text/plain")
    monkeypatch.setitem(mimetypes._db.types_map[True], ".js", "text/plain")
    monkeypatch.setitem(mimetypes._db.types_map[True], ".css", "text/plain")
    c = server()
    got = {p: c.get(p).headers["content-type"].split(";")[0] for p in ("/", "/js/app.js", "/js/views/command.js", "/css/app.css", "/icon.svg", "/img/core.webp", "/img/team.webm", "/img/team.mp4")}
    assert got == {"/": "text/html", "/js/app.js": "text/javascript", "/js/views/command.js": "text/javascript", "/css/app.css": "text/css", "/icon.svg": "image/svg+xml",
                   "/img/core.webp": "image/webp", "/img/team.webm": "video/webm", "/img/team.mp4": "video/mp4"}


def test_a_stranger_behind_the_proxy_does_not_lock_everybody_out(server, monkeypatch):  # noqa: F811
    """Through an HTTPS entrance all requests come from one address: failures are counted by the visitor the entrance names."""
    c = server()
    admin(c)
    monkeypatch.setattr(get_settings(), "behind_proxy", True)

    def sign_in(login, password, via):
        return c.post("/api/login", json={"login": login, "password": password}, headers={"X-Forwarded-For": via}).status_code

    codes = [sign_in(f"nobody{n}", "guess-guess", f"1.2.3.{n}, 203.0.113.9") for n in range(9)]
    assert codes[0] == 401 and codes[-1] == 429, "the first address is invented by the stranger and does not help"
    assert sign_in("boss", PW, "198.51.100.7") == 200
