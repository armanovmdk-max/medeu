"""1C and iiko: read-only locks and loading, against local emulators of the APIs."""

import json
import re
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select

from audit.connectors import transport
from audit.connectors.iiko import Iiko
from audit.connectors.onec import ALLOW, DEFAULT, OneC
from audit.connectors.service import ConnectorService, months, schedule
from audit.connectors.transport import ConnectorError, ReadOnlyClient, WriteForbidden
from audit.core import vault
from audit.db.models import Connection, Document, Plan, Record
from audit.db.session import session_scope
from audit.engine.detectors import Detectors
from audit.engine.ledger import Scope, load
from tests.conftest import settle


class Server(httpx.AsyncBaseTransport):
    def __init__(self, answers):
        self.answers, self.seen = answers, []

    async def handle_async_request(self, request):
        self.seen.append(request)
        a = self.answers(request.url.path, parse_qs(urlsplit(str(request.url)).query))
        if isinstance(a, tuple):
            return httpx.Response(a[0], text=a[1], headers=a[2] if len(a) > 2 else {})
        return httpx.Response(200, content=a if isinstance(a, bytes) else a.encode() if isinstance(a, str) else json.dumps(a, ensure_ascii=False).encode())


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "MERGE", "OPTIONS"])
async def test_changing_methods_never_leave_the_computer(method):
    srv = Server(lambda p, q: "ok")
    async with ReadOnlyClient("http://1c.local/base", (r"/odata/.*",), transport=srv) as c:
        with pytest.raises(WriteForbidden):
            await c._http.request(method, "http://1c.local/base/odata/x", content=b"{}")
    assert srv.seen == [] and not any(hasattr(ReadOnlyClient, m) for m in ("post", "put", "patch", "delete", "request"))


async def test_host_path_and_redirect_locks():
    srv = Server(lambda p, q: (302, "", {"location": "http://evil.example/"}))
    async with ReadOnlyClient("http://1c.local/base", (r"/odata/standard\.odata/Document_X",), transport=srv) as c:
        for url in ("http://other.local/base/odata/standard.odata/Document_X", "http://1c.local:8080/base/odata/standard.odata/Document_X", "http://1c.local/base/odata/standard.odata/Document_X/Post",
                    "http://1c.local/other/odata/standard.odata/Document_X", "http://1c.local/base/odata/standard.odata/Document_X/../../../admin"):
            with pytest.raises(WriteForbidden):
                await c._http.get(url)
        assert srv.seen == []
        with pytest.raises(ConnectorError, match="перенаправляет"):
            await c.get("/odata/standard.odata/Document_X")
        assert len(srv.seen) == 1


def test_only_reading_paths_of_1c_are_allowed():
    ok = lambda path: any(re.fullmatch(a, f"/odata/standard.odata/{path}") for a in ALLOW)  # noqa: E731
    assert all(map(ok, ("", "Document_Реализация", "ChartOfAccounts_Типовой", "AccountingRegister_Типовой/Balance(Period=datetime'2026-12-01T00:00:00')")))
    assert not any(map(ok, ("Document_Реализация(guid'1')/Post", "Document_Реализация(guid'1')/Unpost()", "AccountingRegister_Типовой/Balance(x)/Post", "AccumulationRegister_X(Recorder='1')", "Task_X/ExecuteTask", "BusinessProcess_X", "Constant_X")))


def test_addresses():
    for bad in ("ftp://x", "http://user:p@x", "http://169.254.169.254", "http://0.0.0.0", "https://x/?a=1", "http://8.8.8.8"):
        with pytest.raises(ConnectorError):
            transport.check_address(bad)
    assert transport.check_address("http://127.0.0.1:8080/base/") == "http://127.0.0.1:8080/base"


