"""iiko and 1C as real servers on this computer: the program talks to them over the network, as it would to a client.

`python -m tests.fake_systems` starts both and prints their addresses. Everything that is not GET is counted in `writes`.
"""

from __future__ import annotations

import base64
import json
import threading
from contextlib import contextmanager
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

LOGIN, PASSWORD = "audit", "123"


def _span(q: dict[str, list[str]], a: str, b: str, open_end: int = 0) -> list[date]:
    """The days of the request, up to today. The end of an OLAP period is not included."""
    def day(s: str) -> date:
        s = s[:10]
        return date.fromisoformat(s) if s[4] == "-" else date(int(s[6:10]), int(s[3:5]), int(s[:2]))
    d, last, out = day(q[a][0]), day(q[b][0]) - timedelta(days=open_end), []
    while d <= min(last, date.today()):
        out.append(d)
        d += timedelta(days=1)
    return out


def iiko(path: str, q: dict[str, list[str]], state: SimpleNamespace) -> tuple[int, str]:
    end = path.removeprefix("/resto/api")
    if end == "/auth":
        if q["pass"] != ["40bd001563085fc35165329ea1ff5c5ecbdbbeef"] or q["login"] != [LOGIN]:  # sha1("123")
            return 401, "Неверный пароль для пользователя"
        if state.sessions >= state.licences:
            return 403, "License enhancement is required: no connections available for module 2000."
        state.sessions += 1
        return 200, "token-1"
    if end == "/logout":
        state.sessions -= 1
        return 200, "ok"
    if end == "/corporation/departments/":
        return 200, "<corporateItemDtoes><corporateItemDto><id>d</id><name>Зал</name><type>DEPARTMENT</type></corporateItemDto></corporateItemDtoes>"
    if end == "/reports/olap":
        days = _span(q, "from", "to", 1)
        if "DishDiscountSumInt" in q["agr"]:
            return 200, "<report>" + "".join(f"<r><OpenDate>{d:%d.%m.%Y}</OpenDate><DishName>Плов</DishName><WaiterName>А</WaiterName><PayTypes>Наличные</PayTypes><DishAmountInt>10</DishAmountInt><DishDiscountSumInt>{state.price * 10}</DishDiscountSumInt>"
                                             "<ProductCostBase.ProductCost>7000</ProductCostBase.ProductCost></r>" for d in days) + "</report>"
        return 200, "<report/>"
    if end == "/documents/export/incomingInvoice":
        return 200, "<incomingInvoiceDtoes>" + "".join(f"<document><incomingDocumentNumber>{d:%m%d}</incomingDocumentNumber><dateIncoming>{d}T10:00:00</dateIncoming><supplier>s1</supplier><status>PROCESSED</status><items><item><product>p1</product><amount>10</amount>"
                                                       "<actualAmount>10</actualAmount><price>620</price><sum>6200</sum></item></items></document>" for d in _span(q, "from", "to") if d.day % 7 == 1) + "</incomingInvoiceDtoes>"
    if end == "/suppliers":
        return 200, "<employees><employee><id>s1</id><name>ТОО Рис</name></employee></employees>"
    if end == "/employees":
        return 200, "<employees/>"
    if end == "/corporation/stores":
        return 200, "<corporateItemDtoes><corporateItemDto><id>x</id><name>Кухня</name><type>STORE</type></corporateItemDto></corporateItemDtoes>"
    if end == "/v2/entities/products/list":
        return 200, json.dumps([{"id": "p1", "name": "Рис"}, {"id": "p2", "name": "Плов"}])
    if end == "/v2/documents/writeoff":
        if state.refuse_writeoffs:
            return 200, json.dumps({"result": "ERROR", "errors": [{"code": "NOT_ENOUGH_RIGHTS", "value": "Недостаточно прав: просмотр актов списания"}]}, ensure_ascii=False)
        return 200, json.dumps({"result": "SUCCESS", "response": [{"dateIncoming": f"{d}T12:00", "documentNumber": f"{d:%d}", "comment": "порча", "items": [{"productId": "p1", "amount": 1, "cost": 620}]} for d in _span(q, "dateFrom", "dateTo") if d.day % 10 == 1]}, ensure_ascii=False)
    if end == "/v2/cashshifts/list":
        return 200, json.dumps([{"openDate": f"{d}T09:00:00", "sessionNumber": d.toordinal() % 1000, "salesCash": state.price * 10, "payIn": 0, "payOut": 0, "cashRemain": 0} for d in _span(q, "openDateFrom", "openDateTo")])
    if end == "/v2/reports/balance/stores":
        return 200, json.dumps([{"store": "x", "product": "p1", "amount": 12.5, "sum": 7750}])
    if end == "/v2/documents/internalTransfer":
        return 200, json.dumps({"result": "SUCCESS", "response": []})
    if end == "/v2/assemblyCharts/getAll":
        return 200, json.dumps({"assemblyCharts": [{"assembledProductId": "p2", "assembledAmount": 10, "items": [{"productId": "p1", "amountIn": 1.2}]}]})
    return 404, "нет такого адреса"


