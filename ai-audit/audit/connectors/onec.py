"""1C:Enterprise through the standard OData interface, read-only.

Names of documents and fields depend on the configuration of the client, so the
mapping is data (`DEFAULT`), and any part can be overridden in the settings of
the connection. Only posted documents without a deletion mark are read.
Goods in stock and debts are balances of registers at the end of a day.
Tested against a local emulator only.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from audit.connectors.base import Connector, Pull, iso_date, num
from audit.connectors.transport import ConnectorError, NoData, ReadOnlyClient
from audit.engine import taxonomy as tx

ROOT = "/odata/standard.odata/"
_NAME = r"[A-Za-zА-Яа-яЁё0-9_]+"
# collections of catalogs and documents, balances of registers; actions such as Post() are not matched
ALLOW = (r"/odata/standard\.odata/?", rf"/odata/standard\.odata/(Catalog|ChartOfAccounts|Document|DocumentJournal|InformationRegister|AccumulationRegister|AccountingRegister)_{_NAME}",
         rf"/odata/standard\.odata/(AccumulationRegister|AccountingRegister)_{_NAME}/(Balance|Turnovers|BalanceAndTurnovers)\([^)]*\)")
PAGE = 500
_LINES = ["Товары", "ТМЗ", "Запасы"]
_SERVICES = ["Услуги", "Расходы", "Прочее"]
# Documents of the usual configurations of Russia and Kazakhstan: only the published ones are read.
# "table": parts of the document with lines; "only_lines": a document without these lines is not read by its total;
# "unless": the same operations are already read from that document; "returns": what a return operation of this document means;
# "posted": False for documents that are never posted.
DEFAULT: dict[str, list[dict[str, Any]]] = {
    "sales": [*({"entity": f"Document_{n}", "kind": "sale", "table": [*_LINES, "Услуги"]} for n in ("РеализацияТоваровУслуг", "РеализацияТМЗИУслуг", "ОтчетОРозничныхПродажах")),
              {"entity": "Document_ЧекККМ", "kind": "sale", "table": _LINES, "unless": "Document_ОтчетОРозничныхПродажах"},
              {"entity": "Document_РасходнаяНакладная", "kind": "sale", "table": _LINES, "returns": {"kind": "purchase", "sign": -1}}],
    "refunds": [{"entity": f"Document_{n}", "kind": "refund"} for n in ("ВозвратТоваровОтПокупателя", "ВозвратТоваровОтКлиента", "ВозвратТМЗОтПокупателя")],
    "purchases": [*({"entity": f"Document_{n}", "kind": "purchase", "table": _LINES} for n in ("ПоступлениеТоваровУслуг", "ПоступлениеТМЗИУслуг", "ПриобретениеТоваровУслуг", "ПоступлениеТоваров")),
                  {"entity": "Document_ПриходнаяНакладная", "kind": "purchase", "table": _LINES, "returns": {"kind": "refund"}},
                  *({"entity": f"Document_{n}", "kind": "purchase", "table": _LINES, "sign": -1} for n in ("ВозвратТоваровПоставщику", "ВозвратТМЗПоставщику"))],
    "expenses": [*({"entity": f"Document_{n}", "kind": "expense", "table": _SERVICES, "only_lines": True} for n in ("ПоступлениеТоваровУслуг", "ПоступлениеТМЗИУслуг", "ПриобретениеТоваровУслуг", "ПриобретениеУслугПрочихАктивов", "ПриходнаяНакладная", "АвансовыйОтчет"))],
    "payroll": [*({"entity": f"Document_{n}", "kind": "payroll", "table": ["Начисления", "ОсновныеНачисления", "НачисленияУдержания"], "only_lines": True}
                  for n in ("НачислениеЗарплаты", "НачислениеЗарплатыРаботникамОрганизаций", "НачислениеЗарплатыРаботникам"))],
    "writeoffs": [{"entity": f"Document_{n}", "kind": "writeoff", "table": _LINES} for n in ("СписаниеТоваров", "СписаниеТМЗ", "СписаниеЗапасов", "СписаниеНедостачТоваров")],
    "transfers": [{"entity": f"Document_{n}", "kind": "transfer", "table": _LINES, "only_lines": True} for n in ("ПеремещениеТоваров", "ПеремещениеТМЗ", "ПеремещениеЗапасов")],
    "inventory": [{"entity": f"Document_{n}", "kind": "stock_fact", "table": _LINES, "only_lines": True, "posted": False}
                  for n in ("ИнвентаризацияТоваровНаСкладе", "ИнвентаризацияТМЗНаСкладе", "ИнвентаризацияЗапасов")],
    "cash": [*({"entity": f"Document_{n}", "kind": "cash_in"} for n in ("ПриходныйКассовыйОрдер", "ПоступлениеВКассу")), *({"entity": f"Document_{n}", "kind": "cash_out"} for n in ("РасходныйКассовыйОрдер", "РасходИзКассы"))],
    "bank": [*({"entity": f"Document_{n}", "kind": "bank_in"} for n in ("ПоступлениеНаРасчетныйСчет", "ПлатежноеПоручениеВходящее", "ПоступлениеНаСчет", "ПоступлениеБезналичныхДенежныхСредств")),
             *({"entity": f"Document_{n}", "kind": "bank_out"} for n in ("СписаниеСРасчетногоСчета", "ПлатежноеПоручениеИсходящее", "РасходСоСчета", "СписаниеБезналичныхДенежныхСредств"))],
    # turnovers and balances of the accounts for a month: the trial balance of the accountant
    "osv": [{"entity": "AccountingRegister_Хозрасчетный", "chart": "ChartOfAccounts_Хозрасчетный"}, {"entity": "AccountingRegister_Типовой", "chart": "ChartOfAccounts_Типовой"}],
    # Balances: the first source that is published and not empty is used, otherwise the same goods and debts
    # would be counted twice. Registers with one "set" complement each other and are read together.
    # "accounts" are beginnings of account codes, "plus" is the meaning of a positive balance.
    "stock": [{"entity": "AccumulationRegister_ТоварыНаСкладах"}, {"entity": "AccumulationRegister_Запасы"}, {"entity": "AccumulationRegister_ЗапасыНаСкладах"},
              {"entity": "AccountingRegister_Хозрасчетный", "chart": "ChartOfAccounts_Хозрасчетный", "accounts": ["10", "41", "43"]},
              {"entity": "AccountingRegister_Типовой", "chart": "ChartOfAccounts_Типовой", "accounts": ["131", "132", "133", "135"]}],
    "debts": [{"entity": "AccountingRegister_Хозрасчетный", "chart": "ChartOfAccounts_Хозрасчетный", "accounts": ["60", "62", "76.05", "76.06", "76.09"], "plus": "receivable"},
              {"entity": "AccountingRegister_Типовой", "chart": "ChartOfAccounts_Типовой", "accounts": ["1210", "1710", "3310", "3510"], "plus": "receivable"},
              {"entity": "AccumulationRegister_РасчетыСПокупателями", "plus": "receivable", "set": "УНФ"}, {"entity": "AccumulationRegister_РасчетыСПоставщиками", "plus": "payable", "set": "УНФ"},
              {"entity": "AccumulationRegister_ВзаиморасчетыСКонтрагентами", "plus": "receivable"}],
}
FIELDS = {"date": "Date", "number": "Number", "amount": "СуммаДокумента", "party": "Контрагент_Key", "text": "НазначениеПлатежа", "comment": "Комментарий", "item": "Номенклатура_Key", "qty": "Количество", "price": "Цена",
          "sum": "Сумма", "vat": "СуммаНДС", "vat_inside": "СуммаВключаетНДС", "operation": "ВидОперации", "what": "Содержание", "accrued": "Результат", "person": "Сотрудник_Key", "worker": "ФизЛицо_Key",
          "book_qty": "КоличествоУчет", "book_sum": "СуммаУчет", "store_from": "СкладОтправитель_Key", "store_to": "СкладПолучатель_Key"}
BALANCES = {"stock": "остатки", "debts": "задолженность"}
# names in registers, the first that is present is used; own names: "fields" of the source
REGISTER = {"item": ["Номенклатура"], "store": ["Склад", "СтруктурнаяЕдиница"], "party": ["Контрагент"], "contract": ["Договор", "ДоговорКонтрагента"], "type": ["ТипРасчетов"], "org": ["Организация"],
            "qty": ["ВНаличии", "Количество"], "sum": ["Сумма", "СуммаУпр", "Стоимость"]}
CATALOGS = {"item": "Catalog_Номенклатура", "store": "Catalog_Склады", "party": "Catalog_Контрагенты"}
CATALOG_OF = {"СтруктурнаяЕдиница": "Catalog_СтруктурныеЕдиницы"}  # the name of the dimension differs from the catalog


class OneC(Connector):
    system = "1c"
    datasets = {"sales": "Реализация", "refunds": "Возвраты покупателей", "purchases": "Поступления товаров", "expenses": "Услуги и прочие расходы", "payroll": "Начисление зарплаты", "writeoffs": "Списания товаров",
                "transfers": "Перемещения", "inventory": "Инвентаризации", "cash": "Кассовые ордера", "bank": "Банковские документы", "stock": "Остатки товаров", "debts": "Задолженность", "osv": "Обороты по счетам"}

    def __init__(self, base_url: str, login: str, password: str, config: dict[str, Any], transport: Any = None) -> None:
        self.http = ReadOnlyClient(base_url.rstrip("/").split("/odata/")[0], ALLOW, auth=(login, password), transport=transport)
        self.config = config
        self.fields = {**FIELDS, **(config.get("fields") or {})}
        self.map = {**DEFAULT, **(config.get("entities") or {})}
        self._known: set[str] | None = None
        self._names: dict[str, dict[str, str]] = {}
        self._charts: dict[str, dict[str, str]] = {}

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
        ok = [self.datasets[k] for k, es in self.map.items() if k in self.datasets and any(_published(e, have) for e in es)]
        return f"Подключено. Опубликовано объектов: {len(have)}. Можно читать: " + (", ".join(ok) if ok else "ничего из ожидаемого. Опубликуйте документы в OData или задайте свои имена")

    async def alive(self) -> None:
        self._known = None
        await self.known()

    async def pull(self, dataset: str, start: date, end: date) -> AsyncIterator[Pull]:
        if dataset in BALANCES:
            yield await self._balances(dataset, end)
            return
        if dataset == "osv":
            yield await self._turnovers(start, end)
            return
        have, filled = await self.known(), set()
        found = [e for e in self.map[dataset] if _published(e, have)]
        if not found:
            stems = {w.lower()[:6] for e in self.map[dataset] for w in re.findall(r"[А-ЯЁ][а-яё]{4,}", _short(e["entity"]))[:1]}
            like = sorted(n for n in have if n.startswith("Document_") and any(w in n.lower() for w in stems))[:5]
            raise ConnectorError("в OData нет документов: " + ", ".join(_short(e["entity"]) for e in self.map[dataset][:4]) + (f". Похожие опубликованные: {', '.join(like)}. Укажите их в настройках подключения" if like else ". Добавьте нужные в состав публикации"))
        for e in found:
            if e.get("unless") in filled:
                continue
            f = {**self.fields, **e.get("fields", {})}
            rows = await self._all(e["entity"], {
                "$filter": f"{f['date']} ge datetime'{start}T00:00:00' and {f['date']} lt datetime'{end + timedelta(days=1)}T00:00:00'" + (" and Posted eq true" if e.get("posted", True) else "") + " and DeletionMark eq false", "$orderby": f"{f['date']},Ref_Key"})
            recs = [r for d in rows if not d.get("DeletionMark") and (d.get("Posted") is not False or not e.get("posted", True)) for r in await self._document(d, e, f)]
            if rows:
                filled.add(e["entity"])
            if recs:
                # goods and services of one document are two sections: their originals must differ
                raw = json.dumps({"section": dataset, "entity": e["entity"], "from": f"{start}", "to": f"{end}", "value": rows}, ensure_ascii=False).encode()
                yield Pull(f"1С {_short(e['entity'])} {start:%Y-%m}", dataset, raw, "json", recs)

    async def _document(self, d: dict[str, Any], e: dict[str, Any], f: dict[str, str]) -> list[dict[str, Any]]:
        """Records of one document: its lines, or its total when it has no lines."""
        kind, sign = e["kind"], e.get("sign", 1)
        if "returns" in e and "возврат" in str(d.get(f["operation"]) or "").lower():
            kind, sign = e["returns"]["kind"], e["returns"].get("sign", 1)
        note = " ".join(str(d.get(f[k]) or "") for k in ("text", "comment")).strip()
        party = await self._name("Catalog_Контрагенты", d.get(f["party"]))
        base = {"kind": kind, "date": iso_date(d.get(f["date"])), "doc_number": str(d.get(f["number"]) or "").strip() or None, "counterparty": party, "text": note}
        tables = [e["table"]] if isinstance(e.get("table"), str) else e.get("table") or []
        lines = [i for t in tables for i in (d.get(t) or [])]
        if not lines:
            others = any(isinstance(d.get(t), list) and d[t] for t in (*_LINES, *_SERVICES))
            if e.get("only_lines") or others:  # its lines belong to another section
                return []
            return [{**base, "amount": _signed(num(d.get(f["amount"])), sign), **({"category": tx.classify_expense(note, party) or "unclassified_out"} if kind == "expense" else {})}]
        out = []
        for i in lines:
            what = str(i.get(f["what"]) or "").strip()
            amount = num(i.get(f["accrued"] if kind == "payroll" else f["sum"]))
            if amount is not None and d.get(f["vat_inside"]) is False and (vat := num(i.get(f["vat"]))):
                amount += vat  # the price in the document is without the tax
            r = {**base, "item": await self._name("Catalog_Номенклатура", i.get(f["item"])) or what or None, "qty": _signed(num(i.get(f["qty"])), sign), "price": num(i.get(f["price"])), "amount": _signed(amount, sign)}
            if kind == "expense":
                r |= {"category": tx.classify_expense(r["item"], what, note, party) or "unclassified_out", "text": " · ".join(dict.fromkeys(x for x in (what, note) if x))}
            elif kind == "payroll":
                r |= {"category": "salary", "item": None, "qty": None, "price": None, "employee": await self._name("Catalog_Сотрудники", i.get(f["person"])) or await self._name("Catalog_ФизическиеЛица", i.get(f["worker"]))}
                if amount is None or amount <= 0:  # deductions stand in the same table
                    continue
            elif kind == "transfer":
                way = [await self._name("Catalog_Склады", d.get(f[k])) for k in ("store_from", "store_to")]
                r["text"] = " → ".join(x or "?" for x in way) if any(way) else note
            out.append(r)
            if kind == "stock_fact" and (q := num(i.get(f["book_qty"]))) is not None:
                out.append({**r, "kind": "stock_book", "qty": q, "amount": num(i.get(f["book_sum"]))})
        return out

    async def _turnovers(self, start: date, end: date) -> Pull:
        """Turnovers and closing balances of every account for the period."""
        have = await self.known()
        e = next((e for e in self.map["osv"] if _published(e, have)), None)
        if not e:
            raise ConnectorError("в OData не опубликован регистр бухгалтерии с планом счетов: " + ", ".join(_short(e["entity"]) for e in self.map["osv"]))
        d = _json(await self.http.get(f"{ROOT}{e['entity']}/BalanceAndTurnovers(StartPeriod=datetime'{start}T00:00:00',EndPeriod=datetime'{end}T23:59:59')", {"$format": "json"}))
        rows = d.get("value")
        if not isinstance(rows, list):
            raise ConnectorError(f"неожиданный ответ регистра {_short(e['entity'])}")
        if not rows:
            raise NoData(f"за {start:%m.%Y} в регистре {_short(e['entity'])} нет оборотов")
        s = (e.get("fields") or {}).get("sum", "Сумма")
        names = {"acc_debit": [f"{s}TurnoverDr"], "acc_credit": [f"{s}TurnoverCr"], "acc_end": [f"{s}ClosingBalance"]}
        for ns in (["Account_Key"], *names.values()):
            _need(rows, e, ns)
        accounts = await self._accounts(e["chart"], e.get("accounts") or [""])
        sums: dict[tuple[str, str], Decimal] = {}
        for r in rows:
            for kind, ns in names.items():
                if (v := num(_first(r, ns))) and r["Account_Key"] in accounts:
                    k = accounts[r["Account_Key"]], kind
                    sums[k] = sums.get(k, Decimal(0)) + v
        recs = []
        for (account, kind), v in sorted(sums.items()):
            code, _, name = account.partition(" ")
            if v:
                recs.append({"kind": kind, "date": end, "doc_number": code, "item": name or code, "amount": v, "text": f"Период {start:%d.%m.%Y}–{end:%d.%m.%Y}"})
        return Pull(f"1С обороты по счетам {start:%Y-%m}", "osv", json.dumps({"entity": e["entity"], "from": f"{start}", "to": f"{end}", "value": rows}, ensure_ascii=False).encode(), "json", recs)

    # ---------- balances ----------
    async def _balances(self, dataset: str, day: date) -> Pull:
        """Goods in stock or debts at the end of the day."""
        have, sets, partly = await self.known(), {}, []
        for e in self.map[dataset]:
            sets.setdefault(e.get("set") or e["entity"], []).append(e)
        read = []
        for es in sets.values():
            if missing := [n for e in es for n in (e["entity"], e.get("chart")) if n and n not in have]:
                if any(e["entity"] in have for e in es):  # one half would look like the whole
                    partly += missing
                continue
            got = [(e, *await self._balance(dataset, e, day)) for e in es]
            read += [e["entity"] for e in es]
            recs = [r for _, _, rs in got for r in rs]
            if not recs:
                continue
            if dataset == "debts":  # 1C sends no zero balances: a kind without rows means that nobody owes
                recs += [{"kind": k, "date": day, "amount": Decimal(0), "text": "Долгов нет"} for k in ("receivable", "payable") if k not in {r["kind"] for r in recs}]
            raw = json.dumps({"at": f"{day}", "registers": [{"entity": e["entity"], "value": rows} for e, rows, _ in got]}, ensure_ascii=False).encode()
            return Pull(f"1С {BALANCES[dataset]} на {day} ({', '.join(_short(e['entity']) for e in es)})", dataset, raw, "json", recs, day)
        if read:
            raise NoData(f"на {day:%d.%m.%Y} 1С прислала пустой остаток ({', '.join(map(_short, read))}). Если товар или долги были, проверьте права пользователя на чтение регистра")
        if partly:
            raise ConnectorError("в OData не хватает объектов: " + ", ".join(dict.fromkeys(partly)) + ". Добавьте их в состав публикации")
        raise ConnectorError("в OData не опубликован ни один из регистров: " + ", ".join(_short(e["entity"]) for e in self.map[dataset]) + ". Опубликуйте подходящий или задайте свой в настройках подключения")

    async def _balance(self, dataset: str, e: dict[str, Any], day: date) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        # the balance "at" a moment does not include this very moment, so the end of the day is the beginning of the next one
        d = _json(await self.http.get(f"{ROOT}{e['entity']}/Balance(Period=datetime'{day + timedelta(days=1)}T00:00:00')", {"$format": "json"}))
        rows = d.get("value")
        if not isinstance(rows, list):
            raise ConnectorError(f"неожиданный ответ регистра {_short(e['entity'])}")
        names = {k: v if isinstance(v, list) else [v] for k, v in {**REGISTER, **(e.get("fields") or {})}.items()}
        accounts = await self._accounts(e["chart"], e.get("accounts") or []) if e.get("chart") else None
        if accounts is not None:
            _need(rows, e, ["Account_Key"])
            rows = [r for r in rows if r["Account_Key"] in accounts]
        return rows, await (self._stock if dataset == "stock" else self._debts)(rows, e, names, accounts, day)

    async def _stock(self, rows: list[dict[str, Any]], e: dict[str, Any], names: dict[str, list[str]], accounts: dict[str, str] | None, day: date) -> list[dict[str, Any]]:
        _need(rows, e, [f"{n}Balance" for n in names["qty"]])
        if accounts is None:
            _need(rows, e, [x for n in names["item"] for x in (f"{n}_Key", n)])
        acc: dict[tuple, list[Decimal | None]] = {}
        for r in rows:
            ref = _analytics(r) if accounts is not None else {k: _ref(r, names[k], c) for k, c in CATALOGS.items()}
            a = acc.setdefault((ref.get("item"), ref.get("store"), r.get("Account_Key") if accounts is not None else None), [None, None])
            for i, k in enumerate(("qty", "sum")):
                if (v := _balance_of(r, names[k])) is not None:
                    a[i] = (a[i] or Decimal(0)) + v
        out = []
        for (item, store, account), (qty, amount) in acc.items():
            if not qty and not amount:
                continue
            where = [f"склад {await self._name(*store)}" if store else "", f"счёт {accounts[account]}" if accounts is not None else ""]
            out.append({"kind": "stock_book", "date": day, "item": await self._name(*item) if item else None, "qty": qty, "amount": amount, "text": ", ".join(x for x in where if x)})
        return out

    async def _debts(self, rows: list[dict[str, Any]], e: dict[str, Any], names: dict[str, list[str]], accounts: dict[str, str] | None, day: date) -> list[dict[str, Any]]:
        _need(rows, e, [f"{n}Balance" for n in names["sum"]])
        if accounts is None:
            _need(rows, e, [x for n in names["party"] for x in (f"{n}_Key", n)])
        # documents of one contract are netted; contracts, organizations and advances are not
        acc: dict[tuple, Decimal] = {}
        for r in rows:
            if accounts is not None:
                ref = _analytics(r)
                k = (ref.get("party"), ref.get("contract"), r.get("Организация_Key"), r["Account_Key"])
            else:
                k = (_ref(r, names["party"], CATALOGS["party"]), _ref(r, names["contract"], ""), _ref(r, names["org"], ""), str(_first(r, names["type"]) or ""))
            acc[k] = acc.get(k, Decimal(0)) + (_balance_of(r, names["sum"]) or Decimal(0))
        total: dict[tuple, Decimal] = {}
        plus = e.get("plus", "receivable")
        for (party, _, _, what), v in acc.items():
            if v:
                kind = plus if v > 0 else "payable" if plus == "receivable" else "receivable"
                total[(party, what, kind)] = total.get((party, what, kind), Decimal(0)) + abs(v)
        return [{"kind": kind, "date": day, "counterparty": await self._name(*party) if party else None, "amount": v, "text": f"счёт {accounts[what]}" if accounts is not None else what or _short(e["entity"])}
                for (party, what, kind), v in total.items()]

    async def _accounts(self, chart: str, prefixes: list[str]) -> dict[str, str]:
        if chart not in self._charts:
            rows = await self._all(chart, {"$select": "Ref_Key,Code,Description", "$orderby": "Ref_Key"})
            self._charts[chart] = {r["Ref_Key"]: f"{str(r.get('Code') or '').strip()} {r.get('Description') or ''}".strip() for r in rows}
        out = {k: v for k, v in self._charts[chart].items() if v.startswith(tuple(prefixes))}
        if not out:
            raise ConnectorError(f"в плане счетов {_short(chart)} нет счетов {', '.join(prefixes)}. Задайте свои счета в настройках подключения")
        return out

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


def _signed(v: Decimal | None, sign: int) -> Decimal | None:
    return None if v is None else v * sign


def _published(e: dict[str, Any], have: set[str]) -> bool:
    return e["entity"].split("/")[0] in have and (not e.get("chart") or e["chart"] in have)


def _short(entity: str) -> str:
    return entity.split("_", 1)[-1]


def _need(rows: list[dict[str, Any]], e: dict[str, Any], fields: list[str]) -> None:
    """An unknown answer is an error: a missing field must never turn into a zero balance."""
    if rows and not any(f in rows[0] for f in fields):
        raise ConnectorError(f"в ответе регистра {_short(e['entity'])} нет поля {' или '.join(fields)}. Есть: {', '.join(sorted(rows[0]))[:300]}. Задайте свои имена в настройках подключения")


def _first(row: dict[str, Any], names: list[str]) -> Any:
    return next((row[n] for n in names if row.get(n) not in (None, "")), None)


def _balance_of(row: dict[str, Any], names: list[str]) -> Decimal | None:
    """Signed balance: in accounting registers debit is positive and credit is negative."""
    return num(_first(row, [f"{n}Balance" for n in names]))


def _ref(row: dict[str, Any], names: list[str], catalog: str) -> tuple[str, str] | None:
    """Reference of a dimension: `Name_Key`, or `Name` with `Name_Type` when several types are possible."""
    for n in names:
        for f in (f"{n}_Key", n):
            v = row.get(f)
            if v and not re.fullmatch(r"[0-]+", str(v)):
                return str(row.get(f"{n}_Type") or CATALOG_OF.get(n, catalog)).split(".")[-1], str(v)
    return None


def _analytics(row: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Analytics of an account by their types: the order differs between accounts."""
    out: dict[str, tuple[str, str]] = {}
    for n in range(1, 6):
        if r := _ref(row, [f"ExtDimension{n}"], ""):
            for k, c in CATALOGS.items():
                if r[0] == c:
                    out.setdefault(k, r)
            if r[0].startswith("Catalog_Договор"):
                out.setdefault("contract", r)
    return out