def iiko(path, q):
    if path.endswith("/auth"):
        assert q["pass"] == ["40bd001563085fc35165329ea1ff5c5ecbdbbeef"]  # sha1("123")
        return "token-1"
    if path.endswith("/logout"):
        return "ok"
    if path.endswith("/departments/"):
        return "<corporateItemDtoes><corporateItemDto><id>d</id><name>Зал</name><type>DEPARTMENT</type></corporateItemDto></corporateItemDtoes>"
    if path.endswith("/olap"):
        rows = q["agr"]
        if q["report"] == ["TRANSACTIONS"]:  # one movement stands on the store and on the account of shortages
            row = lambda kind, item, store, a, b, x, y: (f"<r><DateTime.DateTyped>2026-11-30T23:00:00</DateTime.DateTyped><TransactionType>{kind}</TransactionType><Document>41</Document><Product.Name>{item}</Product.Name><Product.MeasureUnit>кг</Product.MeasureUnit>"  # noqa: E731
                                                         f"<Store>{store}</Store><Department>Зал</Department><Amount.In>{a}</Amount.In><Amount.Out>{b}</Amount.Out><Sum.Incoming>{x}</Sum.Incoming><Sum.Outgoing>{y}</Sum.Outgoing></r>")
            return "<report>" + row("INVENTORY_CORRECTION", "Мясо", "Кухня", 0, 3, 0, 9000) + row("INVENTORY_CORRECTION", "Мясо", "", 3, 0, 9000, 0) + row("INVENTORY_CORRECTION", "Рис", "Кухня", 2, 0, 1240, 0) + row("INVOICE", "Рис", "Кухня", 9, 0, 5580, 0) + "</report>"
        if "DishDiscountSumInt" in rows:
            return ("<report><r><OpenDate>05.11.2026</OpenDate><DishName>Плов</DishName><WaiterName>А</WaiterName><PayTypes>Наличные</PayTypes><DishAmountInt>2</DishAmountInt><DishDiscountSumInt>4800</DishDiscountSumInt>"
                    "<ProductCostBase.ProductCost>1500</ProductCostBase.ProductCost></r></report>")
        if "DishReturnSum" in rows:
            return "<report><r><OpenDate>06.11.2026</OpenDate><OrderNum>7</OrderNum><WaiterName>А</WaiterName><DishReturnSum>-2400</DishReturnSum></r></report>"
        return "<report/>"
    if path.endswith("incomingInvoice"):
        return ("<incomingInvoiceDtoes><document><incomingDocumentNumber>77</incomingDocumentNumber><dateIncoming>2026-11-03T10:00:00</dateIncoming><supplier>s1</supplier><status>PROCESSED</status><items><item>"
                "<product>p1</product><amount>10</amount><actualAmount>9</actualAmount><price>620</price><sum>6200</sum></item></items></document></incomingInvoiceDtoes>")
    if path.endswith("/suppliers"):
        return "<employees><employee><id>s1</id><name>ТОО Рис</name></employee></employees>"
    if path.endswith("/products/list"):
        return [{"id": "p1", "name": "Рис"}, {"id": "p2", "name": "Плов"}]
    if path.endswith("/writeoff"):
        return {"result": "SUCCESS", "response": [{"dateIncoming": "2026-11-04T12:00", "documentNumber": "5", "comment": "порча", "items": [{"productId": "p1", "amount": 1, "cost": 620}]}]}
    if path.endswith("/cashshifts/list"):
        return [{"openDate": "2026-11-05T09:00:00", "sessionNumber": 3, "salesCash": 4800, "payIn": 0, "payOut": -300, "cashRemain": 4500}]
    if path.endswith("/internalTransfer"):
        return {"result": "SUCCESS", "response": [{"dateIncoming": "2026-11-06T12:00", "documentNumber": "8", "storeFromId": "x", "storeToId": "y", "items": [{"productId": "p1", "amount": 2, "cost": 1240}]}]}
    if path.endswith("/events/metadata"):
        return "<groupsList><group><id>1</id><name>Заказы</name><type><id>orderCancel</id><name>Удаление блюда из заказа</name></type><type><id>login</id><name>Вход</name></type></group></groupsList>"
    if path.endswith("/events"):
        ev = lambda kind, **a: f"<event><id>1</id><type>{kind}</type><date>2026-11-05T21:15:00.000+05:00</date>" + "".join(f"<attribute><name>{k}</name><value>{v}</value></attribute>" for k, v in a.items()) + "</event>"  # noqa: E731
        return "<eventsList>" + ev("orderCancel", user="e1", orderNum="15", sum="2400.00") + ev("login", user="e1") + "<revision>7</revision></eventsList>"
    if path.endswith("/corporation/stores"):
        return "<corporateItemDtoes><corporateItemDto><id>x</id><name>Кухня</name><type>STORE</type></corporateItemDto></corporateItemDtoes>"
    if path.endswith("/stores"):
        return [{"store": "x", "product": "p1", "amount": 12.5, "sum": 7750}]
    if path.endswith("/getAll"):
        return {"assemblyCharts": [{"assembledProductId": "p2", "assembledAmount": 10, "items": [{"productId": "p1", "amountIn": 1.2}]}]}
    if path.endswith("/attendance"):
        return "<attendances><attendance><employeeId>e1</employeeId><dateFrom>2026-11-05T09:00:00+05:00</dateFrom><dateTo>2026-11-05T19:30:00+05:00</dateTo></attendance></attendances>"
    if path.endswith("/employees"):
        return "<employees><employee><id>e1</id><name>Повар</name></employee></employees>"
    return 404, "no"