def onec(path: str, q: dict[str, list[str]], state: SimpleNamespace) -> tuple[int, str]:
    name = path.split("/odata/standard.odata/", 1)[-1]
    docs = {"Document_РеализацияТоваровУслуг": ("", 50000), "Document_ПоступлениеТоваровУслуг": ("Товары", 20000), "Document_ПриходныйКассовыйОрдер": ("", 50000)}
    if not name:
        return 200, json.dumps({"value": [{"name": n} for n in (*docs, "Document_СписаниеТоваров", "Catalog_Контрагенты", "Catalog_Номенклатура", "Catalog_Склады")]}, ensure_ascii=False)
    if name.startswith("Catalog_"):
        return 200, json.dumps({"value": [{"Ref_Key": "k1", "Description": {"Catalog_Контрагенты": "ТОО Альфа", "Catalog_Номенклатура": "Рис"}.get(name, "Склад")}]}, ensure_ascii=False)
    if name not in docs:
        return 401, json.dumps({"odata.error": {"code": "20", "message": {"lang": "ru", "value": "Доступ запрещен"}}}, ensure_ascii=False)
    if int(q.get("$skip", ["0"])[0]):
        return 200, json.dumps({"value": []})
    a, b = (date.fromisoformat(x[:10]) for x in q["$filter"][0].split("datetime'")[1:3])
    days = [a + timedelta(days=i) for i in range((min(b, date.today() + timedelta(days=1)) - a).days)]
    table, amount = docs[name]
    return 200, json.dumps({"value": [{"Date": f"{d}T12:00:00", "Number": f"{d:%m%d}", "Контрагент_Key": "k1", "СуммаДокумента": amount, "Posted": True, "DeletionMark": False,
                                       **({table: [{"Номенклатура_Key": "k1", "Количество": 10, "Цена": amount / 10, "Сумма": amount}]} if table else {})} for d in days if d.day % 5 == 1]}, ensure_ascii=False)


@contextmanager
def serve():
    """Both systems on one port: http://127.0.0.1:port for iiko, http://127.0.0.1:port/base for 1C."""
    state = SimpleNamespace(writes=[], reads=0, sessions=0, licences=1, price=1800, refuse_writeoffs=False, down=False)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            pass

        def _write(self) -> None:
            state.writes.append((self.command, self.path))
            self.send_error(405)

        do_POST = do_PUT = do_PATCH = do_DELETE = _write

        def do_GET(self) -> None:
            state.reads += 1
            u = urlsplit(self.path)
            path, q = unquote(u.path), parse_qs(u.query)
            if state.down:
                code, text = 503, "<html><body>Service Unavailable</body></html>"
            elif path.startswith("/base/"):
                ok = self.headers.get("Authorization") == "Basic " + base64.b64encode(f"{LOGIN}:{PASSWORD}".encode()).decode()
                code, text = onec(path, q, state) if ok else (401, "<html><body>Идентификация пользователя не выполнена</body></html>")
            else:
                code, text = iiko(path, q, state)
            raw = text.encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{srv.server_port}"
    try:
        yield state
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    with serve() as s:
        print(f"iiko: {s.url}\n1C: {s.url}/base\nЛогин {LOGIN}, пароль {PASSWORD}", flush=True)
        threading.Event().wait()
