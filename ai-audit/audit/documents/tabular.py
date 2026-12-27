"""Import of tables (Excel, CSV, tables from PDF/DOCX) into records.

The header row and the meaning of columns are detected by explicit synonym
rules. The detected mapping is stored with the document, shown to the user
and can be corrected by hand; the import is then repeated.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from audit.engine import taxonomy as tx
from audit.engine.values import parse_date, parse_number, parse_period_end, parse_time

# (field, regex). Order matters: the first match wins, specific patterns go first.
COLUMN_RULES: list[tuple[str, str]] = [
    ("skip", r"^(№ ?п/?п|п/п|№|n|no|#|код|артикул|штрих.?код|barcode|ндс.*|ставка ндс|в т\.?ч\.? ндс)$"),
    ("open_balance", r"остат\w* на начало|входящ\w* остат|начальн\w* остат|^на начало|остаток утр"),
    ("close_balance", r"остат\w* на конец|исходящ\w* остат|конечн\w* остат|^на конец|остаток веч|остаток в кассе"),
    ("deposit", r"инкасс|сдан\w* в банк"),
    ("due", r"срок (оплат|погаш)|оплатить до|due"),
    ("receivable", r"дебитор|нам должн|долг покуп"),
    ("payable", r"кредиторск|мы должн|долг поставщ"),
    ("book_qty", r"уч[её]тн\w* (кол|остат)|по уч[её]ту|книжн|расч[её]тн\w* (кол|остат)|остаток уч[её]т"),
    ("fact_qty", r"факт"),
    ("hours", r"часы|часов|отработан|hours"),
    ("norm", r"норма|брутто|закладк|расход на порц"),
    ("skip", r"нетто|выход"),
    ("discount", r"скидк|discount"),
    ("refund", r"сумма возврат|^возврат"),
    ("payment", r"(тип|вид|форма|способ) оплат|payment"),
    ("cost", r"себестоим|cost"),
    ("time", r"^время|^time|время (открыт|закрыт|операц)"),
    ("op", r"(тип|вид) (операц|документ|движен)|^операция|^тип$"),
    ("doc_number", r"(№|номер|n)\s*(док|накл|чек|сч[её]т|заказ|плат|техкарт)|^(документ|накладная|чек|заказ|receipt|invoice)$|number"),
    ("date", r"^дата|^date|^день$|уч[её]тный день|^период|^күні"),
    ("dish", r"^блюдо|^изделие|готов\w* (блюд|продук)|техкарта"),
    ("ingredient", r"ингредиент|состав|продукт в составе"),
    ("counterparty", r"поставщик|контрагент|покупател|клиент|плательщик|получатель|корреспонд|бенефициар|supplier|vendor|customer|counterparty|должник"),
    ("employee", r"сотрудник|официант|кассир|работник|^фио|ф\.и\.о|бармен|продавец|повар|менеджер|мастер|employee|cashier|waiter"),
    ("branch", r"подразделен|филиал|торгов\w* (точк|предпр)|ресторан|заведени|магазин|^точка|branch|department|^склад"),
    ("unit", r"ед\.? ?изм|единиц|^ед\.?$|unit"),
    ("category", r"категор|группа|статья|вид расход|category"),
    ("guests", r"гост|посетит|guests|кол\w* чел"),
    ("qty", r"кол-?во|колич|кол\.|qty|quantity"),
    ("price", r"цена|price|тариф"),
    ("income", r"^приход|^доход|поступл|^кредит|зачислен"),
    ("outcome", r"^расход|^дебет|списан|выплат\w* сумм"),
    ("amount", r"сумма|выручка|стоимост|итого|всего|начислен|выплачен|к оплате|к выдаче|оборот|amount|total|sum"),
    ("text", r"коммент|назначен|описан|основан|причин|примечан|содержан|наименование (расход|операц)|за что|comment"),
    ("item", r"номенклатур|товар|наименован|продукт|материал|услуг|позиц|item|product|^name"),
]
_COMPILED = [(f, re.compile(rx)) for f, rx in COLUMN_RULES]
FIELD_LABELS = {
    "skip": "— не использовать —", "date": "Дата", "time": "Время", "doc_number": "Номер документа", "op": "Тип операции",
    "item": "Товар / наименование", "dish": "Блюдо", "ingredient": "Ингредиент", "category": "Категория / статья",
    "counterparty": "Контрагент", "employee": "Сотрудник", "branch": "Подразделение", "qty": "Количество", "unit": "Ед. изм.",
    "price": "Цена", "amount": "Сумма", "cost": "Себестоимость", "discount": "Скидка", "refund": "Возврат",
    "income": "Приход", "outcome": "Расход", "payment": "Способ оплаты", "guests": "Гости", "hours": "Часы",
    "norm": "Норма расхода", "book_qty": "Остаток по учёту", "fact_qty": "Остаток факт", "open_balance": "Остаток на начало",
    "close_balance": "Остаток на конец", "deposit": "Инкассация", "receivable": "Нам должны", "payable": "Мы должны",
    "due": "Срок оплаты", "text": "Комментарий / назначение",
}
TITLE_RULES: list[tuple[str, str]] = [
    ("recipes", r"тех\w*\.? ?карт|рецепт|калькуляц"), ("bank", r"выписк|банк|kaspi|halyk|расч[её]тн\w* сч"),
    ("payroll", r"зарплат|ведомост\w* начисл|payroll|з/п"), ("shifts", r"смен|табель|явк"),
    ("refunds", r"возврат"), ("voids", r"отмен|удален\w* (блюд|позиц)|сторно"), ("discounts", r"скидк"),
    ("writeoffs", r"списани"), ("transfers", r"перемещен"), ("stock", r"инвентар|остатк|складск"),
    ("receipts", r"поступлени|оприход|приемк|приёмк"), ("purchases", r"накладн|закуп|приходн|поставк|purchase"),
    ("debts", r"задолж|долг|дебитор|кредитор"), ("cash", r"кассов|касса|z-отч"),
    ("expenses", r"расход|затрат|expense"), ("sales", r"продаж|выручк|реализац|sales|чеки|меню"),
]
DATASET_KIND = {"sales": "sale", "refunds": "refund", "voids": "void", "discounts": "discount", "purchases": "purchase",
                "receipts": "receipt", "writeoffs": "writeoff", "transfers": "transfer", "expenses": "expense",
                "payroll": "payroll", "shifts": "shift"}
OP_RULES = [("refund", r"возврат"), ("void", r"отмен|сторно|удален"), ("discount", r"скидк"), ("writeoff", r"списан"),
            ("transfer", r"перемещ"), ("cash_deposit", r"инкасс"), ("payroll", r"зарплат|аванс"),
            ("purchase", r"закуп|приходная накл"), ("receipt", r"поступлен"), ("expense", r"расход"),
            ("sale", r"продаж|реализац|выручк")]
_TOTAL = re.compile(r"^\s*(итого|всего|итог|total|жиыны)\b", re.I)
MAX_ROWS = 300_000


@dataclass
class Sheet:
    name: str
    rows: list[list[Any]]
    page: int = 1


@dataclass
class Mapping:
    header_row: int  # 0-based index, -1: not found
    columns: dict[int, str]
    headers: list[str]
    dataset: str
    score: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"header_row": self.header_row, "columns": {str(k): v for k, v in self.columns.items()},
                "headers": self.headers, "dataset": self.dataset, "score": round(self.score, 2)}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Mapping:
        return cls(int(d["header_row"]), {int(k): v for k, v in d["columns"].items()}, list(d.get("headers", [])),
                   d["dataset"], float(d.get("score", 1)))


@dataclass
class Imported:
    records: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    skipped: int = 0


def _s(v: Any) -> str:
    return "" if v is None else re.sub(r"\s+", " ", str(v)).strip()


def match_column(header: str) -> str | None:
    h = _s(header).lower().replace("ё", "е")
    if not h or len(h) > 80:
        return None
    for f, rx in _COMPILED:
        if rx.search(h):
            return f
    return None


def _map_row(row: list[Any]) -> dict[int, str]:
    out: dict[int, str] = {}
    used: set[str] = set()
    for i, c in enumerate(row):
        if c is None or parse_number(c) is not None:
            continue
        f = match_column(_s(c))
        if f == "skip":
            out[i] = "skip"
        elif f and f not in used:
            out[i] = f
            used.add(f)
    return out


def detect(sheet: Sheet, file_name: str = "", doc_type_hint: str | None = None) -> Mapping:
    best: tuple[float, int, dict[int, str]] = (0, -1, {})
    for i, row in enumerate(sheet.rows[:40]):
        m = _map_row(row)
        fields = {f for f in m.values() if f != "skip"}
        filled = sum(1 for c in row if _s(c))
        score = len(fields) + (1 if fields & {"date", "amount", "qty"} else 0) + (0.5 * len(fields) / max(filled, 1))
        if len(fields) >= 2 and score > best[0] + 0.25:
            best = (score, i, m)
    score, hrow, columns = best
    headers = [_s(c) for c in sheet.rows[hrow]] if hrow >= 0 else []
    above = " ".join(_s(c) for r in sheet.rows[: max(hrow, 0)] for c in r)
    dataset = doc_type_hint if doc_type_hint in tx.DOC_TYPES and doc_type_hint not in ("unknown", "mixed", "journal") \
        else detect_dataset(set(columns.values()), [sheet.name, above, file_name],
                            [headers[i] for f in ("amount", "outcome") for i, c in columns.items() if c == f])
    return Mapping(hrow, columns, headers, dataset, score)


def detect_dataset(f: set[str], titles: Iterable[str], sums: Iterable[str] = ()) -> str:
    # columns that exist in one kind of document only
    if {"open_balance", "close_balance"} <= f or ("deposit" in f and "close_balance" in f):
        return "cash"
    if "ingredient" in f and ("dish" in f or "norm" in f):
        return "recipes"
    if "fact_qty" in f or "book_qty" in f:
        return "stock"
    if f & {"receivable", "payable"}:
        return "debts"
    for t in titles:
        low = _s(t).lower().replace("_", " ")
        for ds, rx in TITLE_RULES:
            if re.search(rx, low):
                return ds
    if {"income", "outcome"} <= f:
        return "bank" if "counterparty" in f else "journal"
    if "hours" in f and "employee" in f:
        return "shifts"
    if "counterparty" in f and f & {"item", "qty"} and "amount" in f:
        return "purchases"
    if f & {"item", "dish"} and "amount" in f:
        return "sales"
    if "category" in f and "amount" in f:
        return "expenses"
    for t in sums:  # "Дата; Выручка": the name of the money column says what the table is
        for ds, rx in TITLE_RULES:
            if ds in ("sales", "expenses", "purchases", "payroll", "refunds", "discounts", "writeoffs") and re.search(rx, t.lower()):
                return ds
    return "unknown"


def _payment(v: Any) -> str | None:
    s = _s(v).lower()
    if not s:
        return None
    if re.search(r"нал(?!ог)|cash", s) and "безнал" not in s:
        return "cash"
    if re.search(r"карт|visa|master|card|эквайр|безнал|pos", s):
        return "card"
    if re.search(r"перевод|kaspi|каспи|qr|transfer", s):
        return "transfer"
    return None


def import_sheet(sheet: Sheet, m: Mapping, *, year_hint: int | None = None, default_branch: str | None = None,
                 exact: bool = True) -> Imported:
    """exact=True for files where digits are digits; PDF tables come with exact=False
    and stay unconfirmed until a person looks at them."""
    out = Imported()
    if m.header_row < 0 or m.dataset == "unknown":
        out.problems.append(f"Лист «{sheet.name}»: не удалось определить столбцы или тип данных. Укажите их вручную.")
        return out
    col = {f: i for i, f in m.columns.items() if f != "skip"}
    last_date: date | None = None
    if m.dataset in ("stock", "debts", "payroll", "writeoffs") and "date" not in col:
        # "Инвентаризация на 31.01.2025": the date is written once above the table
        above = " ".join(_s(c) for r in sheet.rows[: m.header_row] for c in r)
        last_date = parse_period_end(above) or parse_period_end(sheet.name)
    last_dish: str | None = None
    today = date.today() + timedelta(days=1)
    bad_dates = 0
    for n, row in enumerate(sheet.rows[m.header_row + 1:], start=m.header_row + 2):
        if len(out.records) >= MAX_ROWS:
            out.problems.append(f"Лист «{sheet.name}»: загружены первые {MAX_ROWS} строк.")
            break
        if not any(_s(c) for c in row):
            continue

        def cell(f: str) -> Any:
            i = col.get(f)
            return row[i] if i is not None and i < len(row) else None

        def num(f: str) -> Decimal | None:
            return parse_number(cell(f))

        first = next((_s(c) for c in row if _s(c)), "")
        is_total = bool(_TOTAL.match(first))
        raw_date = cell("date")
        d = parse_date(raw_date, year_hint)
        flags: list[str] = []
        if d is None and _s(raw_date) and not is_total:
            flags.append("bad_date")
            bad_dates += 1
        elif d is None and last_date and not is_total:
            d = last_date  # exports print the date once per group of rows
            flags.append("date_inferred")
        elif d:
            last_date = d
        if d and d > today:
            flags.append("future_date")

        text = " · ".join(t for t in (_s(cell("text")), "") if t)
        base = {
            "row": n, "date": d, "date_raw": _s(raw_date)[:80], "time": parse_time(cell("time")) or parse_time(raw_date),
            "doc_number": _s(cell("doc_number"))[:80] or None, "item": _s(cell("item"))[:300] or None,
            "category": _s(cell("category"))[:60] or None, "counterparty": _s(cell("counterparty"))[:300] or None,
            "employee": _s(cell("employee"))[:200] or None, "branch": _s(cell("branch"))[:120] or default_branch,
            "qty": num("qty"), "unit": _s(cell("unit"))[:20] or None, "price": num("price"), "cost": num("cost"),
            "payment": _payment(cell("payment")), "due_date": parse_date(cell("due"), year_hint),
            "text": text or " | ".join(_s(c) for c in row if _s(c))[:500], "flags": flags,
        }
        g = num("guests")
        base["guests"] = int(g) if g is not None else None

        def add(kind: str, amount: Decimal | None = None, raw: Any = None, **over: Any) -> None:
            r = {**base, "kind": kind, "amount": amount, "amount_raw": _s(raw)[:80], **over}
            fl = list(r["flags"])
            if kind in tx.MONEY_KINDS and amount is None:
                fl.append("bad_number" if _s(raw) else "no_amount")
            if r["date"] is None and kind not in tx.UNDATED_KINDS and "bad_date" not in fl:
                fl.append("no_date")
            hard = set(fl) - {"date_inferred", "no_category"}
            r["flags"] = fl
            r["confidence"] = 1.0 if exact and not hard else (0.9 if not hard else 0.5)
            r["status"] = "review" if hard else ("confirmed" if exact else "recognized")
            out.records.append(r)

        amt, raw_amt = num("amount"), cell("amount")
        if is_total:
            t_amt = amt
            if t_amt is not None:
                scope = {"purchases": "purchase", "sales": "sale", "expenses": "expense", "payroll": "payroll",
                         "writeoffs": "writeoff"}.get(m.dataset, m.dataset)
                add("total", t_amt, raw_amt, total_scope=scope, date=None, flags=[], text=first)
                out.records[-1].update(status="confirmed" if exact else "recognized", flags=[], confidence=1.0)
            else:
                out.skipped += 1
            continue
        if amt is None and base["qty"] is not None and base["price"] is not None and "amount" not in col:
            amt = (base["qty"] * base["price"]).quantize(Decimal("0.01"))

        ds = m.dataset
        if ds in ("cash", "journal", "bank"):
            before = len(out.records)
            if ds == "bank":
                pairs = [("income", "bank_in"), ("outcome", "bank_out")]
            elif ds == "journal":
                pairs = [("income", "sale"), ("outcome", "expense")]
            else:
                pairs = [("open_balance", "cash_open"), ("income", "cash_in"), ("outcome", "cash_out"),
                         ("deposit", "cash_deposit"), ("close_balance", "cash_close")]
            for f, kind in pairs:
                v = num(f)
                if v is None:
                    if _s(cell(f)) and kind != "cash_open":
                        add(kind, None, cell(f))
                    continue
                if v == 0 and kind not in ("cash_open", "cash_close"):
                    continue
                over: dict[str, Any] = {"category": base["category"]}
                if kind == "expense":
                    cat = tx.classify_expense(base["category"], text, base["item"])
                    over = {"category": cat or "unclassified_out"}
                if kind.startswith("cash"):
                    over["payment"] = "cash"
                add(kind, abs(v) if ds == "bank" else v, cell(f), **over)
            if ds == "bank" and len(out.records) == before and amt is not None:
                add("bank_in" if amt >= 0 else "bank_out", abs(amt), raw_amt)
            if len(out.records) == before:
                out.skipped += 1
        elif ds == "stock":
            fact, book, price = num("fact_qty"), num("book_qty"), base["price"]
            if fact is None and book is None and base["qty"] is not None:
                fact = base["qty"]
            if not base["item"] or (fact is None and book is None):
                out.skipped += 1
                continue
            for kind, q in (("stock_book", book), ("stock_fact", fact)):
                if q is not None:
                    value = (q * price).quantize(Decimal("0.01")) if price is not None else \
                        (amt if (fact is None or book is None) else None)
                    add(kind, value, raw_amt if price is None else None, qty=q)
        elif ds == "debts":
            before = len(out.records)
            for f in ("receivable", "payable"):
                if num(f):
                    add(f, num(f), cell(f))
            if len(out.records) == before:
                if amt:
                    add("payable" if amt < 0 else "receivable", abs(amt), raw_amt)
                else:
                    out.skipped += 1
        elif ds == "recipes":
            dish = _s(cell("dish")) or (last_dish or "")
            ing = _s(cell("ingredient")) or (base["item"] or "")
            last_dish = dish or last_dish
            q = num("norm") if "norm" in col else base["qty"]
            if not dish or not ing:
                out.skipped += 1
                continue
            add("recipe", amt, raw_amt, parent_item=dish[:300], item=ing[:300], qty=q,
                flags=[] if q is not None else ["bad_number"], date=None)
        else:
            kind = DATASET_KIND[ds]
            op = _s(cell("op")).lower()
            for k, rx in OP_RULES:
                if op and re.search(rx, op):
                    kind = k
                    break
            item = base["item"] or (_s(cell("dish"))[:300] or None)
            over = {"item": item}
            if amt is None and not _s(raw_amt) and base["qty"] is None and num("hours") is None and num("income") is None \
                    and num("outcome") is None:
                out.skipped += 1  # group captions such as a category name
                continue
            if amt is None and num("income") is not None:
                amt = num("income")
            if amt is None and num("outcome") is not None:
                amt = num("outcome")
            if kind == "sale" and amt is not None and amt < 0:
                kind, amt = "refund", -amt
            if kind in ("refund", "void", "writeoff", "discount", "expense", "payroll") and amt is not None:
                amt = abs(amt)
            if kind == "expense":
                cat = tx.classify_expense(base["category"], text, item)
                over["category"] = cat or "unclassified_out"
                if not cat:
                    over["flags"] = flags + ["no_category"]
            if kind == "payroll":
                over["category"] = "salary"
            if kind == "shift":
                over["qty"], over["unit"] = num("hours") if "hours" in col else base["qty"], "ч"
            if kind in ("receipt", "transfer", "shift") and amt is None:
                add(kind, None, None, **over)
                continue
            add(kind, amt, raw_amt, **over)
            if kind == "sale":
                if num("discount"):
                    add("discount", abs(num("discount")), cell("discount"), item=item, qty=None, cost=None)
                if num("refund"):
                    add("refund", abs(num("refund")), cell("refund"), item=item, qty=None, cost=None)
            if "amount" in col and kind == "sale" and num("outcome"):  # "Дата; Выручка; Расход" in one table
                cat = tx.classify_expense(base["category"], text, None)
                add("expense", abs(num("outcome")), cell("outcome"), category=cat or "unclassified_out", item=None, qty=None, cost=None,
                    flags=flags if cat else [*flags, "no_category"])
            if "amount" in col and kind == "expense" and num("income"):
                add("sale", num("income"), cell("income"), category=None, item=None, qty=None, cost=None)
    if bad_dates:
        out.problems.append(f"Лист «{sheet.name}»: дата не распознана в {bad_dates} строках, они отправлены на проверку.")
    if not out.records:
        out.problems.append(f"Лист «{sheet.name}»: подходящих строк не найдено.")
    return out