def onec(path, q):
    name = path.rsplit("/", 1)[1]
    if not name:
        return {"value": [{"name": n} for n in ("Document_РеализацияТоваровУслуг", "Document_ПоступлениеТоваровУслуг", "Document_ПриходныйКассовыйОрдер", "Catalog_Контрагенты", "Catalog_Номенклатура")]}
    if name == "Catalog_Контрагенты":
        return {"value": [{"Ref_Key": "k1", "Description": "ТОО Альфа"}]}
    if name == "Catalog_Номенклатура":
        return {"value": [{"Ref_Key": "n1", "Description": "Рис"}]}
    assert "Posted eq true" in q["$filter"][0] and "2026-11-01" in q["$filter"][0]
    skip = int(q["$skip"][0])
    if name == "Document_РеализацияТоваровУслуг":  # two pages
        rows = [{"Date": "2026-11-05T00:00:00", "Number": f"{i}", "Контрагент_Key": "k1", "СуммаДокумента": 100, "Posted": True, "DeletionMark": False, "Товары": [{"Номенклатура_Key": "n1", "Количество": 2, "Цена": 50, "Сумма": 100}]}
                for i in range(700)]
        return {"value": rows[skip:skip + 500]}
    if name == "Document_ПоступлениеТоваровУслуг":
        return {"value": [{"Date": "2026-11-02T00:00:00", "Number": "9", "Контрагент_Key": "k1", "СуммаДокумента": 500, "Posted": True, "DeletionMark": True}]}
    return {"value": [{"Date": "2026-11-02T00:00:00", "Number": "1", "СуммаДокумента": 300, "Posted": True, "Комментарий": "выручка"}]}


def connect(biz, system, url):
    with session_scope() as db:
        c = Connection(business_id=biz, system=system, name=f"Тест {system}", base_url=url, login="audit")
        db.add(c)
        db.flush()
        cid, name = c.id, c.secret_name
    vault.put(name, "123")
    return cid


def rows(**kw):
    with session_scope() as db:
        q = select(Record).join(Document, Document.id == Record.document_id).where(Document.status != "rejected")
        return [r for r in db.scalars(q.order_by(Record.id)) if all(getattr(r, k) == v for k, v in kw.items())]


async def test_iiko_load(system, biz):
    s, srv = system(), Server(iiko)
    svc = ConnectorService(s.queue, s.docs, lambda c, pw: Iiko(c.base_url, c.login, pw, c.config or {}, transport=srv))
    cid = connect(biz, "iiko", "https://chain.example:443/resto")
    assert (await svc.test(cid))["text"] == "Подключено. Торговых предприятий: 1: Зал"
    assert srv.seen[-1].url.path == "/resto/api/logout"
    schedule(s.queue, cid, date(2026, 11, 1), date(2026, 11, 30), [])
    await settle(s)
    assert {r.method for r in srv.seen} == {"GET"} and srv.seen[-1].url.path == "/resto/api/logout"
    sale = rows(kind="sale")[0]
    assert (sale.amount, sale.cost, sale.qty, sale.payment, sale.date, sale.source) == (4800, 1500, 2, "cash", date(2026, 11, 5), "iiko")
    assert rows(kind="refund")[0].amount == 2400 and rows(kind="purchase")[0].counterparty == "ТОО Рис" and rows(kind="receipt")[0].qty == 9
    assert rows(kind="writeoff")[0].item == "Рис" and rows(kind="cash_out")[0].amount == 300 and rows(kind="cash_close")[0].amount == 4500
    assert rows(kind="recipe")[0].qty == Decimal("0.12") and rows(kind="shift")[0].qty == Decimal("10.5") and rows(kind="stock_book")[0].qty == Decimal("12.5")
    assert [(r.item, r.qty, r.amount, r.doc_number, r.text) for r in rows(kind="stock_diff")] == [("Мясо", -3, -9000, "41", "склад Кухня"), ("Рис", 2, 1240, "41", "склад Кухня")]
    assert [(r.item, r.employee, r.doc_number, r.amount, r.time) for r in rows(kind="action")] == [("Удаление блюда из заказа", "Повар", "15", 2400, "21:15")]
    assert [(r.qty, r.text) for r in rows(kind="transfer")] == [(2, "Кухня → y")] and rows(kind="stock_book")[0].text == "склад Кухня"
    lack = [d for d in Detectors(load(Scope(biz))).stock() if d.rule == "STK-01"]
    assert [(d.amount, d.category) for d in lack] == [(9000, "confirmed_loss")] and "излишки других позиций на 1 240" in lack[0].alternatives[2].replace("\xa0", " ").replace("\u202f", " ")
    n = len(rows())
    schedule(s.queue, cid, date(2026, 11, 1), date(2026, 11, 30), [])  # nothing has changed: nothing is added
    await settle(s)
    assert len(rows()) == n
    with session_scope() as db:
        c, docs = db.get(Connection, cid), list(db.scalars(select(Document)))
    assert c.status == "ok" and all(d.connection_id == cid and d.status == "done" and d.fmt in ("json", "xml") for d in docs)


