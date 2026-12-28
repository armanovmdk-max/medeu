"""iikoChain / iikoRMS server API, read-only (GET requests of the RESTO API).

Written from the public documentation and tested against a local emulator only:
field names of OLAP reports can differ between versions and may be overridden
in the settings of the connection (`config.olap`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from defusedxml import ElementTree

from audit.connectors.base import Connector, Pull, iso_date, num
from audit.connectors.transport import ConnectorError, ReadOnlyClient

ALLOW = (
    r"/resto/api/auth", r"/resto/api/logout", r"/resto/api/reports/olap", r"/resto/api/suppliers", r"/resto/api/employees", r"/resto/api/corporation/departments/?",
    r"/resto/api/documents/export/incomingInvoice", r"/resto/api/v2/entities/products/list", r"/resto/api/v2/documents/writeoff", r"/resto/api/v2/documents/internalTransfer",
    r"/resto/api/v2/cashshifts/list", r"/resto/api/v2/reports/balance/stores", r"/resto/api/v2/assemblyCharts/getAll", r"/resto/api/employees/attendance",
)
OLAP = {
    "sales": {"rows": {"OpenDate": "date", "DishName": "item", "WaiterName": "employee", "PayTypes": "payment", "Department": "branch", "DishCategory": "category"},
              "values": {"DishAmountInt": "qty", "DishDiscountSumInt": "amount", "ProductCostBase.ProductCost": "cost"}},
    "refunds": {"rows": {"OpenDate": "date", "OrderNum": "doc_number", "WaiterName": "employee", "Department": "branch"}, "values": {"DishReturnSum": "amount"}},
    "voids": {"rows": {"OpenDate": "date", "OrderNum": "doc_number", "DishName": "item", "WaiterName": "employee", "Department": "branch", "DeletedWithWriteoff": "flag"},
              "values": {"DishAmountInt": "qty", "DishSumInt": "amount"}},
    "discounts": {"rows": {"OpenDate": "date", "OrderNum": "doc_number", "WaiterName": "employee", "Department": "branch"}, "values": {"DiscountSum": "amount"}},
}
KIND = {"sales": "sale", "refunds": "refund", "voids": "void", "discounts": "discount"}


def payment(text: str | None) -> str | None:
    t = (text or "").lower()
    if not t:
        return None
    if "налич" in t and "," not in t:
        return "cash"
    if any(w in t for w in ("карт", "visa", "master", "банк")):
        return "card"
    if any(w in t for w in ("kaspi", "qr", "перевод", "сбп", "halyk")):
        return "transfer"
    return None


class Iiko(Connector):
    system = "iiko"
    datasets = {"sales": "Продажи", "refunds": "Возвраты", "voids": "Отмены", "discounts": "Скидки", "purchases": "Приходные накладные", "writeoffs": "Акты списания", "cash": "Кассовые смены",
                "stock": "Остатки на складах", "recipes": "Техкарты", "shifts": "Явки сотрудников"}

    def __init__(self, base_url: str, login: str, password: str, config: dict[str, Any], transport: Any = None) -> None:
        base = base_url.rstrip("/").removesuffix("/api").removesuffix("/resto")
        self.http = ReadOnlyClient(base, ALLOW, transport=transport)
        self.login, self.password, self.config = login, password, config
        self.token = ""
        self._names: dict[str, dict[str, str]] = {}

    # the server counts open sessions against the licence: the session is always closed
    async def __aenter__(self) -> Iiko:
        pw = hashlib.sha1(self.password.encode(), usedforsecurity=False).hexdigest()  # the format required by iiko
        self.token = (await self.http.get("/resto/api/auth", {"login": self.login, "pass": pw})).decode().strip().strip('"')
        if not self.token or len(self.token) > 200 or "<" in self.token:
            raise ConnectorError("iiko не выдал ключ сессии. Проверьте логин, пароль и адрес сервера")
        return self

    async def __aexit__(self, *_: Any) -> None:
        try:
            if self.token:
                await self._get("/resto/api/logout")
        except Exception:  # noqa: BLE001 - the session expires by itself
            pass
        await self.http._http.aclose()

    async def _get(self, path: str, params: Any = None) -> bytes:
        return await self.http.get(path, params, cookies={"key": self.token})

    async def test(self) -> str:
        dep = _xml(await self._get("/resto/api/corporation/departments/"))
        names = [t for e in dep if (t := _t(e, "name")) and _t(e, "type") == "DEPARTMENT"]
        return f"Подключено. Торговых предприятий: {len(names)}" + (": " + ", ".join(names[:5]) if names else "")

    async def pull(self, dataset: str, start: date, end: date) -> AsyncIterator[Pull]:
        name = f"iiko {self.datasets[dataset].lower()} {start:%Y-%m}"
        if dataset in OLAP:
            raw, recs = await self._olap(dataset, start, end)
            yield Pull(name, dataset, raw, "xml", recs)
        elif dataset == "purchases":
            raw = await self._get("/resto/api/documents/export/incomingInvoice", {"from": f"{start}", "to": f"{end}"})
            yield Pull(name, dataset, raw, "xml", await self._invoices(raw))
        elif dataset == "writeoffs":
            raw = await self._get("/resto/api/v2/documents/writeoff", {"dateFrom": f"{start}", "dateTo": f"{end}", "status": "PROCESSED"})
            goods, recs = await self._products(), []
            for d in (_json(raw) or {}).get("response") or []:
                for i in d.get("items") or []:
                    recs.append({"kind": "writeoff", "date": iso_date(d.get("dateIncoming")), "doc_number": d.get("documentNumber"), "item": goods.get(i.get("productId"), i.get("productId")), "qty": num(i.get("amount")),
                                 "amount": num(i.get("cost")), "text": d.get("comment") or ""})
            yield Pull(name, dataset, raw, "json", recs)
        elif dataset == "cash":
            raw = await self._get("/resto/api/v2/cashshifts/list", {"openDateFrom": f"{start}", "openDateTo": f"{end}", "status": "ANY"})
            recs = []
            for s in _json(raw) or []:
                base = {"date": iso_date(s.get("openDate")), "doc_number": str(s.get("sessionNumber") or ""), "text": "Кассовая смена iiko"}
                cash = [num(s.get("salesCash")), num(s.get("payIn"))]
                for kind, v in (("cash_in", sum((x for x in cash if x is not None), Decimal(0)) if any(x is not None for x in cash) else None), ("cash_out", num(s.get("payOut"))),
                                ("cash_deposit", num(s.get("payIncome"))), ("cash_close", num(s.get("cashRemain")))):
                    if v is not None:
                        recs.append({**base, "kind": kind, "amount": abs(v)})
            yield Pull(name, dataset, raw, "json", recs)
        elif dataset == "stock":
            at = min(end, date.today())
            raw = await self._get("/resto/api/v2/reports/balance/stores", {"timestamp": f"{at}T23:59:59"})
            goods = await self._products()
            yield Pull(f"iiko остатки на {at}", dataset, raw, "json", [
                {"kind": "stock_book", "date": at, "item": goods.get(b.get("product"), b.get("product")), "qty": num(b.get("amount")), "amount": num(b.get("sum")), "text": f"склад {b.get('store') or ''}".strip()}
                for b in _json(raw) or []], at)
        elif dataset == "recipes":
            raw = await self._get("/resto/api/v2/assemblyCharts/getAll", {"dateFrom": f"{start}", "dateTo": f"{end}", "includeDeletedProducts": "false", "includePreparedCharts": "false"})
            goods, units = await self._products(), self._names.get("units", {})
            recs = []
            for c in (_json(raw) or {}).get("assemblyCharts") or []:
                portions = num(c.get("assembledAmount")) or Decimal(1)
                for i in c.get("items") or []:
                    q = num(i.get("amountIn"))
                    recs.append({"kind": "recipe", "date": None, "parent_item": goods.get(c.get("assembledProductId"), c.get("assembledProductId")), "item": goods.get(i.get("productId"), i.get("productId")),
                                 "qty": q / portions if q is not None and portions else None, "unit": units.get(i.get("productId"))})
            yield Pull(name, dataset, raw, "json", recs)
        elif dataset == "shifts":
            raw = await self._get("/resto/api/employees/attendance", {"from": f"{start}", "to": f"{end}", "withPaymentDetails": "false"})
            people = await self._people()
            recs = []
            for a in _xml(raw):
                t1, t2 = _dt(_t(a, "dateFrom")), _dt(_t(a, "dateTo"))
                if t1:
                    recs.append({"kind": "shift", "date": t1.date(), "employee": people.get(_t(a, "employeeId") or "", _t(a, "employeeId")), "qty": Decimal(str(round((t2 - t1).total_seconds() / 3600, 2))) if t2 else None,
                                 "time": f"{t1:%H:%M}", "text": "" if t2 else "смена не закрыта"})
            yield Pull(name, dataset, raw, "xml", recs)

    async def _olap(self, dataset: str, start: date, end: date) -> tuple[bytes, list[dict[str, Any]]]:
        m = {**OLAP[dataset], **(self.config.get("olap") or {}).get(dataset, {})}
        params = [("report", "SALES"), ("from", f"{start:%d.%m.%Y}"), ("to", f"{end + timedelta(days=1):%d.%m.%Y}")]
        params += [("groupRow", r) for r in m["rows"]] + [("agr", v) for v in m["values"]]
        raw = await self._get("/resto/api/reports/olap", params)
        recs = []
        for r in _xml(raw):
            rec: dict[str, Any] = {"kind": KIND[dataset], "date": None, "text": ""}
            for src, f in {**m["rows"], **m["values"]}.items():
                v = _t(r, src)
                rec[f] = iso_date(v) if f == "date" else payment(v) if f == "payment" else num(v) if src in m["values"] else (v or None)
            if dataset == "voids" and rec.pop("flag", None) in (None, "", "NOT_DELETED"):
                continue
            if rec.get("amount") in (None, 0) and dataset != "sales":
                continue
            if rec["date"] and not start <= rec["date"] <= end:
                continue
            if dataset in ("refunds", "discounts", "voids") and rec.get("amount") is not None:
                rec["amount"] = abs(rec["amount"])
            if dataset == "sales":
                rec["category"] = "kitchen" if rec.get("category") else "unclassified_in"
            recs.append(rec)
        return raw, recs

    async def _invoices(self, raw: bytes) -> list[dict[str, Any]]:
        goods = await self._products()
        sup = self._names.get("suppliers")
        if sup is None:
            sup = self._names["suppliers"] = {i: _t(e, "name") or i for e in _xml(await self._get("/resto/api/suppliers")) if (i := _t(e, "id"))}
        recs = []
        for d in _xml(raw):
            if (_t(d, "status") or "PROCESSED") != "PROCESSED":
                continue
            base = {"date": iso_date(_t(d, "dateIncoming") or _t(d, "incomingDate")), "doc_number": _t(d, "incomingDocumentNumber") or _t(d, "documentNumber"), "counterparty": sup.get(_t(d, "supplier") or "", _t(d, "supplier"))}
            for i in d.iterfind(".//item"):
                q, name = num(_t(i, "amount")), goods.get(_t(i, "product") or "", _t(i, "product"))
                recs.append({**base, "kind": "purchase", "item": name, "qty": q, "price": num(_t(i, "price")), "amount": num(_t(i, "sum")), "text": ""})
                got = num(_t(i, "actualAmount"))
                if got is not None:
                    recs.append({**base, "kind": "receipt", "item": name, "qty": got, "text": "Фактическое количество по накладной"})
        return recs

    async def _products(self) -> dict[str, str]:
        if "goods" not in self._names:
            items = _json(await self._get("/resto/api/v2/entities/products/list", {"includeDeleted": "true"})) or []
            self._names["goods"] = {p["id"]: p.get("name") or p["id"] for p in items if p.get("id")}
            self._names["units"] = {p["id"]: p["mainUnitName"] for p in items if p.get("id") and p.get("mainUnitName")}
        return self._names["goods"]

    async def _people(self) -> dict[str, str]:
        if "people" not in self._names:
            self._names["people"] = {i: _t(e, "name") or i for e in _xml(await self._get("/resto/api/employees")) if (i := _t(e, "id"))}
        return self._names["people"]


def _xml(raw: bytes) -> list[Any]:
    try:
        return list(ElementTree.fromstring(raw))
    except ElementTree.ParseError as e:
        raise ConnectorError("iiko прислал ответ в неизвестном формате") from e


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError as e:
        raise ConnectorError("iiko прислал ответ в неизвестном формате") from e


def _t(e: Any, tag: str) -> str | None:
    x = e.find(tag)
    return x.text.strip() if x is not None and x.text else None


def _dt(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s).replace(tzinfo=None) if s else None
    except ValueError:
        return None
