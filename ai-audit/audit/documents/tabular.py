"""Import of tables (Excel, CSV, tables from PDF/DOCX) into records.

The header row and the meaning of columns are detected by explicit synonym
rules. The detected mapping is stored with the document, shown to the user
and can be corrected by hand; the import is then repeated.

Real exports are not flat tables. The reader understands headers in two rows,
groups printed once with subtotals ("Супы всего"), outline levels of 1C, months
or days across the columns, details written above the table (number, date and
supplier of an invoice, period of a report) and trial balances.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from audit.engine import taxonomy as tx
from audit.engine.values import (
    is_blank,
    month_end,
    parse_date,
    parse_month,
    parse_number,
    parse_period,
    parse_time,
    three_digits,
)

# (field, regex). Order matters: the first match wins, specific patterns go first.
COLUMN_RULES: list[tuple[str, str]] = [
    ("open_debit", r"(начал|нач\.|входящ).*(дебет|дт)"), ("open_credit", r"(начал|нач\.|входящ).*(кредит|кт)"),
    ("turn_debit", r"оборот.*(дебет|дт)"), ("turn_credit", r"оборот.*(кредит|кт)"),
    ("close_debit", r"(конец|кон\.|конечн|исходящ).*(дебет|дт)"), ("close_credit", r"(конец|кон\.|конечн|исходящ).*(кредит|кт)"),
    ("skip", r"^(№ ?п/?п|п/п|№|n|no|#|код|артикул|штрих.?код|barcode|ставка ндс)$|%|процент|^доля|наценк|марж|рентаб|прибыл|средн\w* чек|^должност|^организац|^юр"
             r"|\b(бин|иин|инн|кпп|иик|бик|кнп|кбе|снилс)\b|^(сумма |в том числе |в т\.? ?ч\.? )?ндс\b|номенклатурный номер"),
    ("indicator", r"^показа-? ?тели$"),
    ("open_balance", r"^утро$|(долг\w*|задолж\w*|остат\w*) на нач|входящ\w* остат|нач\w*\.? остат|^на начало|остаток утр|сальдо (на )?нач"),
    ("close_balance", r"^вечер$|(долг\w*|задолж\w*|остат\w*) на кон|исходящ\w* остат|кон\w*\.? остат|^на конец|остаток веч|остаток в кассе|сальдо (на )?кон"),
    ("deposit", r"инкасс|сдан\w* в банк"),
    ("due", r"срок (оплат|погаш)|оплатить до|due"),
    ("receivable", r"дебитор|нам должн|долг покуп"),
    ("payable", r"кредиторск|мы должн|долг поставщ"),
    ("book_qty", r"учетн\w* (кол|остат)|по учету|книжн|расчетн\w* (кол|остат)|остаток учет"),
    ("fact_qty", r"факт"),
    ("balance_qty", r"^(остаток|остатки|остаток товара|остаток на складе|в наличии|свободный остаток|кол\w*[ -]?(во)? ?остат\w*)$"),
    ("hours", r"часы|часов|отработан|hours"),
    ("norm", r"норма|брутто|закладк|расход на порц"),
    ("skip", r"нетто|выход"),
    ("amount", r"(сумм|выручк|стоимост|итог|продаж).*(со скидк|с учетом скид|за вычетом скид|после скид)"),
    ("gross", r"(без (учета )?скид|до скид)"),
    ("discount", r"скидк|discount"),
    ("refund", r"сумма возврат|^возврат"),
    ("payment", r"(тип|вид|форма|способ) оплат|payment"),
    ("unit_cost", r"себестоим\w*.*(\bед\b|единиц|порц|за 1|шт)|закупочн\w* цен|цена (закуп|себест)|учетн\w* цен"),
    ("cost", r"себестоим|cost"),
    ("time", r"^время|^time|время (открыт|закрыт|операц)"),
    ("event", r"^(событи|действи)|(тип|вид|название|наименование) (событ|действ)|^event|^action"),
    ("op", r"(тип|вид) (операц|документ|движен)|^операция|^тип$|^статус|^отмен[её]н|^удал[её]н"),
    ("doc_number", r"(№|номер|\bn)\s*(док|накл|чек|счет|заказ|плат|техкарт)|^(документ|накладная|чек|заказ|receipt|invoice|номер)$|number"),
    ("date", r"^дата|^date|^день( |$)|учетный день|^период|^күні|^месяц$|^число$"),
    ("dish", r"^блюдо|^изделие|готов\w* (блюд|продук)|техкарта"),
    ("ingredient", r"ингредиент|состав|продукт в составе"),
    ("counterparty", r"поставщик|контрагент|кому (мы )?должн|кто (нам )?должен|^должник|^кредитор$|^дебитор$|покупател|клиент|плательщик|получател|отправител|корреспонд|бенефициар|жеткізуші|supplier|vendor|customer|counterparty|должник"),
    ("employee", r"сотрудник|официант|кассир|работник|^фио|ф\.и\.о|бармен|продавец|повар|менеджер|мастер|employee|cashier|waiter"),
    ("branch", r"подразделен|филиал|торгов\w* (точк|предпр)|ресторан|заведени|магазин|^точка|branch|department|^склад"),
    ("unit", r"ед\.? ?изм|единиц|^ед\.?$|unit"),
    ("category", r"категор|группа|статья|вид расход|category"),
    ("guests", r"гост|посетит|guests|кол\w* чел"),
    ("qty", r"кол-?во|колич|кол\.|саны|qty|quantity"),
    ("price", r"цена|бағасы|price|тариф"),
    ("pay_cash", r"^(сумма |оплата |оплачено |выручка |в т\.? ?ч\.? )*(нал\.?|наличн\w*|наличка|cash)( деньг\w*| расчет)?$"),
    ("pay_card", r"^(сумма |оплата |оплачено |выручка |в т\.? ?ч\.? |по )*(безнал\w*|(банк\w* )?карт\w*|(pos-?)?терминал\w*|эквайринг|visa.*|card)( расчет)?$"),
    ("pay_transfer", r"^(сумма |оплата |оплачено |выручка |в т\.? ?ч\.? )*(kaspi.*|каспи.*|halyk.*|qr.*|перевод\w*|онлайн)$"),
    ("income", r"^приход|^доход|поступл|^кредит|зачислен|кіріс"),
    ("outcome", r"^расход|^дебет|списан|выплат\w* сумм|шығыс"),
    ("amount", r"сумма|сомасы|выручка|стоимост|итого|всего|начислен|выплачен|к оплате|к выдаче|оборот|^сколько$|^(наш |их |остаток )?(долг|задолж)|amount|total|\bsum\b"),
    ("text", r"^(на что|куда|кому и за что)$|коммент|назначен|описан|основан|причин|примечан|содержан|детали|наименование (расход|операц)|за что|comment"),
    ("item", r"номенклатур|товар|наименован|атауы|продукт|материал|услуг|позиц|item|product|^name"),
]
_COMPILED = [(f, re.compile(rx)) for f, rx in COLUMN_RULES]
# several columns fit one field: which of them is meant
_BETTER = {"amount": r"с ндс|со скидк|с учетом скид", "qty": r"отпущ|принят|фактич|продан", "counterparty": r"поставщик|получател.*отправ|контрагент"}
_WORSE = {"op": r"^статус", "amount": r"без ндс|без скид|^долг|задолж", "cost": r"без ндс", "date": r"оплат|создан|изменен", "price": r"без ндс"}
FIELD_LABELS = {
    "skip": "— не использовать —", "date": "Дата", "time": "Время", "doc_number": "Номер документа", "op": "Тип операции", "event": "Событие / действие",
    "item": "Товар / наименование", "dish": "Блюдо", "ingredient": "Ингредиент", "category": "Категория / статья",
    "counterparty": "Контрагент", "employee": "Сотрудник", "branch": "Подразделение", "qty": "Количество", "unit": "Ед. изм.",
    "price": "Цена", "amount": "Сумма", "gross": "Сумма до скидки", "cost": "Себестоимость", "unit_cost": "Себестоимость единицы", "discount": "Скидка",
    "refund": "Возврат", "income": "Приход", "outcome": "Расход", "payment": "Способ оплаты", "pay_cash": "Оплачено наличными",
    "pay_card": "Оплачено картой", "pay_transfer": "Оплачено переводом (Kaspi, QR)", "guests": "Гости", "hours": "Часы",
    "norm": "Норма расхода", "book_qty": "Остаток по учёту", "fact_qty": "Остаток факт", "balance_qty": "Остаток", "open_balance": "Остаток на начало",
    "close_balance": "Остаток на конец", "deposit": "Инкассация", "receivable": "Нам должны", "payable": "Мы должны",
    "due": "Срок оплаты", "text": "Комментарий / назначение", "period_sum": "Месяц или день (сумма в столбце)", "label_sum": "Статья (название столбца)", "account": "Счёт учёта", "indicator": "Показатель (БУ, Кол.)",
    "open_debit": "Сальдо на начало: дебет", "open_credit": "Сальдо на начало: кредит", "turn_debit": "Оборот: дебет", "turn_credit": "Оборот: кредит",
    "close_debit": "Сальдо на конец: дебет", "close_credit": "Сальдо на конец: кредит",
}
TITLE_RULES: list[tuple[str, str]] = [
    ("osv", r"оборотно.сальдов|\bосв\b"), ("actions", r"(журнал|лог|история) (действ|событ|операц)|событи"), ("recipes", r"тех\w*\.? ?карт|рецепт|калькуляц"), ("bank", r"выписк|банковск|расчетн\w* сч"),
    ("journal", r"прибыл\w* и убыт|\bопиу\b|\bp ?& ?l\b|финансов\w* (отчет|результат)|доход\w* и расход"),
    ("payroll", r"зарплат|ведомост\w* начисл|payroll|з/п"), ("shifts", r"смен|табель|явк"),
    ("refunds", r"возврат"), ("voids", r"отмен|удален\w* (блюд|позиц)|сторно"), ("discounts", r"скидк"),
    ("writeoffs", r"списани"), ("transfers", r"перемещен"), ("stock", r"инвентар|остатк|складск|товар\w* на склад"),
    ("receipts", r"поступлени|оприход|приемк"), ("purchases", r"накладн|закуп|приходн|поставк|purchase"),
    ("debts", r"задолж|долг|должны|должен|должник|взаиморасч|дебитор|кредитор"), ("cash", r"кассов|касса|z-отч"),
    ("expenses", r"расход|затрат|expense"), ("sales", r"продаж|выручк|реализац|sales|чеки|меню"), ("bank", r"банк|kaspi|halyk"),
]
_CASH = {"open_balance", "close_balance", "income", "outcome", "deposit", "pay_cash"}
_SUM = {"amount", "gross", "pay_cash", "pay_card", "pay_transfer", "period_sum"}
_BALANCES = {"open_debit", "open_credit", "turn_debit", "turn_credit", "close_debit", "close_credit"}
# a title is believed only when the columns allow this kind of table
_NEEDS: dict[str, tuple[set[str], ...]] = {
    "osv": ({"close_debit", "turn_debit"}, ), "actions": ({"event", "op"}, {"employee"}), "recipes": ({"ingredient", "item", "dish"}, {"norm", "qty"}), "bank": ({"income", "outcome", "amount"},), "cash": (_CASH | {"amount"},),
    "stock": ({"item", "dish"}, {"fact_qty", "book_qty", "balance_qty", "qty", "close_balance"}), "shifts": ({"employee"},), "payroll": ({"amount", "income", "outcome", "period_sum"},),
    "debts": ({"amount", "receivable", "payable", "balance_qty", "close_balance", "income", "outcome"},), "receipts": ({"qty", "amount"},), "transfers": ({"qty", "amount"},),
    "writeoffs": ({"qty", "amount", "outcome", "cost"},), "sales": (_SUM | {"income", "qty"},), "expenses": (_SUM | {"outcome"},), "purchases": (_SUM | {"outcome", "qty", "price"},),
    "journal": (_SUM | {"income", "outcome"},), "refunds": (_SUM | {"refund", "outcome"},), "voids": (_SUM | {"qty"},), "discounts": (_SUM | {"discount"},),
}
DATASET_KIND = {"sales": "sale", "refunds": "refund", "voids": "void", "discounts": "discount", "purchases": "purchase",
                "receipts": "receipt", "writeoffs": "writeoff", "transfers": "transfer", "expenses": "expense",
                "payroll": "payroll", "shifts": "shift"}
OP_RULES = [("refund", r"возврат"), ("void", r"отмен|сторно|удален"), ("discount", r"скидк"), ("writeoff", r"списан"),
            ("transfer", r"перемещ"), ("cash_deposit", r"инкасс"), ("payroll", r"зарплат|аванс"),
            ("purchase", r"закуп|приходная накл"), ("receipt", r"поступлен"), ("expense", r"расход"),
            ("sale", r"продаж|реализац|выручк")]
# rows of a profit and loss sheet: the caption of the row says what the sum is
LABEL_RULES = [("skip", r"прибыл|рентаб|марж|ebitda|остаток|сальдо|^итог|^всего|итого$|всего$|накоплен|в том числе"), ("refund", r"^возврат"),
               ("sale", r"^(общ\w* |чист\w* )?(выручк|доход|продаж|поступлен|оборот)"), ("payroll", r"зарплат|з/п|фот|оплата труда"),
               ("purchase", r"себестоим|закуп|фудкост|food ?cost")]
_TOTAL = re.compile(r"^\s*(итого|всего|итог|total|жиыны|барлығы)\b", re.I)
_SUBTOTAL = re.compile(r"(\S\s+(итого|всего|total)\s*:?$)|(^\s*(итого|всего)\s+(по|за|на)\b)", re.I)
_ACCOUNT = re.compile(r"^(\d{2,4}(?:\.[\dА-Яа-яA-Za-z]{1,4})*)(?:[,\s]+(.*))?$")
MAX_ROWS = 300_000


@dataclass
class Sheet:
    name: str
    rows: list[list[Any]]
    page: int = 1
    levels: list[int] | None = None  # outline levels of Excel: reports of 1C keep their groups there


@dataclass
class Mapping:
    header_row: int  # 0-based index of the last header row, -1: not found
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


@dataclass
class Caption:
    """What is written above the table and applies to every row of it."""
    text: str = ""
    period: tuple[date, date] | None = None
    doc_number: str | None = None
    doc_date: date | None = None
    counterparty: str | None = None
    account: str | None = None
    year: int | None = None

    @property
    def one_month(self) -> tuple[int, int] | None:
        p = self.period
        return (p[0].year, p[0].month) if p and (p[0].year, p[0].month) == (p[1].year, p[1].month) else None


def _s(v: Any) -> str:
    if isinstance(v, datetime) and not (v.hour or v.minute):
        return f"{v:%d.%m.%Y}"
    return "" if v is None else re.sub(r"\s+", " ", str(v)).strip()


def match_column(header: str) -> str | None:
    h = _s(header).lower().replace("ё", "е")
    if not h or len(h) > 120:
        return None
    for f, rx in _COMPILED:
        if rx.search(h):
            return f
    return None


# ---------------------------------------------------------------- headers
def _headers(rows: list[list[Any]], i: int, depth: int) -> list[str] | None:
    """Captions of the columns when the header takes `depth` rows, starting from row i."""
    top = [_s(c) for c in rows[i]]
    if depth == 1:
        return top
    if i + 1 >= len(rows):
        return None
    sub = [_s(c) for c in rows[i + 1]]
    if sum(1 for c in sub if c) < 2 or any(parse_number(c) is not None or parse_date(c) for c in rows[i + 1] if _s(c)):
        return None
    n = max(len(top), len(sub))
    top, sub = top + [""] * (n - len(top)), sub + [""] * (n - len(sub))
    out, group, children = [], "", 0
    for t, s in zip(top, sub, strict=True):
        group = t or (group if s else "")
        children += bool(s and not t and group)
        out.append(f"{group} {s}".strip() if s else t)
    return out if children else None


def _periods(cells: list[Any], cap: Caption) -> dict[int, date]:
    """Columns that are months, dates or days of the month: {index: day}."""
    out = {i: month_end(*ym) if (ym := parse_month(c, cap.year)) else d for i, c in enumerate(cells)
           if (d := parse_date(c) if isinstance(c, (datetime, date)) or len(_s(c)) >= 8 else None) or parse_month(c, cap.year)}
    if len(out) >= 2:
        return out
    days = [(i, int(n)) for i, c in enumerate(cells) if (n := parse_number(c)) is not None and n == int(n) and 1 <= n <= 31]
    if len(days) >= 5 and all(b[1] == a[1] + 1 and b[0] == a[0] + 1 for a, b in zip(days, days[1:], strict=False)) and cap.one_month:
        y, m = cap.one_month
        return {i: d for i, n in days if (d := parse_date(f"{y}-{m}-{n}"))}
    return {}


def _map_row(heads: list[str], cells: list[Any], cap: Caption) -> dict[int, str]:
    out: dict[int, str] = {}
    found: dict[str, list[int]] = {}
    periods = _periods(cells, cap)
    for i, h in enumerate(heads):
        if not h or i in periods or parse_number(h) is not None:
            continue
        f = match_column(h)
        if f == "skip":
            out[i] = "skip"
        elif f:
            found.setdefault(f, []).append(i)
    for f, idx in found.items():
        def rank(i: int, f: str = f) -> int:
            h = heads[i].lower().replace("ё", "е")
            return bool(f in _BETTER and re.search(_BETTER[f], h)) - 2 * bool(f in _WORSE and re.search(_WORSE[f], h))
        out[max(idx, key=lambda i: (rank(i), -i))] = f
    if periods and (lead := [i for i in range(min(periods)) if out.get(i) != "skip"]):
        if not set(out.values()) & {"category", "item", "dish", "employee", "counterparty", "branch"}:
            out[lead[0]] = "category"
        out |= dict.fromkeys(periods, "period_sum")
        for i, f in list(out.items()):
            if f in ("amount", "hours") and i > min(periods):
                out[i] = "skip"  # the total of the row repeats the columns
    return out if periods else _label_columns(heads, out)


def _label_columns(heads: list[str], out: dict[int, str]) -> dict[int, str]:
    """"Месяц | Выручка | Аренда | Свет | Зарплата": the name of the column is the item of income or expense."""
    fields = set(out.values())
    if "date" not in fields or fields & {"item", "dish", "ingredient", "employee", "counterparty", "doc_number", "event", "category", "qty", "income", "outcome", "discount", "refund", "cost"}:
        return out
    items = [i for i, h in enumerate(heads) if h and i not in out and (tx.classify_expense(h) or _by_label(h) in ("sale", "payroll", "purchase", "refund"))]
    total = next((i for i, f in out.items() if f == "amount"), None)
    what = _by_label(heads[total]) if total is not None else ""
    if len(items) + (what == "sale") < 2 or (total is not None and what not in ("sale", "skip")):
        return out
    if total is not None and not fields & {"pay_cash", "pay_card", "pay_transfer"}:
        out[total] = "label_sum" if what == "sale" else "skip"  # "Итого" repeats the columns
    return out | dict.fromkeys(items, "label_sum")


def caption(sheet: Sheet, header_row: int, file_name: str = "", year_hint: int | None = None) -> Caption:
    lines = [" ".join(c for c in map(_s, r) if c) for r in sheet.rows[: max(header_row, 0)]]
    text = " ".join(lines)
    c = Caption(text)
    years = re.findall(r"(?<!\d)(20\d{2})(?!\d)", f"{text} {sheet.name} {file_name}")
    c.year = int(years[0]) if years else year_hint
    c.period = parse_period(text, c.year) or parse_period(sheet.name, c.year) or parse_period(file_name.replace("_", " "), c.year)
    for ln in lines:
        if not c.doc_number and (m := re.search(r"(?:накладн|счет|счёт|акт|документ|чек|поступлен|реализац|приход|расходн|ведомост)[^№]{0,90}№\s*([\w\-/]+)(?:\s*от\s*(.{6,24}))?", ln, re.I)):
            c.doc_number, c.doc_date = m[1][:80], parse_date(m[2], c.year)
        if not c.counterparty and (m := re.search(r"(?:поставщик|продавец|(?:грузо)?отправитель)\s*[:\-–]?\s*(.{2,120})", ln, re.I)):
            c.counterparty = re.split(r",|\b(?:БИН|ИИН|ИНН|адрес|тел)\b", m[1], flags=re.I)[0].strip(" :;-–") or None
        if not c.account and (m := re.search(r"по сч[её]ту\s*:?\s*(\d{2,4}(?:\.\w+)*)", ln, re.I)):
            c.account = m[1]
        if not c.doc_date and (m := re.match(r"\s*(?:дата(?: документа)?|от)\s*:?\s*(.{8,24})", ln, re.I)):
            c.doc_date = parse_date(m[1], c.year)
    return c


def detect(sheet: Sheet, file_name: str = "", doc_type_hint: str | None = None, year_hint: int | None = None) -> Mapping:
    best: tuple[float, int, dict[int, str], list[str]] = (0, -1, {}, [])
    for i, row in enumerate(sheet.rows[:40]):
        if sum(1 for c in row if _s(c)) < 2:
            continue
        for depth in (1, 2):
            heads = _headers(sheet.rows, i, depth)
            if heads is None:
                continue
            m = _map_row(heads, row, caption(sheet, i, file_name, year_hint))
            fields = {f for f in m.values() if f != "skip"}
            filled = sum(1 for h in heads if h)
            many = 1 if fields & {"period_sum", "label_sum"} else 0
            score = len(fields) + (1 if fields & {"date", "amount", "qty", "period_sum"} else 0) + (0.5 * len(fields) / max(filled, 1)) + many
            finer = depth == 2 and best[1] == i and fields >= {f for f in best[2].values() if f != "skip"}  # "Количество: подлежит отпуску | отпущено"
            if len(fields) >= 2 and (score > best[0] + 0.25 or finer):
                best = (score, i + depth - 1, m, heads)
    score, hrow, columns, headers = best
    top = hrow - (1 if hrow > 0 and hrow < len(sheet.rows) and headers != [_s(c) for c in sheet.rows[hrow]] else 0)
    above = " ".join(_s(c) for r in sheet.rows[: max(top, 0)] for c in r)
    dataset = doc_type_hint if doc_type_hint in tx.DOC_TYPES and doc_type_hint not in ("unknown", "mixed", "journal") \
        else detect_dataset(set(columns.values()), [sheet.name, above, file_name],
                            [headers[i] for f in ("amount", "outcome", "counterparty") for i, c in columns.items() if c == f])
    return Mapping(hrow, columns, headers, dataset, score)


def detect_dataset(f: set[str], titles: Iterable[str], sums: Iterable[str] = ()) -> str:
    f = f - {"skip"}
    if "label_sum" in f:
        return "sales" if f & {"pay_cash", "pay_card", "pay_transfer"} else "journal"
    if len(f & _BALANCES) >= 2:
        return "osv"
    # columns that exist in one kind of document only
    if {"event", "employee"} <= f:
        return "actions"
    if f & {"item", "dish"} and f & {"open_balance", "close_balance"}:
        return "stock"
    titles = [_s(t).lower().replace("_", " ").replace("ё", "е") for t in titles]
    if "counterparty" in f and "date" not in f and f & {"open_balance", "close_balance"} and not any(re.search(r"касс|банк", t) for t in titles):
        return "debts"  # settlements with partners for a period, not a cash book
    if {"open_balance", "close_balance"} <= f or ("deposit" in f and "close_balance" in f):
        return "cash"
    if "ingredient" in f and ("dish" in f or "norm" in f):
        return "recipes"
    if "fact_qty" in f or "book_qty" in f:
        return "stock"
    if f & {"receivable", "payable"}:
        return "debts"
    for low in titles:
        for ds, rx in TITLE_RULES:
            if re.search(rx, low) and all(need & f for need in _NEEDS.get(ds, ())):
                return ds
    if {"income", "outcome"} <= f:
        return "bank" if "counterparty" in f else "journal"
    if "balance_qty" in f and f & {"item", "dish"}:
        return "stock"
    if "employee" in f and ("hours" in f or "period_sum" in f):
        return "shifts"
    if f & {"pay_cash", "pay_card", "pay_transfer"}:
        return "sales"
    if "counterparty" in f and f & {"item", "qty"} and "amount" in f:
        return "purchases"
    if f & {"item", "dish"} and f & {"amount", "gross"}:
        return "sales"
    if "category" in f and f & {"amount", "period_sum"}:
        return "expenses"
    if "amount" in f and f & {"payment", "discount", "gross", "guests"}:
        return "sales"
    for t in sums:  # "Дата; Выручка": the name of the money column says what the table is
        for ds, rx in TITLE_RULES:
            if ds in ("sales", "expenses", "purchases", "payroll", "refunds", "discounts", "writeoffs", "debts") and re.search(rx, t.lower().replace("ё", "е")):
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


def _hours(v: Any) -> tuple[bool, Decimal | None]:
    """(present, hours) for a cell of a time sheet: 12, "8,5", "10:00-22:00", "Я"."""
    s = _s(v).lower()
    if (n := parse_number(v, "qty")) is not None:
        return n > 0, n if n > 1 else None
    if m := re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?", s):
        a, b = int(m[1]) * 60 + int(m[2] or 0), int(m[3]) * 60 + int(m[4] or 0)
        return True, (Decimal((b - a) % 1440) / 60).quantize(Decimal("0.01"))
    return s in ("я", "+", "v", "✓", "х/я", "д", "н"), None


def _by_label(label: str) -> str:
    low = label.lower().replace("ё", "е").strip()
    return next((k for k, rx in LABEL_RULES if re.search(rx, low)), "expense")


# ---------------------------------------------------------------- import
def import_sheet(sheet: Sheet, m: Mapping, *, year_hint: int | None = None, default_branch: str | None = None,
                 exact: bool = True, file_name: str = "", on: date | None = None) -> Imported:
    """exact=True for files where digits are digits; PDF tables come with exact=False
    and stay unconfirmed until a person looks at them. `on` is the date a person gave for a document without dates."""
    if m.header_row < 0 or m.dataset == "unknown":
        return Imported(problems=[f"Лист «{sheet.name}»: не удалось определить столбцы или тип данных. Укажите их вручную."])
    imp = _Import(sheet, m, year_hint, default_branch, exact, file_name)
    imp.on = on
    imp.run()
    return imp.out


class _Import:
    # columns that a grouped report prints once for the whole group
    HEADS = ("branch", "counterparty", "employee", "category", "doc_number")

    def __init__(self, sheet: Sheet, m: Mapping, year_hint: int | None, branch: str | None, exact: bool, file_name: str):
        self.sh, self.m, self.branch, self.exact, self.out = sheet, m, branch, exact, Imported()
        self.cap = caption(sheet, m.header_row, file_name, year_hint)
        self.year = year_hint or self.cap.year
        self.col = {f: i for i, f in m.columns.items() if f not in ("skip", "period_sum", "label_sum")}
        self.labels = {i: m.headers[i] for i, f in m.columns.items() if f == "label_sum" and i < len(m.headers)}
        self.periods = _periods(sheet.rows[m.header_row], self.cap) if "period_sum" in m.columns.values() else {}
        self.periods = {i: d for i, d in self.periods.items() if m.columns.get(i) == "period_sum"}
        self.today = date.today() + timedelta(days=1)
        self.body = sheet.rows[m.header_row + 1:]
        self.text_cols = [i for i, f in m.columns.items() if f in ("item", "dish", "category", "counterparty", "employee", "branch", "doc_number", "date", "ingredient", "op")]
        self.grouped = sheet.levels is not None or any(self._subtotal(r) for r in self.body[:5000])
        self.month_first = self._us_dates()
        self.bad_dates = 0
        self.on: date | None = None
        self.name, self.guessed, self.signed = file_name, False, False

    # ---------- small helpers ----------
    def _us_dates(self) -> bool:
        """3/15/2025 in the column proves that the month goes first in all of it."""
        i = self.col.get("date")
        if i is None:
            return False
        us = eu = False
        for r in self.body[:5000]:
            if i < len(r) and isinstance(r[i], str) and (x := re.match(r"\s*(\d{1,2})/(\d{1,2})/\d{2,4}", r[i])):
                us, eu = us or int(x[2]) > 12, eu or int(x[1]) > 12
        return us and not eu

    def _subtotal(self, row: list[Any]) -> bool:
        return any(isinstance(row[i], str) and _SUBTOTAL.search(row[i]) for i in self.text_cols if i < len(row))

    def cell(self, f: str) -> Any:
        i = self.col.get(f)
        return self.row[i] if i is not None and i < len(self.row) else None

    def num(self, f: str) -> Decimal | None:
        if f not in self.col:
            return None
        return parse_number(self.cell(f), "qty" if f in ("qty", "norm", "hours", "book_qty", "fact_qty", "balance_qty") else "money")

    def raw(self, f: str) -> str:
        return "" if f not in self.col or is_blank(v := self.cell(f)) else _s(v)

    def add(self, kind: str, amount: Decimal | None = None, raw: Any = None, **over: Any) -> dict[str, Any]:
        r = {**self.base, "kind": kind, "amount": amount, "amount_raw": _s(raw)[:80], **over}
        fl = list(r["flags"])
        if kind in tx.MONEY_KINDS and amount is None:
            fl.append("no_amount" if is_blank(raw) else "bad_number")
        if r["date"] is None and kind not in tx.UNDATED_KINDS and "bad_date" not in fl:
            fl.append("no_date")
        hard = set(fl) - {"date_inferred", "no_category", "period_sum"}
        r["flags"] = list(dict.fromkeys(fl))
        r["confidence"] = 1.0 if self.exact and not hard else (0.9 if not hard else 0.5)
        r["status"] = "review" if hard else ("confirmed" if self.exact else "recognized")
        self.out.records.append(r)
        return r

    def total(self, amount: Decimal, raw: Any, text: str) -> None:
        scope = {"purchases": "purchase", "sales": "sale", "expenses": "expense", "payroll": "payroll", "writeoffs": "writeoff"}.get(self.m.dataset, self.m.dataset)
        self.add("total", amount, raw, total_scope=scope, date=None, flags=[], text=text)
        self.out.records[-1].update(status="confirmed" if self.exact else "recognized", flags=[], confidence=1.0)

    def date_of(self) -> tuple[date | None, list[str]]:
        raw = self.cell("date")
        if is_blank(raw):
            if self.last_date:
                return self.last_date, ["date_inferred"]  # exports print the date once per group of rows
            return self.default_date
        n = parse_number(raw) if not isinstance(raw, (date, datetime)) else None
        if n is not None and n == int(n) and 1 <= n <= 31 and self.cap.one_month:  # a sheet per month, only the day is written
            y, mon = self.cap.one_month
            d = parse_date(f"{y}-{mon}-{int(n)}")
        else:
            d = parse_date(raw, self.year, month_first=self.month_first)
        if d is None and (ym := parse_month(raw, self.year)):
            return month_end(*ym), ["period_sum"]
        if d is None:
            self.bad_dates += 1
            return None, ["bad_date"]
        self.last_date = d
        return d, ["future_date"] if d > self.today else []

    def _default_date(self) -> tuple[date | None, list[str]]:
        """The date is written once above the table: "Накладная № 5 от 01.03.2025", "Инвентаризация на 31.01.2025"."""
        c, ds = self.cap, self.m.dataset
        if self.on:
            whole = c.one_month and c.period[0] != c.period[1] and ds not in ("stock", "debts", "osv", "recipes")
            return self.on, ["date_inferred", *(["period_sum"] if whole else [])]
        if c.doc_date and ds not in ("osv", "debts", "stock"):
            return c.doc_date, ["date_inferred"]
        if ds in ("stock", "debts", "osv"):
            return (c.period[1], ["date_inferred"]) if c.period else (c.doc_date, ["date_inferred"] if c.doc_date else [])
        if c.one_month and ds != "recipes":
            one_day = c.period[0] == c.period[1]
            return c.period[1], ["date_inferred"] if one_day else ["date_inferred", "period_sum"]
        return None, []

    # ---------- the main loop ----------
    def run(self) -> None:
        ds = self.m.dataset
        if ds == "osv":
            self.osv()
            return
        self.default_date = self._default_date()
        self.last_date: date | None = None
        self.last_dish: str | None = None
        self.head: dict[str, str] = {}
        parents: list[tuple[int, str]] = []
        levels = self.sh.levels[self.m.header_row + 1:] if self.sh.levels else None
        lead, names = self._group_names() if levels else (0, [])
        used = [i for i, f in self.m.columns.items() if f != "skip"]
        read = {"cash": self._flows, "journal": self._flows, "bank": self._flows, "stock": self._stock, "debts": self._debts, "recipes": self._recipe, "actions": self._action}.get(ds, self._plain)
        for n, row in enumerate(self.body, start=self.m.header_row + 2):
            if len(self.out.records) >= MAX_ROWS:
                self.out.problems.append(f"Лист «{self.sh.name}»: загружены первые {MAX_ROWS} строк.")
                break
            self.row = row
            filled = [c for c in row if not is_blank(c)]
            if not filled:
                continue
            if len(filled) >= 4 and [parse_number(c) for c in filled] == [Decimal(k) for k in range(1, len(filled) + 1)]:
                continue  # "1 2 3 4 5" under the header of a printed form
            first = _s(filled[0])
            if self._subtotal(row):  # it closes its own group and the groups inside it, not the outer ones
                at = next((i for i, c in enumerate(row) if not is_blank(c)), 0)
                self.head = {f: v for f, v in self.head.items() if self.col.get(f, 0) < at}
                self.out.skipped += 1
                continue
            if levels:
                lv = levels[n - self.m.header_row - 2]
                nxt = levels[n - self.m.header_row - 1] if n - self.m.header_row - 1 < len(levels) else 0
                parents = [p for p in parents if p[0] < lv]
                if nxt > lv and not _TOTAL.match(first):  # a group of the report: its sums repeat the rows below
                    if d := parse_date(first, self.year):
                        self.last_date = d
                    else:
                        parents.append((lv, first))
                    self.out.skipped += 1
                    continue
            if _TOTAL.match(first):
                self.base = self._base(n, None, [])
                t = self._total_of()
                if t is None or self.periods or self.labels:
                    self.out.skipped += 1
                else:
                    self.total(t, self.cell("amount"), first)
                continue
            if not any(i < len(row) and not is_blank(row[i]) for i in used):
                continue
            if names:  # "Контрагент, Номенклатура" in one column: the depth of the row says what its name is
                chain = [*(p[1] for p in parents), first][-len(names):]
                self.names = dict(zip(names[-len(chain):], chain, strict=True)) if len(chain) == len(names) or len(names) == 1 else {names[-1]: first}
            d, flags = self.date_of()
            self.base = self._base(n, d, flags)
            if names:
                self.base.update({f: self.names.get(f) or (None if f == self.m.columns.get(lead) else self.base[f]) for f in ("item", "counterparty", "employee", "branch", "category", "doc_number")})
            if parents:
                self.base["text"] = " › ".join([*(p[1] for p in parents), self.base["text"]])[:500]
            if self.periods:
                self._across(first)
                continue
            if self.labels:
                before = self.base
                self._by_items()
                self.base = before
            if not self.labels or self.col.keys() & {"pay_cash", "pay_card", "pay_transfer"}:
                read()
        if self.bad_dates:
            self.out.problems.append(f"Лист «{self.sh.name}»: дата не распознана в {self.bad_dates} строках, они отправлены на проверку.")
        no_date = sum("no_date" in r["flags"] for r in self.out.records)
        if no_date and "date" not in self.col:
            self.out.problems.append(f"Лист «{self.sh.name}»: в таблице нет дат. " + ("Отчёт охватывает несколько месяцев: выгрузите его по месяцам или по дням."
                                     if self.cap.period else "Укажите дату документа: кнопка «Описание»."))
        if self.guessed and not self.signed:
            self.out.problems.append(f"Лист «{self.sh.name}»: не указано, кто кому должен. Суммы прочитаны как долги перед вами. Если должны вы, выберите для столбца «Мы должны».")
        if not self.out.records:
            self.out.problems.append(f"Лист «{self.sh.name}»: подходящих строк не найдено.")

    def _group_names(self) -> tuple[int, list[str]]:
        """What each outline level of a 1C report means: from the caption "Контрагент, Номенклатура" or from captions one under another."""
        lead = min((i for i, f in self.m.columns.items() if f not in ("skip", "period_sum")), default=0)
        words = re.split(r"[,/\n]", self.m.headers[lead]) if lead < len(self.m.headers) else []
        for r in self.body[:5]:
            filled = [i for i, c in enumerate(r) if not is_blank(c)]
            if filled != [lead] or not match_column(_s(r[lead])):
                break
            words.append(_s(r[lead]))
        names = [("item" if f == "dish" else f) for w in words if (f := match_column(w))]
        return lead, names if len(names) > 1 and len(set(names)) == len(names) and set(names) <= {"item", "counterparty", "employee", "branch", "category", "doc_number", "date"} else []

    def _total_of(self) -> Decimal | None:
        t = self.num("amount")
        if t is None and self.m.dataset in ("sales", "purchases", "expenses") and "gross" in self.col and "amount" not in self.col:
            t = self.num("gross")
        return t

    def _base(self, n: int, d: date | None, flags: list[str]) -> dict[str, Any]:
        head = {f: self.raw(f) for f in self.HEADS}
        same = not (head["doc_number"] or head["counterparty"] or self.raw("date"))
        goods = self.raw("item") or self.raw("dish")
        for f in self.HEADS:
            if head[f]:
                self.head[f] = head[f]
            elif self.grouped or (same and goods and f in ("doc_number", "counterparty", "branch") and "date" in self.col):
                head[f] = self.head.get(f, "")  # lines of one invoice: the supplier and the number are written once
            else:
                self.head.pop(f, None)
        text, raw_date = self.raw("text"), _s(self.cell("date"))
        g, qty = self.num("guests"), self.num("qty")
        price, amt = self.num("price"), self.num("amount")
        flags = list(flags)
        if qty is not None and three_digits(raw := self.cell("qty") or "") and price and amt:  # 1.250: the money tells which one it is
            big = parse_number(raw, "money")
            if abs(big * price - amt) <= abs(amt) / 50 < abs(qty * price - amt):
                qty = big
        if qty is None and self.raw("qty"):
            flags.append("bad_number")
        cost = self.num("cost")
        if (unit_cost := self.num("unit_cost")) is not None:
            if self.m.dataset not in ("sales", "refunds", "voids"):
                price = price if price is not None else unit_cost
            elif cost is None and qty is not None:
                cost = (unit_cost * qty).quantize(Decimal("0.01"))
        return {
            "row": n, "date": d, "date_raw": raw_date[:80], "time": parse_time(self.cell("time")) or parse_time(self.cell("date")),
            "doc_number": (head["doc_number"] or self.cap.doc_number or "")[:80] or None, "item": self.raw("item")[:300] or None, "category": head["category"][:60] or None,
            "counterparty": (head["counterparty"] or (self.cap.counterparty if self.m.dataset in ("purchases", "receipts") else None) or "")[:300] or None,
            "employee": head["employee"][:200] or None, "branch": head["branch"][:120] or self.branch, "qty": qty, "unit": self.raw("unit")[:20] or None, "price": price,
            "cost": cost, "payment": _payment(self.cell("payment")), "due_date": parse_date(self.cell("due"), self.year),
            "text": text or " | ".join(_s(c) for c in self.row if not is_blank(c))[:500], "flags": flags, "guests": int(g) if g is not None else None}

    # ---------- kinds of tables ----------
    def _by_items(self) -> None:
        """Items across the columns: every filled cell is one operation of the row's date."""
        for i, label in self.labels.items():
            v = self.row[i] if i < len(self.row) else None
            n = parse_number(v)
            if is_blank(v) or n == 0 or (kind := _by_label(label)) == "skip":
                continue
            self.base = {**self.base, "text": label[:500], "category": None, "guests": None}
            self._money(kind, n, v, {"text": label[:500]})

    def _across(self, first: str) -> None:
        """Months or days across the columns: every filled cell is one operation."""
        ds, label = self.m.dataset, self.base["category"] or self.base["item"] or self.base["counterparty"] or first
        for i, d in self.periods.items():
            v = self.row[i] if i < len(self.row) else None
            if is_blank(v):
                continue
            whole = parse_date(self.sh.rows[self.m.header_row][i]) is None and not isinstance(parse_number(self.sh.rows[self.m.header_row][i]), Decimal)
            flags = [*(["period_sum"] if whole else []), *(["future_date"] if d > self.today and not whole else [])]
            over: dict[str, Any] = {"date": d, "flags": flags, "text": f"{label} · {_s(self.sh.rows[self.m.header_row][i])}"[:500]}
            if ds == "shifts":
                here, hours = _hours(v)
                if here:
                    self.add("shift", None, None, qty=hours, unit="ч", **over)
                continue
            n = parse_number(v)
            if n == 0:
                continue
            kind = DATASET_KIND.get(ds, "expense")
            if ds in ("journal", "expenses", "sales") and "category" in self.col:
                kind = _by_label(label) if ds != "sales" or _by_label(label) in ("skip", "refund") else "sale"
            if kind == "skip":
                continue
            self._money(kind, n, v, over)

    def _money(self, kind: str, amt: Decimal | None, raw: Any, over: dict[str, Any]) -> None:
        if kind == "expense":
            cat = tx.classify_expense(self.base["category"], over.get("text", self.base["text"]), over.get("item", self.base["item"]))
            over = {**over, "category": cat or "unclassified_out"}
            if not cat:
                over["flags"] = [*over.get("flags", self.base["flags"]), "no_category"]
        elif kind == "payroll":
            over = {**over, "category": "salary"}
        self.add(kind, None if amt is None else abs(amt) if kind != "sale" else amt, raw, **over)

    def _flows(self) -> None:
        ds, before = self.m.dataset, len(self.out.records)
        amt, raw_amt = self.num("amount"), self.cell("amount")
        if ds == "bank":
            pairs = [("income", "bank_in"), ("outcome", "bank_out")]
        elif ds == "journal":
            pairs = [("income", "sale"), ("outcome", "expense")]
        else:
            take = next((f for f in ("income", "pay_cash", "amount") if f in self.col), "income")  # "Выручка" of a cash report is money put into the desk
            pairs = [("open_balance", "cash_open"), (take, "cash_in"), ("outcome", "cash_out"),
                     ("deposit", "cash_deposit"), ("close_balance", "cash_close")]
        for f, kind in pairs:
            v = self.num(f)
            if v is None:
                if self.raw(f) and kind != "cash_open":
                    self.add(kind, None, self.cell(f))
                continue
            if v == 0 and kind not in ("cash_open", "cash_close"):
                continue
            if kind.startswith("cash"):
                self.add(kind, v, self.cell(f), payment="cash")
            elif kind == "expense":
                self._money(kind, v, self.cell(f), {})
            else:
                self.add(kind, abs(v) if ds == "bank" else v, self.cell(f))
        if ds == "bank" and len(self.out.records) == before and amt is not None:
            self.add("bank_in" if amt >= 0 else "bank_out", abs(amt), raw_amt)
        elif ds == "journal" and len(self.out.records) == before and amt is not None:
            kind = _by_label(self.base["category"] or self.base["item"] or self.base["text"])
            if kind != "skip":
                self._money(kind, amt, raw_amt, {})
        if ds == "cash" and {"pay_card", "pay_transfer"} & self.col.keys():
            for f, how in (("pay_card", "card"), ("pay_transfer", "transfer"), ("pay_cash", "cash")):
                if self.num(f):
                    self.add("sale", self.num(f), self.cell(f), payment=how)
        if len(self.out.records) == before:
            self.out.skipped += 1

    def _stock(self) -> None:
        fact, book, price, amt = self.num("fact_qty"), self.num("book_qty"), self.base["price"], self.num("amount")
        left = self.num("balance_qty")
        if left is None:
            left = parse_number(self.cell("close_balance"), "qty")
        if fact is None and book is None and left is not None:  # "Остаток" of a report is the balance by the books, of an inventory list the counted one
            if re.search(r"инвентар|пересч|фактич", f"{self.cap.text} {self.sh.name}".lower()):
                fact = left
            else:
                book = left
        if fact is None and book is None and self.base["qty"] is not None:
            fact = self.base["qty"]
        item = self.base["item"] or self.raw("dish") or None
        if not item or (fact is None and book is None):
            self.out.skipped += 1
            return
        for kind, q in (("stock_book", book), ("stock_fact", fact)):
            if q is not None:
                value = (q * price).quantize(Decimal("0.01")) if price is not None else \
                    (amt if (fact is None or book is None) else None)
                self.add(kind, value, self.cell("amount") if price is None else None, qty=q, item=item)

    def _debts(self) -> None:
        before = len(self.out.records)
        for f in ("receivable", "payable"):
            if self.num(f):
                self.add(f, self.num(f), self.cell(f))
        amt = next((v for f in ("amount", "close_balance", "balance_qty") if (v := parse_number(self.cell(f))) is not None), None)
        if len(self.out.records) == before and amt:
            title = f"{self.cap.text} {self.sh.name} {self.name} {' '.join(self.m.headers)}".lower()
            ours, theirs = re.search(r"кредитор|поставщик|мы должн|кому должн|наш долг", title), re.search(r"дебитор|покупател|клиент|нам должн|должник|кто (нам )?должен", title)
            owe = bool(ours) and not theirs
            self.guessed = self.guessed or bool(ours) == bool(theirs)
            self.signed = self.signed or amt < 0
            self.add("payable" if (amt < 0) != owe else "receivable", abs(amt), self.cell("amount"))
        if len(self.out.records) == before:
            self.out.skipped += 1

    def _recipe(self) -> None:
        dish = self.raw("dish") or (self.last_dish or "")
        ing = self.raw("ingredient") or (self.base["item"] or "")
        self.last_dish = dish or self.last_dish
        q = self.num("norm") if "norm" in self.col else self.base["qty"]
        if not dish or not ing:
            self.out.skipped += 1
            return
        self.add("recipe", self.num("amount"), self.cell("amount"), parent_item=dish[:300], item=ing[:300], qty=q,
                 flags=[] if q is not None else ["bad_number"], date=None)

    def _action(self) -> None:
        """A log of actions: what was done, by whom and when."""
        what = self.raw("event") or self.raw("op")
        if not what:
            self.out.skipped += 1
            return
        self.add("action", self.num("amount"), self.cell("amount"), item=what[:300], text=" · ".join(x for x in (self.raw("text"), self.raw("item") or self.raw("dish")) if x)[:500])

    def _plain(self) -> None:
        ds, base, flags = self.m.dataset, self.base, self.base["flags"]
        kind = DATASET_KIND[ds]
        op = self.raw("op").lower()
        if op and re.match(r"отмен|удал", self.m.headers[self.col["op"]].lower()):  # a column "Отменён: да / нет"
            op = "отмена" if op in ("да", "yes", "1", "true", "+", "истина") else "" if op in ("нет", "no", "0", "false", "-", "ложь") else op
        kind = next((k for k, rx in OP_RULES if op and re.search(rx, op)), kind)
        amt, raw_amt = self.num("amount"), self.cell("amount")
        item = base["item"] or (self.raw("dish")[:300] or None)
        over: dict[str, Any] = {"item": item}
        gross, disc = self.num("gross"), self.num("discount")
        own = {"refunds": "refund", "discounts": "discount"}.get(ds)
        if own and own in self.col:  # "Сумма без скидки | Скидка | Итого": the discount, not the sum of the receipt
            amt, raw_amt = self.num(own), self.cell(own)
            if not amt:
                self.out.skipped += 1
                return
            self._money(kind, abs(amt), raw_amt, over)
            return
        if amt is None and gross is not None and not self.raw("amount"):
            amt = gross - abs(disc or 0)
        if amt is None and base["qty"] is not None and base["price"] is not None and "amount" not in self.col:
            amt = (base["qty"] * base["price"]).quantize(Decimal("0.01"))
        ways = [(f, how, v) for f, how in (("pay_cash", "cash"), ("pay_card", "card"), ("pay_transfer", "transfer")) if (v := self.num(f))]
        if amt is None and ways:
            amt = sum((v for _, _, v in ways), Decimal(0))
        if amt is None:
            amt = next((v for f in ("income", "outcome") if (v := self.num(f)) is not None), None)
        if amt is None and ds in ("refunds", "discounts", "writeoffs"):
            amt = self.num({"refunds": "refund", "discounts": "discount", "writeoffs": "cost"}[ds])
        if amt is None and is_blank(raw_amt) and base["qty"] is None and self.num("hours") is None:
            self.out.skipped += 1  # group captions such as a category name
            return
        if kind == "sale" and amt is not None and amt < 0:
            kind, amt = "refund", -amt
        if kind == "shift":
            over["qty"], over["unit"] = self.num("hours") if "hours" in self.col else base["qty"], "ч"
        if kind in ("receipt", "transfer", "shift"):
            self.add(kind, amt, raw_amt if amt is not None else None, **over)
            return
        if kind == "sale" and len(ways) > 1 and not item and abs(sum(v for _, _, v in ways) - amt) <= 1:  # a day split by the way of payment
            for n, (f, how, v) in enumerate(ways):
                self.add("sale", v, self.cell(f), payment=how, guests=base["guests"] if not n else None, cost=base["cost"] if not n else None, **over)
        else:
            if kind == "sale" and len(ways) == 1 and not base["payment"]:
                over["payment"] = ways[0][1]
            self._money(kind, amt, raw_amt, over)
        if kind == "sale":
            for f, k in (("discount", "discount"), ("refund", "refund")):
                if self.num(f):
                    self.add(k, abs(self.num(f)), self.cell(f), item=item, qty=None, cost=None)
            if "amount" in self.col or ways:  # "Дата; Выручка; Расход" in one table
                if self.num("outcome"):
                    cat = tx.classify_expense(base["category"], self.raw("text"), None)
                    self.add("expense", abs(self.num("outcome")), self.cell("outcome"), category=cat or "unclassified_out", item=None, qty=None, cost=None, guests=None,
                             flags=flags if cat else [*flags, "no_category"])
        if "amount" in self.col and kind == "expense" and self.num("income"):
            self.add("sale", self.num("income"), self.cell("income"), category=None, item=None, qty=None, cost=None)

    # ---------- trial balance ----------
    def osv(self) -> None:
        """Оборотно-сальдовая ведомость: one account by counterparties or goods, or the whole chart of accounts."""
        balances = {i for i, f in self.m.columns.items() if f in _BALANCES}
        name_col = next((i for i, f in self.m.columns.items() if f == "account"), min((i for i, h in enumerate(self.m.headers) if h and i not in balances), default=0))
        end, start = (self.cap.period[1], self.cap.period[0]) if self.cap.period else (self.on, None)
        self.default_date, self.last_date, self.head = (end, []), None, {}
        about = f"Период {start:%d.%m.%Y}–{end:%d.%m.%Y}" if start else ""
        levels = self.sh.levels[self.m.header_row + 1:] if self.sh.levels else [0] * len(self.body)
        lines: list[dict[str, Any]] = []
        name = ""
        for n, (row, lv) in enumerate(zip(self.body, levels, strict=False), start=self.m.header_row + 2):
            self.row = row
            if not any(not is_blank(c) for c in row):
                continue
            cell = _s(row[name_col]) if name_col < len(row) else ""
            mark = self.raw("indicator").lower()
            kind = "qty" if mark.startswith("кол") else "sum"
            if not cell and not (kind == "qty" and lines):
                continue
            name = cell or name
            if _TOTAL.match(name):
                continue
            v = {f: self.num(f) or Decimal(0) for f in _BALANCES}
            if not cell or (lines and kind == "qty" and lines[-1]["name"] == name):
                lines[-1]["qty"] = v["close_debit"] - v["close_credit"]
                continue
            lines.append({"n": n, "name": name, "level": lv, "code": _ACCOUNT.match(name), "qty": None, **v})
        books = [x for x in lines if x["code"]]
        people = [x for x in lines if not x["code"] and (x["qty"] or any(x[f] for f in _BALANCES))]
        titles = {i: h.lower() for i, h in enumerate(self.m.headers)}
        title_col = next((i for i, h in titles.items() if i != name_col and "наименован" in h), None)
        code = self.cap.account or (books[0]["code"][1] if len(books) == 1 else None)
        role = tx.account_role(code) if code else None
        if people and role in ("receivable", "payable", "stock"):
            top = min(x["level"] for x in people)  # deeper rows are contracts of the same counterparty
            rows = [x for x in people if x["level"] == top]
            for x in rows:
                self.row = self.sh.rows[x["n"] - 1]
                self.base = {**self._base(x["n"], end, []), "doc_number": code, "item": None, "counterparty": None, "text": f"Счёт {code}: {x['name']}. {about}".strip(), "category": None}
                left = x["close_debit"] - x["close_credit"]
                if role == "stock":
                    if left or x["qty"]:
                        self.add("stock_book", left, left, item=x["name"][:300], qty=x["qty"])
                elif left:
                    self.add("receivable" if left > 0 else "payable", abs(left), left, counterparty=x["name"][:300])
            whole = next((b for b in books if b["code"][1] == code), None)
            got = sum((x["close_debit"] - x["close_credit"] for x in rows), Decimal(0))
            if whole and abs(got - (whole["close_debit"] - whole["close_credit"])) > 1:
                self.out.problems.append(f"Счёт {code}: сумма по строкам {got}, сальдо счёта {whole['close_debit'] - whole['close_credit']}. Проверьте вложенные строки отчёта.")
                for r in self.out.records:
                    r["status"], r["flags"] = "review", [*r["flags"], "amount_mismatch"]
        else:
            codes = {b["code"][1] for b in books}
            for b in books:
                c = b["code"][1]
                parent = c.rsplit(".", 1)[0] if "." in c else ""
                if parent in codes and (tx.account_role(c) is None or tx.account_role(parent) == tx.account_role(c)):
                    continue  # the parent account already contains it
                if re.fullmatch(r"\d+00", c) and len(c) == 4 and any(x != c and x.startswith(c.rstrip("0") or c) for x in codes):
                    continue  # 1200 is the group of 1210, 1250, …
                self.row = self.sh.rows[b["n"] - 1]
                title = (_s(self.row[title_col]) if title_col is not None and title_col < len(self.row) else "") or b["code"][2] or ""
                self.base = {**self._base(b["n"], end, []), "doc_number": c, "item": (title or f"Счёт {c}")[:300], "counterparty": None, "category": None, "text": about}
                for kind, v in (("acc_debit", b["turn_debit"]), ("acc_credit", b["turn_credit"]), ("acc_end", b["close_debit"] - b["close_credit"])):
                    if v:
                        self.add(kind, v, v)
        if not end:
            self.out.problems.append("В ведомости не найден период. Укажите его в заголовке, например «за март 2025 г.».")
        if not self.out.records:
            self.out.problems.append(f"Лист «{self.sh.name}»: подходящих строк не найдено.")