async def test_onec_load_and_replacement(system, biz):
    s, srv = system(), Server(onec)
    svc = ConnectorService(s.queue, s.docs, lambda c, pw: OneC(c.base_url, c.login, pw, c.config or {}, transport=srv))
    cid = connect(biz, "1c", "https://1c.example/base")
    assert "Реализация" in (await svc.test(cid))["text"]
    schedule(s.queue, cid, date(2026, 11, 10), date(2026, 11, 20), [])
    await settle(s)
    assert {r.method for r in srv.seen} == {"GET"} and srv.seen[0].headers["authorization"].startswith("Basic ")
    sales = rows(kind="sale")
    assert len(sales) == 700 and sales[0].item == "Рис" and sales[0].counterparty == "ТОО Альфа" and not rows(kind="purchase"), "documents with a deletion mark are skipped"
    assert rows(kind="cash_in")[0].amount == 300

    old = srv.answers

    def changed(path, q):
        a = old(path, q)
        if path.endswith("Ордер"):
            a["value"][0]["СуммаДокумента"] = 350
        return a
    srv.answers = changed
    schedule(s.queue, cid, date(2026, 11, 1), date(2026, 11, 30), ["cash"])
    await settle(s)
    assert [r.amount for r in rows(kind="cash_in")] == [350], "a repeated load replaces the month, both originals stay on disk"


async def test_wrong_password_and_server_error(system, biz, monkeypatch):
    s = system()
    srv = Server(lambda p, q: (401, "no"))
    svc = ConnectorService(s.queue, s.docs, lambda c, pw: OneC(c.base_url, c.login, pw, {}, transport=srv))
    r = await svc.test(connect(biz, "1c", "https://1c.example/base"))
    assert r["status"] == "error" and "логин" in r["text"]


@pytest.mark.parametrize(("status", "body", "text", "again"), [
    (401, "<html><style>x</style><body>Идентификация пользователя не выполнена</body></html>", "Неверный логин или пароль", False),
    (401, '{"odata.error":{"code":"20","message":{"lang":"ru","value":"Доступ запрещен"}}}', "Вход выполнен, но не хватает прав на чтение. Ответ: «Доступ запрещен»", False),
    (403, "License enhancement is required: no connections available for module 2000.", "Нет свободной лицензии", False),
    (500, '{"odata.error":{"code":"-1","message":{"value":"Не обнаружено свободной лицензии!"}}}', "Нет свободной лицензии", True),
    (500, '<m:error xmlns:m="odata"><m:code>-1</m:code><m:message xml:lang="ru">Поле объекта не обнаружено</m:message></m:error>', "Система не смогла выполнить запрос (500). Ответ: «Поле объекта не обнаружено»", False),
    (500, "<html><body>Internal Server Error</body></html>", "Сервер временно недоступен (500)", True),
    (404, "", "Раздел не найден (404): /odata/x", False), (405, "", "запросом GET (405)", False), (429, "", "временно недоступен (429)", True),
])
def test_refusals_say_what_to_do(status, body, text, again):
    why, repeat = transport.refusal(status, body.encode(), "/odata/x?$filter=1")
    assert text in why and repeat is again and "<" not in why


async def test_self_signed_certificate_is_explained(tmp_path):
    import datetime as dt
    import ssl
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, name, now = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")]), dt.datetime.now(dt.timezone.utc)
    crt = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1)).add_extension(
        x509.SubjectAlternativeName([x509.DNSName("localhost")]), False).sign(key, hashes.SHA256())
    pem = tmp_path / "x.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()) + crt.public_bytes(serialization.Encoding.PEM))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(pem)
    srv = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        async with ReadOnlyClient(f"https://localhost:{srv.server_port}", (r"/x",)) as c:
            with pytest.raises(ConnectorError, match="Сертификат сервера"):
                await c.get("/x")
    finally:
        srv.shutdown()
        srv.server_close()


async def test_iiko_signs_in_once(system, biz):
    """Each attempt may take a licence, so a lost answer is not repeated."""
    srv = Server(lambda p, q: (503, "no"))
    with pytest.raises(transport.TemporaryError):
        async with Iiko("https://chain.example", "audit", "123", {}, transport=srv):
            pass
    assert len(srv.seen) == 1


async def test_one_failing_section_does_not_stop_the_others(system, biz, monkeypatch):
    monkeypatch.setattr(ReadOnlyClient, "pause", 0)
    s = system()
    srv = Server(lambda p, q: (500, "Internal Server Error") if p.endswith("incomingInvoice") else {"result": "ERROR", "errors": [{"value": "Нет права"}]} if p.endswith("/writeoff") else iiko(p, q))
    ConnectorService(s.queue, s.docs, lambda c, pw: Iiko(c.base_url, c.login, pw, c.config or {}, transport=srv))
    cid = connect(biz, "iiko", "https://chain.example/resto")
    schedule(s.queue, cid, date(2026, 11, 1), date(2026, 11, 30), ["purchases", "sales", "writeoffs", "cash"])
    await settle(s)
    with session_scope() as db:
        c, p = db.get(Connection, cid), db.get(Plan, cid)
    assert c.status == "ok" and rows(kind="sale") and rows(kind="cash_close")
    assert "Приходные накладные: Сервер временно недоступен (500)" in c.status_text and "iiko отклонил запрос: Нет права" in c.status_text
    assert p.last["ok"] and p.attempts == 1, "an automatic load will come back for the missing part"


