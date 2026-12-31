"""Automatic work of a connection from the first check to the finished audit, over a real network connection to fake iiko and 1C."""

import os
import shutil
import time
from datetime import date, datetime, timedelta, timezone

import pytest

from audit.connectors import folder
from audit.connectors.service import next_time, plan_of, window
from audit.core import config
from audit.db.models import Connection, Document, Plan, Record
from audit.db.session import session_scope
from tests.conftest import xlsx
from tests.fake_systems import serve
from tests.test_api import PW, admin, business, server, upload, wait  # noqa: F401


@pytest.fixture
def outside():
    with serve() as s:
        yield s


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setenv("AUDIT_AUTO_SECONDS", "0.1")
    monkeypatch.setattr("audit.connectors.transport.ReadOnlyClient.pause", 0.01)
    monkeypatch.setattr(folder, "QUIET", 0)
    monkeypatch.setattr(folder, "PAUSE", 0.05)
    yield


def fresh(server):  # noqa: F811
    config.get_settings.cache_clear()
    return admin(server())


def connect(c, biz, system, url, **kw):
    r = c.post(f"/api/businesses/{biz}/connections", json={"system": system, "name": kw.pop("name", system), "base_url": url, "login": "audit", "password": "123", "read_only_user": True, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def conn(c, biz, cid):
    return next(x for x in c.get(f"/api/businesses/{biz}/connections").json() if x["id"] == cid)


def rested(c, biz, cid, timeout=40):
    """After the load and everything that follows it."""
    return wait(lambda: conn(c, biz, cid), lambda x: x["status"] in ("ok", "error") and not (x["plan"] or {}).get("waiting"), timeout)


def due(cid):
    with session_scope() as db:
        plan_of(db, cid).next_at = datetime.now(timezone.utc) - timedelta(hours=5)


def audits(c, biz):
    return c.get(f"/api/businesses/{biz}/audits").json()


def test_time_of_the_next_load():
    p = Plan(every="day", at="04:00")
    assert next_time(p, datetime(2026, 12, 31, 3, 0)) == datetime(2026, 12, 31, 4, 0).astimezone()
    assert next_time(p, datetime(2026, 12, 31, 4, 0)) == datetime(2027, 1, 1, 4, 0).astimezone()
    assert next_time(Plan(every="week", at="04:00"), datetime(2026, 12, 31, 5, 0)) == datetime(2027, 1, 4, 4, 0).astimezone(), "Monday"
    assert next_time(Plan(every="hour", at="04:00"), datetime(2026, 12, 31, 5, 10)) == datetime(2026, 12, 31, 6, 10).astimezone()
    assert next_time(Plan(every="", at="04:00")) is None
    assert [window(n, date(2026, 2, 15)) for n in (1, 2, 3, 12)] == [date(2026, 2, 1), date(2026, 1, 1), date(2025, 12, 1), date(2025, 3, 1)]


def test_iiko_from_check_to_automatic_audit(server, outside):  # noqa: F811
    c = fresh(server)
    b = business(c)
    cid = connect(c, b, "iiko", outside.url)
    assert conn(c, b, cid)["plan"] is None and c.post(f"/api/connections/{cid}/test").json()["status"] == "ok"

    # every section is tried, nothing is saved
    outside.refuse_writeoffs = True
    c.post(f"/api/connections/{cid}/probe")
    x = wait(lambda: conn(c, b, cid), lambda x: x["access"] and x["status"] != "sync")
    got = {i["key"]: i for i in x["access"]["items"]}
    assert len(got) == 13 and got["sales"]["state"] == "ok" and got["sales"]["records"] == 14 and got["transfers"]["state"] == "empty" and got["sales"]["use"]
    assert got["writeoffs"]["state"] == "error" and "Недостаточно прав" in got["writeoffs"]["text"], "a refusal with code 200 is not an empty section"
    with session_scope() as db:
        assert db.query(Document).count() == 0
    outside.refuse_writeoffs = False

    # a missed load is done as soon as the program works again, the audit follows
    r = c.put(f"/api/connections/{cid}/plan", json={"every": "day", "at": "04:00", "months": 2})
    assert r.status_code == 200 and r.json()["plan"]["next_at"] and not audits(c, b), "saving a schedule loads nothing by itself"
    due(cid)
    a = wait(lambda: audits(c, b), bool)[0]
    a = wait(lambda: c.get(f"/api/audits/{a['id']}").json(), lambda v: v["status"] in ("done", "review", "error"))
    assert a["status"] in ("done", "review") and a["title"].startswith("Автоаудит от ") and a["period_from"] == window(2, date.today()).isoformat()
    x = conn(c, b, cid)
    assert x["plan"]["last"]["ok"] and x["plan"]["last"]["audit_id"] == a["id"] and x["plan"]["last"]["auto"] and datetime.fromisoformat(x["plan"]["next_at"]) > datetime.now(timezone.utc)
    days = (date.today() - window(2, date.today())).days + 1
    with session_scope() as db:
        assert sum(r.amount for r in db.query(Record).filter_by(kind="sale")) == days * 18000

    # the same numbers in both programs: that is how the connection is accepted
    month = f"{date.today():%Y-%m}"
    t = c.get(f"/api/connections/{cid}/control").json()
    sale = next(r for r in t["rows"] if (r["month"], r["kind"]) == (month, "sale"))
    assert sale["amount"] == date.today().day * 18000 and sale["rows"] == date.today().day and sale["state"] is None and "OLAP" in sale["where"]
    t = c.put(f"/api/connections/{cid}/control", json={"month": month, "kind": "sale", "value": sale["amount"] + 0.4}).json()
    assert (t["checked"], t["same"]) == (1, 1)
    t = c.put(f"/api/connections/{cid}/control", json={"month": month, "kind": "sale", "value": sale["amount"] + 5000}).json()
    row = next(r for r in t["rows"] if r["state"])
    assert (t["same"], row["state"], row["difference"], row["by"]) == (0, "differs", -5000, "boss")
    assert c.put(f"/api/connections/{cid}/control", json={"month": month, "kind": "sale", "value": None}).json()["checked"] == 0
    assert c.put(f"/api/connections/{cid}/control", json={"month": month, "kind": "x", "value": 1}).status_code == 422

    # nothing new: no second audit. A changed price: a new one
    due(cid)
    wait(lambda: conn(c, b, cid), lambda v: v["plan"]["last"]["documents"] == 0 and v["status"] == "ok")
    time.sleep(0.5)
    assert len(audits(c, b)) == 1
    outside.price = 2000
    due(cid)
    wait(lambda: audits(c, b), lambda v: len(v) == 2)
    with session_scope() as db:
        used = [d.id for d in db.query(Document) if d.status != "rejected"]
        assert sum(r.amount for r in db.query(Record).filter(Record.kind == "sale", Record.document_id.in_(used))) == days * 20000, "months are replaced, not added"
    assert outside.writes == [] and outside.sessions == 0, "only reading, every session is closed"


def test_1c_over_the_network_and_rights(server, outside):  # noqa: F811
    c = fresh(server)
    b = business(c)
    cid = connect(c, b, "1c", outside.url + "/base")
    c.post(f"/api/connections/{cid}/probe")
    x = wait(lambda: conn(c, b, cid), lambda x: x["access"] and x["status"] != "sync")
    got = {i["key"]: i for i in x["access"]["items"]}
    assert got["sales"]["state"] == got["purchases"]["state"] == "ok"
    assert "не хватает прав" in got["writeoffs"]["text"] and "Доступ запрещен" in got["writeoffs"]["text"], "a document without rights is not a wrong password"
    assert "в OData нет документов" in got["payroll"]["text"]
    r = c.patch(f"/api/connections/{cid}", json={"password": "wrong"})
    assert r.status_code == 200 and "Неверный логин или пароль" in c.post(f"/api/connections/{cid}/test").json()["text"]
    c.patch(f"/api/connections/{cid}", json={"password": "123"})
    start = date.today().replace(day=1)
    c.post(f"/api/connections/{cid}/sync", json={"period_from": f"{start}", "period_to": f"{date.today()}", "datasets": ["sales", "purchases", "writeoffs", "cash"]})
    x = wait(lambda: conn(c, b, cid), lambda x: x["synced_at"] and x["status"] != "sync")
    n = sum(1 for d in range(1, date.today().day + 1) if d % 5 == 1)
    t = {r["kind"]: r for r in c.get(f"/api/connections/{cid}/control").json()["rows"]}
    assert (t["sale"]["amount"], t["sale"]["documents"], t["purchase"]["amount"]) == (n * 50000, n, n * 20000)
    assert x["status"] == "ok" and "Не загружено разделов: 1" in x["status_text"]
    assert not audits(c, b), "a load by hand starts no audit"
    assert outside.writes == []


def test_unavailable_server_is_tried_again_later(server, outside):  # noqa: F811
    c = fresh(server)
    b = business(c)
    cid = connect(c, b, "iiko", outside.url)
    c.put(f"/api/connections/{cid}/plan", json={"every": "day", "at": "04:00", "months": 1})
    outside.licences = 0
    due(cid)
    x = wait(lambda: conn(c, b, cid), lambda v: v["plan"]["last"])
    assert "Нет свободной лицензии" in x["status_text"] and outside.reads == 1, "one attempt: a second one would ask for one more licence"
    soon = datetime.fromisoformat(x["plan"]["next_at"]) - datetime.now(timezone.utc)
    assert soon <= timedelta(hours=1), "not tomorrow"
    outside.licences = 1
    due(cid)
    wait(lambda: audits(c, b), bool)
    assert conn(c, b, cid)["plan"]["last"]["ok"]


def test_exchange_folder(server, tmp_path):  # noqa: F811
    c = fresh(server)
    b, box = business(c), tmp_path / "обмен"
    (box / "касса").mkdir(parents=True)
    rows = lambda *d: xlsx(("Дата", "Товар", "Количество", "Сумма"), *(((f"{x:02d}.10.2026"), "Плов", 1, 100 * x) for x in d)).getvalue()  # noqa: E731
    (box / "продажи.xlsx").write_bytes(rows(1, 2))
    (box / "касса" / "~$продажи.xlsx").write_bytes(b"x")
    (box / "касса" / "readme.exe").write_bytes(b"MZ")
    (box / "сломан.pdf").write_bytes(b"\x00\x00\x00\x00")
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in box.rglob("*") if p.is_file()}
    for bad in ("обмен", str(tmp_path / "нет"), str(config.get_settings().data_dir), str(config.get_settings().data_dir / "originals"), str(tmp_path)):
        assert c.post(f"/api/businesses/{b}/connections", json={"system": "folder", "name": "x", "base_url": bad}).status_code == 422, bad
    cid = connect(c, b, "folder", str(box), name="Папка")
    c.put(f"/api/connections/{cid}/plan", json={"every": "hour", "months": 12})
    due(cid)
    a = wait(lambda: audits(c, b), bool)
    x = rested(c, b, cid)
    assert "1 новый файл" in x["status_text"] and "сломан.pdf" in x["status_text"] and len(a) == 1
    used = lambda: [(d["name"], d["record_count"]) for d in c.get(f"/api/businesses/{b}/documents").json() if d["status"] != "rejected"]  # noqa: E731
    assert used() == [("продажи.xlsx", 2)]

    (box / "продажи.xlsx").write_bytes(rows(1, 2, 3))  # the export was made again with one more day
    os.utime(box / "продажи.xlsx", (time.time() - 60, time.time() - 60))
    due(cid)
    wait(used, lambda v: v == [("продажи.xlsx", 3)])
    rested(c, b, cid)
    (box / "продажи.xlsx").write_bytes(rows(4, 5))  # another period under the same name: both are needed
    due(cid)
    wait(used, lambda v: sorted(v) == [("продажи.xlsx", 2), ("продажи.xlsx", 3)])
    rested(c, b, cid)
    shutil.copy(box / "продажи.xlsx", box / "касса" / "копия.xlsx")  # the same content is not counted twice
    due(cid)
    wait(lambda: conn(c, b, cid), lambda v: v["plan"]["last"]["documents"] == 0 and v["status"] == "ok")
    assert len(used()) == 2 and conn(c, b, cid)["status_text"] == "Новых файлов нет"
    left = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in box.rglob("*") if p.is_file()}
    assert all(left[p] == v for p, v in before.items() if p.name != "продажи.xlsx"), "the folder is only read"


