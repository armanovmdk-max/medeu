"""1C:Enterprise through the standard OData interface, read-only.

Names of documents and fields depend on the configuration of the client, so the
mapping is data (`DEFAULT`), and any part can be overridden in the settings of
the connection. Only posted documents without a deletion mark are read.
Tested against a local emulator only.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Any

from audit.connectors.base import Connector, Pull, iso_date, num
from audit.connectors.transport import ConnectorError, ReadOnlyClient
from audit.engine import taxonomy as tx

ROOT = "/odata/standard.odata/"
_NAME = r"[A-Za-zА-Яа-яЁё0-9_]+"
# collections of catalogs and documents, balances of registers; actions such as Post() are not matched
ALLOW = (r"/odata/standard\.odata/?", rf"/odata/standard\.odata/(Catalog|Document|DocumentJournal|InformationRegister|AccumulationRegister|AccountingRegister)_{_NAME}",
         rf"/odata/standard\.odata/(AccumulationRegister|AccountingRegister)_{_NAME}/(Balance|Turnovers|BalanceAndTurnovers)\([^)]*\)")
PAGE = 500
# entity, kind, sum of the header, table part with its columns
DEFAULT: dict[str, list[dict[str, Any]]] = {
    "sales": [{"entity": "Document_РеализацияТоваровУслуг", "kind": "sale", "table": "Товары"}, {"entity": "Document_ОтчетОРозничныхПродажах", "kind": "sale", "table": "Товары"}],
    "refunds": [{"entity": "Document_ВозвратТоваровОтПокупателя", "kind": "refund"}],
    "purchases": [{"entity": "Document_ПоступлениеТоваровУслуг", "kind": "purchase", "table": "Товары"}],
    "writeoffs": [{"entity": "Document_СписаниеТоваров", "kind": "writeoff", "table": "Товары"}],
    "cash": [{"entity": "Document_ПриходныйКассовыйОрдер", "kind": "cash_in"}, {"entity": "Document_РасходныйКассовыйОрдер", "kind": "cash_out"}],
    "bank": [{"entity": "Document_ПоступлениеНаРасчетныйСчет", "kind": "bank_in"}, {"entity": "Document_СписаниеСРасчетногоСчета", "kind": "bank_out"},
             {"entity": "Document_ПлатежноеПоручениеВходящее", "kind": "bank_in"}, {"entity": "Document_ПлатежноеПоручениеИсходящее", "kind": "bank_out"}],
}
FIELDS = {"date": "Date", "number": "Number", "amount": "СуммаДокумента", "party": "Контрагент_Key", "text": "НазначениеПлатежа", "comment": "Комментарий", "item": "Номенклатура_Key", "qty": "Количество", "price": "Цена",
          "sum": "Сумма"}


class OneC(Connector):
    system = "1c"
    datasets = {"sales": "Реализация", "refunds": "Возвраты покупателей", "purchases": "Поступления товаров и услуг", "writeoffs": "Списания товаров", "cash": "Кассовые ордера", "bank": "Банковские документы"}

    def __init__(self, base_url: str, login: str, password: str, config: dict[str, Any], transport: Any = None) -> None:
        self.http = ReadOnlyClient(base_url.rstrip("/").split("/odata/")[0], ALLOW, auth=(login, password), transport=transport)
        self.config = config
        self.fields = {**FIELDS, **(config.get("fields") or {})}
        self.map = {**DEFAULT, **(config.get("entities") or {})}
        self._known: set[str] | None = None
        self._names: dict[str, dict[str, str]] = {}

    async def __aenter__(self) -> OneC:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.http._http.aclose()

    async def known(self) -> set[str]:
        if self._known is None:
            d = _json(await self.http.get(ROOT, {"$format": "json"}))
            self._known = {x.get("name") or x.get("url", "") for x in d.get("value", [])}
        return self._known

    async def test(self) -> str:
        have = await self.known()
        ok = [self.datasets[k] for k, es in self.map.items() if k in self.datasets and any(e["entity"].split("/")[0] in have for e in es)]
        return f"Подключено. Опубликовано объектов: {len(have)}. Можно читать: " + (", ".join(ok) if ok else "ничего из ожидаемого. Опубликуйте документы в OData или задайте свои имена")

    async def pull(self, dataset: str, start: date, end: date) -> AsyncIterator[Pull]:
        have = await self.known()
        for e in self.map[dataset]:
            if e["entity"].split("/")[0] not in have:
                continue
            f = {**self.fields, **e.get("fields", {})}
            rows = await self._all(e["entity"], {
                "$filter": f"{f['date']} ge datetime'{start}T00:00:00' and {f['date']} lt datetime'{end + timedelta(days=1)}T00:00:00' and Posted eq true and DeletionMark eq false", "$orderby": f"{f['date']},Ref_Key"})
            recs = []
            for d in rows:
                if d.get("DeletionMark") or d.get("Posted") is False:
                    continue
                note = " ".join(str(d.get(f[k]) or "") for k in ("text", "comment")).strip()
                base = {"kind": e["kind"], "date": iso_date(d.get(f["date"])), "doc_number": str(d.get(f["number"]) or "").strip() or None,
                        "counterparty": await self._name("Catalog_Контрагенты", d.get(f["party"])), "text": note}
                lines = d.get(e.get("table") or "") or []
                if lines and e["kind"] in ("sale", "purchase", "writeoff"):
                    for i in lines:
                        recs.append({**base, "item": await self._name("Catalog_Номенклатура", i.get(f["item"])), "qty": num(i.get(f["qty"])), "price": num(i.get(f["price"])), "amount": num(i.get(f["sum"]))})
                else:
                    recs.append({**base, "amount": num(d.get(f["amount"])), **({"category": tx.classify_expense(note) or "unclassified_out"} if e["kind"] == "expense" else {})})
            if rows:
                raw = json.dumps({"entity": e["entity"], "from": f"{start}", "to": f"{end}", "value": rows}, ensure_ascii=False).encode()
                yield Pull(f"1С {e['entity'].split('_', 1)[1]} {start:%Y-%m}", dataset, raw, "json", recs)

    async def _all(self, entity: str, params: dict[str, str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            page = _json(await self.http.get(ROOT + entity, {**params, "$format": "json", "$top": str(PAGE), "$skip": str(len(out))})).get("value", [])
            out += page
            if len(page) < PAGE:
                return out

    async def _name(self, catalog: str, key: str | None) -> str | None:
        if not key or re.fullmatch(r"[0-]+", key):
            return None
        if catalog not in self._names:
            rows = await self._all(catalog, {"$select": "Ref_Key,Description", "$orderby": "Ref_Key"}) if catalog in await self.known() else []
            self._names[catalog] = {r["Ref_Key"]: r.get("Description") or r["Ref_Key"] for r in rows}
        return self._names[catalog].get(key, key)


def _json(raw: bytes) -> dict[str, Any]:
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise ConnectorError("1С прислала ответ не в формате JSON. Проверьте публикацию OData") from e
    if not isinstance(d, dict):
        raise ConnectorError("1С прислала неожиданный ответ")
    return d