def balances(registers, extra=()):
    """1C that publishes registers: {name: rows or function of the day}; the requested moment is checked."""
    names = {"Catalog_Контрагенты": {"k1": "ТОО Альфа", "k2": "ИП Бета"}, "Catalog_Номенклатура": {"n1": "Рис", "n2": "Мясо"}, "Catalog_Склады": {"s1": "Кухня"}, **dict(extra)}

    def answer(path, q):
        name = path.split("/odata/standard.odata/", 1)[1]
        if not name:
            return {"value": [{"name": n} for n in (*registers, *names)]}
        if name in names:
            return {"value": [{"Ref_Key": k, **(v if isinstance(v, dict) else {"Description": v})} for k, v in names[name].items()]}
        reg, moment = re.fullmatch(r"(\w+)/Balance\(Period=datetime'(\S+)T00:00:00'\)", name).groups()
        rows = registers[reg]
        return rows if isinstance(rows, tuple) else {"value": rows(date.fromisoformat(moment) - timedelta(days=1)) if callable(rows) else rows}
    return Server(answer)


def ext(**kw):
    """Analytics of an accounting register: the order differs between accounts."""
    out = {}
    for n, (cat, key) in enumerate(kw.items(), 1):
        out |= {f"ExtDimension{n}": key, f"ExtDimension{n}_Type": f"StandardODATA.Catalog_{cat}"}
    return out


CHART = {"ChartOfAccounts_Хозрасчетный": {"a10": {"Code": "10.01", "Description": "Сырье"}, "a41": {"Code": "41.01", "Description": "Товары"}, "a60": {"Code": "60.01", "Description": "Поставщики"},
                                          "a61": {"Code": "60.02", "Description": "Авансы выданные"}, "a62": {"Code": "62.01", "Description": "Покупатели"}, "a51": {"Code": "51", "Description": "Банк"}}}


async def pull(system, biz, srv, datasets, first=date(2026, 11, 1), last=date(2026, 11, 30), url="https://1c.example/base", cid=None, config=None):
    s = system()
    ConnectorService(s.queue, s.docs, lambda c, pw: OneC(c.base_url, c.login, pw, config or {}, transport=srv))
    cid = cid or connect(biz, "1c", url)
    schedule(s.queue, cid, first, last, datasets)
    await settle(s)
    assert {r.method for r in srv.seen} == {"GET"}
    with session_scope() as db:
        return cid, db.get(Connection, cid)


async def test_onec_accounting_balances(system, biz):
    srv = balances({"AccountingRegister_Хозрасчетный": [
        {"Account_Key": "a41", **ext(Номенклатура="n1", Склады="s1"), "СуммаBalance": 6000, "КоличествоBalance": 10}, {"Account_Key": "a41", **ext(Номенклатура="n1", Склады="s1"), "СуммаBalance": 1500.5, "КоличествоBalance": 2.5},
        {"Account_Key": "a10", **ext(Склады="s1", Номенклатура="n2"), "СуммаBalance": -900, "КоличествоBalance": -3},
        {"Account_Key": "a62", **ext(Контрагенты="k1", ДоговорыКонтрагентов="d1", Документы="x"), "СуммаBalance": 1000}, {"Account_Key": "a62", **ext(Контрагенты="k1", ДоговорыКонтрагентов="d1", Документы="y"), "СуммаBalance": -400},
        {"Account_Key": "a62", **ext(Контрагенты="k1", ДоговорыКонтрагентов="d2"), "СуммаBalance": -50}, {"Account_Key": "a60", **ext(Контрагенты="k2", ДоговорыКонтрагентов="d3"), "СуммаBalance": -7000},
        {"Account_Key": "a61", **ext(Контрагенты="k2", ДоговорыКонтрагентов="d3"), "СуммаBalance": 2000}, {"Account_Key": "a51", "СуммаBalance": 999999}]}, CHART.items())
    _, c = await pull(system, biz, srv, ["stock", "debts"])
    assert c.status == "ok" and "Не загружено" not in c.status_text
    assert [(r.item, r.qty, r.amount, r.text, r.date, r.source) for r in rows(kind="stock_book")] == [
        ("Рис", Decimal("12.5"), Decimal("7500.5"), "склад Кухня, счёт 41.01 Товары", date(2026, 11, 30), "1c"), ("Мясо", -3, -900, "склад Кухня, счёт 10.01 Сырье", date(2026, 11, 30), "1c")]
    assert [(r.counterparty, r.amount, r.text) for r in rows(kind="receivable")] == [("ТОО Альфа", 600, "счёт 62.01 Покупатели"), ("ИП Бета", 2000, "счёт 60.02 Авансы выданные")], "documents of a contract are netted, an advance stays apart"
    assert [(r.counterparty, r.amount) for r in rows(kind="payable")] == [("ТОО Альфа", 50), ("ИП Бета", 7000)]
    led = load(Scope(biz))
    m = led.metrics()
    assert (m["receivable"].value, m["payable"].value, m["stock"].value) == (2600, 7050, Decimal("6600.5"))
    assert led.days == [], "the day of the balance is not a day of work"
    neg = Detectors(led).stock()
    assert [(d.rule, "Мясо (30.11.2026)" in d.problem) for d in neg] == [("STK-05", True)], "negative balances are found without an inventory"