def test_exchange_folder_of_an_open_server(env, tmp_path, monkeypatch):
    root = tmp_path / "exchange"
    (root / "a").mkdir(parents=True)
    (tmp_path / "secret").mkdir()
    monkeypatch.setenv("AUDIT_HOST", "0.0.0.0")
    config.get_settings.cache_clear()
    with pytest.raises(folder.ConnectorError, match="AUDIT_EXCHANGE_DIR"):
        folder.check_folder(str(root))
    monkeypatch.setenv("AUDIT_EXCHANGE_DIR", str(root))
    config.get_settings.cache_clear()
    assert folder.check_folder(str(root / "a")) == (root / "a").resolve()
    if os.name == "posix":
        (root / "link").symlink_to(tmp_path / "secret")
        (root / "a" / "x.csv").symlink_to(tmp_path / "secret")
        with pytest.raises(folder.ConnectorError):
            folder.check_folder(str(root / "link"))
        assert list(folder.files(root / "a")) == []
    with pytest.raises(folder.ConnectorError):
        folder.check_folder(str(tmp_path / "secret"))


def test_client_is_deleted_without_a_trace(server, outside):  # noqa: F811
    c = fresh(server)
    b, other = business(c, name="Кафе Арман"), business(c, name="Другой")
    same = xlsx(("Дата", "Товар", "Количество", "Сумма"), ("01.10.2026", "Общий", 1, 100)).getvalue()
    upload(c, b, ("общий.xlsx", same), ("тайна.csv", "Дата;Товар;Сумма\n01.10.2026;СекретныйТовар;500".encode()))
    upload(c, other, ("общий.xlsx", same))
    cid = connect(c, b, "iiko", outside.url)
    c.post("/api/backups")
    c.post(f"/api/businesses/{b}/audits", json={})
    s = config.get_settings()
    assert len(list(s.originals_dir.iterdir())) == 2
    assert c.request("DELETE", f"/api/businesses/{b}").status_code == 409, "one click is not enough for a real client"
    assert c.post(f"/api/businesses/{b}/erase", json={"name": "Кафе"}).status_code == 422
    r = c.post(f"/api/businesses/{b}/erase", json={"name": "Кафе Арман"})
    assert r.status_code == 200 and r.json()["documents"] == 2, r.text
    assert [x["name"] for x in c.get("/api/businesses").json()] == ["Другой"]
    assert len(list(s.originals_dir.iterdir())) == 1 == len(list((s.backups_dir / "originals").iterdir())), "a file of another client stays"
    assert len(c.get("/api/backups").json()["items"]) == 1
    with session_scope() as db:
        assert not db.get(Connection, cid) and not db.get(Plan, cid)
    c.post("/api/logout")
    left = [p for p in s.data_dir.rglob("*") if p.is_file() and p.parent.name != "logs" and "СекретныйТовар".encode() in p.read_bytes()]
    assert left == [], "neither in the database nor in its copies"