async def test_paid_debt_disappears_and_snapshots_do_not_add_up(system, biz):
    def debts(day):
        both = [{"Контрагент_Key": "k1", "СуммаBalance": 300}, {"Контрагент_Key": "k2", "СуммаBalance": 500}]
        return both if day < date(2026, 11, 1) else both[1:]
    srv = balances({"AccumulationRegister_РасчетыСПокупателями": debts, "AccumulationRegister_РасчетыСПоставщиками": lambda day: [{"Контрагент_Key": "k2", "СуммаBalance": 90}] if day < date(2026, 11, 1) else []})
    cid, _ = await pull(system, biz, srv, ["debts"], date(2026, 10, 1))
    value = lambda **kw: [load(Scope(biz, **kw)).metrics()[k].value for k in ("receivable", "payable")]  # noqa: E731
    assert value() == [500, 0], "who is missing in the last balance has paid"
    assert value(date_to=date(2026, 10, 31)) == [800, 90]
    assert [x.value for k, x in load(Scope(biz, supplier="ТОО Альфа")).metrics().items() if k == "receivable"] == [None], "a filter does not bring a paid debt back"
    with session_scope() as db:
        db.delete(db.get(Connection, cid))
    srv.answers = balances({"AccumulationRegister_РасчетыСПокупателями": [{"Контрагент_Key": "k2", "СуммаBalance": 510}], "AccumulationRegister_РасчетыСПоставщиками": []}).answers
    await pull(system, biz, srv, ["debts"])  # the same base, connected again
    assert value() == [510, 0]


async def test_debts_from_1c_are_not_called_overdue(system, biz):
    srv = balances({"AccumulationRegister_ВзаиморасчетыСКонтрагентами": [{"Контрагент": "k1", "Контрагент_Type": "StandardODATA.Catalog_Контрагенты", "СуммаУпрBalance": 700}, {"Контрагент": "k2", "Контрагент_Type": "StandardODATA.Catalog_Контрагенты", "СуммаУпрBalance": -80}]})
    await pull(system, biz, srv, ["debts"], date(2026, 9, 1), date(2026, 9, 30))
    with session_scope() as db:
        d = Document(business_id=biz, name="Продажи", stored_as="x", sha256="x", size=1, fmt="csv", source="file", doc_type="sales", status="done")
        db.add(d)
        db.flush()
        db.add(Record(business_id=biz, document_id=d.id, row=1, source="file", kind="sale", date=date(2026, 12, 20), amount=10, status="confirmed"))
        db.add(Record(business_id=biz, document_id=d.id, row=2, source="file", kind="receivable", date=date(2026, 10, 1), amount=40, counterparty="Сосед", status="confirmed"))
    det = Detectors(load(Scope(biz)))
    late = [x for x in det._debts() if x.rule == "ACC-04"]
    assert [x.amount for x in late] == [40] and any("не срок долга" in x for x in det.limits)


async def test_first_filled_register_wins_and_goods_are_not_counted_twice(system, biz):
    stock = [{"Номенклатура_Key": "n1", "СтруктурнаяЕдиница_Key": "u1", "ВНаличииBalance": 4, "КОтгрузкеBalance": 1}, {"Номенклатура_Key": "n2", "Склад_Key": "00000000-0000-0000-0000-000000000000", "ВНаличииBalance": 0}]
    srv = balances({"AccumulationRegister_ТоварыНаСкладах": [], "AccumulationRegister_Запасы": stock, "AccountingRegister_Хозрасчетный": [{"Account_Key": "a41", **ext(Номенклатура="n1"), "СуммаBalance": 6000, "КоличествоBalance": 4}]}, {**CHART, "Catalog_СтруктурныеЕдиницы": {"u1": "Цех"}}.items())
    await pull(system, biz, srv, ["stock"])
    assert [(r.item, r.qty, r.amount, r.text) for r in rows(kind="stock_book")] == [("Рис", 4, None, "склад Цех")]
    m = load(Scope(biz)).metrics()["stock"]
    assert m.value is None and "без стоимости" in m.warnings[0], "an unknown value is not zero"


@pytest.mark.parametrize(("registers", "extra", "text"), [
    ({"Document_X": []}, (), "не опубликован ни один"),
    ({"AccumulationRegister_РасчетыСПокупателями": [{"Контрагент_Key": "k1", "СуммаBalance": 5}]}, (), "не хватает объектов: AccumulationRegister_РасчетыСПоставщиками"),
    ({"AccountingRegister_Хозрасчетный": [{"Account_Key": "a62", "СуммаBalance": 5}]}, (), "ChartOfAccounts_Хозрасчетный"),
    ({"AccountingRegister_Хозрасчетный": [{"Account_Key": "a62", "СуммаBalance": 5}]}, {"ChartOfAccounts_Хозрасчетный": {"z": {"Code": "1010"}}}.items(), "нет счетов 60"),
    ({"AccumulationRegister_ВзаиморасчетыСКонтрагентами": [{"Контрагент_Key": "k1", "Долг": 5}]}, (), "нет поля СуммаBalance"),
    ({"AccumulationRegister_ВзаиморасчетыСКонтрагентами": []}, (), "проверьте права"),
])
async def test_missing_balances_are_reported_not_zeroed(system, biz, registers, extra, text):
    _, c = await pull(system, biz, balances(registers, extra), ["debts"])
    assert c.status == "error" and text in c.status_text and not rows()
    assert load(Scope(biz)).metrics()["receivable"].value is None


async def test_own_register_and_empty_first_month(system, biz):
    srv = balances({"AccumulationRegister_МоиОстатки": lambda day: [] if day < date(2026, 11, 1) else [{"ТМЗ_Key": "n1", "ОстатокBalance": 3, "ЦенностьBalance": 90}]})
    own = {"entities": {"stock": [{"entity": "AccumulationRegister_МоиОстатки", "fields": {"item": "ТМЗ", "qty": "Остаток", "sum": "Ценность"}}]}}
    _, c = await pull(system, biz, srv, ["stock"], date(2026, 10, 1), config=own)
    assert c.status_text == "Загружено записей: 1" and [(r.item, r.qty, r.amount) for r in rows()] == [("Рис", 3, 90)]


async def test_return_to_an_earlier_state(system, biz):
    srv, cid = balances({}), None
    for v in (100, 200, 100):
        srv.answers = balances({"AccumulationRegister_ВзаиморасчетыСКонтрагентами": [{"Контрагент_Key": "k1", "СуммаУпрBalance": v}]}).answers
        cid, _ = await pull(system, biz, srv, ["debts"], cid=cid)
        assert [r.amount for r in rows(kind="receivable")] == [v]
        assert load(Scope(biz)).metrics()["receivable"].value == v


def test_periods_and_default_mapping():
    assert months(date(2026, 9, 10), date(2026, 10, 5)) == [(date(2026, 9, 1), date(2026, 9, 30)), (date(2026, 10, 1), date(2026, 10, 31))]
    assert set(DEFAULT) == set(OneC.datasets)


def documents(docs, **catalogs):
    """1C that publishes documents: {name: rows}; what is not posted comes only when it is asked for."""
    def answer(path, q):
        name = path.split("/odata/standard.odata/", 1)[1]
        if not name:
            return {"value": [{"name": n} for n in (*docs, *catalogs)]}
        if name in catalogs:
            return {"value": [{"Ref_Key": k, "Description": v} for k, v in catalogs[name].items()]}
        rows = [{"Date": "2026-11-05T00:00:00", "Number": "1", "Posted": True, "DeletionMark": False, **d} for d in docs[name]]
        return {"value": [r for r in rows if r["Posted"] or "Posted eq true" not in q["$filter"][0]]}
    return Server(answer)


NAMES = {"Catalog_Контрагенты": {"k1": "ТОО Альфа", "k2": "ТОО Дом"}, "Catalog_Номенклатура": {"n1": "Рис", "n2": "Аренда зала"}, "Catalog_Склады": {"s1": "Кухня", "s2": "Бар"}, "Catalog_Сотрудники": {"e1": "Асель"}}