def test_guides_and_safety(server):  # noqa: F811
    c = fresh(server)
    g = c.get("/api/guides").json()
    assert set(g) == {"1c", "iiko", "folder"} and all(x["brief"] and x["sections"] for x in g.values())
    objects = " ".join(" ".join(r) for s in g["1c"]["sections"] for r in (s.get("table") or {"rows": []})["rows"])
    assert "РеализацияТоваровУслуг" in objects and "Хозрасчетный" in objects
    for k in g:
        r = c.get(f"/api/guides/{k}/pdf")
        assert r.status_code == 200 and r.content.startswith(b"%PDF") and len(r.content) > 20000
    assert c.get("/api/guides/x/pdf").status_code == 404
    safe = {x["title"]: x for x in c.get("/api/safety").json()}
    assert safe["Доступ к программе"]["state"] == "good" and "BitLocker" in safe["Документы и база"]["text"]
    if os.name == "posix":
        assert safe["Папка с данными"]["state"] == "good" and config.get_settings().data_dir.stat().st_mode & 0o077 == 0


def test_control_does_not_count_excluded_rows(server, outside):  # noqa: F811
    c = fresh(server)
    b = business(c)
    cid = connect(c, b, "iiko", outside.url)
    first = date.today().replace(day=1)
    c.post(f"/api/connections/{cid}/sync", json={"period_from": f"{first}", "period_to": f"{date.today()}", "datasets": ["sales"]})
    wait(lambda: conn(c, b, cid), lambda x: x["synced_at"] and x["status"] != "sync")
    doc = c.get(f"/api/businesses/{b}/documents").json()[0]["id"]
    wait(lambda: c.get(f"/api/documents/{doc}").json(), lambda x: x["status"] not in ("queued", "processing"))
    with session_scope() as db:
        db.query(Document).filter_by(id=doc).update({"status": "rejected"})
    assert c.get(f"/api/connections/{cid}/control").json()["rows"] == []