async def test_onec_services_payroll_inventory_and_transfers(system, biz):
    srv = documents({
        "Document_ПоступлениеТоваровУслуг": [
            {"Контрагент_Key": "k1", "СуммаДокумента": 7120, "СуммаВключаетНДС": False, "Товары": [{"Номенклатура_Key": "n1", "Количество": 10, "Цена": 600, "Сумма": 6000, "СуммаНДС": 720}], "Услуги": [{"Содержание": "Доставка", "Сумма": 400}]},
            {"Контрагент_Key": "k2", "СуммаДокумента": 300000, "Товары": [], "Услуги": [{"Номенклатура_Key": "n2", "Содержание": "за ноябрь", "Сумма": 300000}]}],
        "Document_ВозвратТоваровПоставщику": [{"Контрагент_Key": "k1", "Товары": [{"Номенклатура_Key": "n1", "Количество": 1, "Цена": 672, "Сумма": 672}]}],
        "Document_НачислениеЗарплаты": [{"Начисления": [{"Сотрудник_Key": "e1", "Результат": 250000}, {"Сотрудник_Key": "e1", "Результат": -25000}]}],
        "Document_ИнвентаризацияТоваровНаСкладе": [{"Posted": False, "Товары": [{"Номенклатура_Key": "n1", "Количество": 7, "КоличествоУчет": 9, "Цена": 600, "Сумма": 4200, "СуммаУчет": 5400}]}],
        "Document_ПеремещениеТоваров": [{"СкладОтправитель_Key": "s1", "СкладПолучатель_Key": "s2", "Товары": [{"Номенклатура_Key": "n1", "Количество": 2}]}],
        "Document_ЧекККМ": [{"СуммаДокумента": 900, "Товары": [{"Номенклатура_Key": "n1", "Количество": 1, "Сумма": 900}]}], "Document_ОтчетОРозничныхПродажах": [{"Товары": [{"Номенклатура_Key": "n1", "Количество": 1, "Сумма": 900}]}]}, **NAMES)
    _, c = await pull(system, biz, srv, [])
    assert c.status == "ok" and "Возвраты покупателей: в OData нет документов" in c.status_text
    assert [(r.item, r.qty, r.amount) for r in rows(kind="purchase")] == [("Рис", 10, 6720), ("Рис", -1, -672)], "the tax is added when the price is without it, a return is subtracted"
    assert [(r.item, r.amount, r.category, r.counterparty) for r in rows(kind="expense")] == [("Доставка", 400, "transport", "ТОО Альфа"), ("Аренда зала", 300000, "rent", "ТОО Дом")]
    assert [(r.employee, r.amount) for r in rows(kind="payroll")] == [("Асель", 250000)] and [r.text for r in rows(kind="transfer")] == ["Кухня → Бар"]
    assert [r.amount for r in rows(kind="sale")] == [900], "receipts repeat the report of the shop"
    led = load(Scope(biz))
    m = led.metrics()
    assert (m["purchases"].value, m["rent"].value, m["payroll"].value) == (6048, 300000, 250000)
    assert [d.amount for d in Detectors(led).stock() if d.rule == "STK-01"] == [1200]


async def test_onec_turnovers_are_compared_with_the_records(system, biz):
    docs = documents({"Document_РеализацияТоваровУслуг": [{"СуммаДокумента": 5000}]}, **NAMES).answers

    def answer(path, q):
        name = path.split("/odata/standard.odata/", 1)[1]
        if not name:
            return {"value": [*docs(path, q)["value"], {"name": "AccountingRegister_Типовой"}, {"name": "ChartOfAccounts_Типовой"}]}
        if name == "ChartOfAccounts_Типовой":
            return {"value": [{"Ref_Key": "a", "Code": "6010", "Description": "Доход"}, {"Ref_Key": "b", "Code": "1210", "Description": "Покупатели"}]}
        if name.startswith("AccountingRegister"):
            assert name == "AccountingRegister_Типовой/BalanceAndTurnovers(StartPeriod=datetime'2026-11-01T00:00:00',EndPeriod=datetime'2026-11-30T23:59:59')"
            row = lambda a, d, c, e: {"Account_Key": a, "СуммаTurnoverDr": d, "СуммаTurnoverCr": c, "СуммаClosingBalance": e}  # noqa: E731
            return {"value": [row("a", 0, 1500, 0), row("a", 0, 2500, 0), row("a", 4000, 0, 0), row("b", 4000, 3000, 1000)]}
        return docs(path, q)
    _, c = await pull(system, biz, Server(answer), ["sales", "osv"])
    assert "Не загружено" not in c.status_text
    assert sorted((r.doc_number, r.kind, r.amount) for r in rows() if r.kind.startswith("acc")) == [
        ("1210", "acc_credit", 3000), ("1210", "acc_debit", 4000), ("1210", "acc_end", 1000), ("6010", "acc_credit", 4000), ("6010", "acc_debit", 4000)]
    led = load(Scope(biz))
    assert [(d.rule, d.amount) for d in Detectors(led)._accounts()] == [("ACC-08", 1000)]
    assert led.metrics()["receivable"].value == 1000 and "общей суммой" in led.metrics()["receivable"].warnings[0]


async def test_own_document_names_are_suggested(system, biz):
    _, c = await pull(system, biz, documents({"Document_РеализацияМоя": []}), ["sales"])
    assert c.status == "error" and "Похожие опубликованные: Document_РеализацияМоя" in c.status_text


def test_a_server_on_the_same_computer_is_allowed(monkeypatch):
    """localhost is often two addresses, 127.0.0.1 and ::1, and Python calls the second one reserved."""
    import socket

    from audit.connectors.transport import check_address

    def names(*ips):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 80)) for ip in ips])

    for ips in (("127.0.0.1", "::1"), ("::1",), ("::ffff:192.168.0.10",), ("fd00::10",)):
        names(*ips)
        assert check_address("http://localhost/base/") == "http://localhost/base", ips
    for ip in ("169.254.169.254", "::ffff:169.254.169.254", "fe80::1", "0.0.0.0", "::", "240.0.0.1", "224.0.0.1"):
        names("127.0.0.1", ip)
        with pytest.raises(ConnectorError, match="запрещён"):
            check_address("https://localhost/base")
    names("::ffff:8.8.8.8")
    with pytest.raises(ConnectorError, match="https"):
        check_address("http://localhost/base")
