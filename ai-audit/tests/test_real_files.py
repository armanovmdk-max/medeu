"""Tables as people and programs really export them, and an independent check of the calculations.

`Shop` is a small simulated business. It knows its own totals, writes files in the formats of
iiko, 1C and hand-made Excel sheets, and the ledger must come to the same numbers."""

import asyncio
import io
import random
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import openpyxl
import pytest

from audit.documents import parsers
from audit.documents.service import register
from audit.documents.tabular import Sheet, detect, import_sheet
from audit.engine import ledger
from audit.engine.detectors import Detectors
from audit.engine.values import base_unit, norm_name, parse_date, parse_number, parse_period
from tests.conftest import settle


def book(rows, title="TDSheet", levels=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    for i, r in enumerate(rows, 1):
        ws.append(list(r))
        if levels and levels[i - 1]:
            ws.row_dimensions[i].outlineLevel = levels[i - 1]
    b = io.BytesIO()
    wb.save(b)
    b.seek(0)
    return b


async def add(s, biz, stream, name):
    s.docs.submit(await asyncio.to_thread(register, biz, stream, name))


def read(rows, name="файл", title="Лист1", levels=None, **kw):
    sh = Sheet(title, [list(r) for r in rows], levels=levels)
    m = detect(sh, name)
    return m, import_sheet(sh, m, file_name=name, **kw)


def pick(res, *fields, kind=None):
    return [tuple(r[f] for f in fields) for r in res.records if kind is None or r["kind"] == kind]


# ---------------------------------------------------------------- values
@pytest.mark.parametrize("text, money, qty", [
    ("12,500", 12500, "12.5"), ("1.250", 1250, "1.25"), ("10.000", 10000, "10"), ("0,125", "0.125", "0.125"), ("1 250,50", "1250.5", "1250.5"), ("1,250,000", 1250000, 1250000),
    ("125,000.50", "125000.5", "125000.5"), ("15 000 тг", 15000, 15000), ("(500)", -500, -500), ("15000-00", None, None), ("1/2", None, None)])
def test_money_and_weight_are_read_differently(text, money, qty):
    want = [None if v is None else D(str(v)) for v in (money, qty)]
    assert [parse_number(text), parse_number(text, "qty")] == want


def test_dates_units_and_names():
    want = date(2025, 2, 1)
    assert {parse_date(x) for x in ("01.02.2025", "2025/02/01", "1 февраля 2025 г.", "1-фев-25", "Feb 1, 2025", "1 ақпан 2025", "2025-02-01T10:00:00")} == {want}
    assert parse_period("Период: с 01.03.2025 по 31.03.2025") == (date(2025, 3, 1), date(2025, 3, 31))
    assert parse_period("за январь - март 2025 г.") == (date(2025, 1, 1), date(2025, 3, 31)) and parse_period("Маргарин 2025") is None
    assert base_unit("граммы") == ("кг", D("0.001")) and base_unit("Литры")[0] == "л" and base_unit("бут.") == base_unit("шт")
    assert norm_name("Молоко 3,2% 1 л") == norm_name("молоко 3.2 % 1л") != norm_name("Молоко 32% 1л")


# ---------------------------------------------------------------- formats
def test_iiko_report_with_groups_and_subtotals():
    m, r = read([["OLAP Отчет по продажам"], [], ["Торговое предприятие", "Учетный день", "Группа блюда", "Блюдо", "Количество блюд", "Сумма со скидкой, тг.", "Сумма скидки, тг.", "Себестоимость, тг."],
                 ["Медеу", datetime(2025, 3, 1), "Супы", "Лагман", 10, 25000, 0, 9000], [None, None, None, "Шурпа", 5, 15000, 500, 6000], [None, None, "Супы всего", None, 15, 40000, 500, 15000],
                 [None, None, "Напитки", "Чай", 30, 9000, 0, 900], [None, "01.03.2025 всего", None, None, 45, 49000, 500, 15900], ["Медеу всего", None, None, None, 45, 49000, 500, 15900], ["Итого", None, None, None, 45, 49000, 500, 15900]])
    assert m.dataset == "sales"
    assert pick(r, "item", "amount", "cost", "category", "branch", kind="sale") == [("Лагман", 25000, 9000, "Супы", "Медеу"), ("Шурпа", 15000, 6000, "Супы", "Медеу"), ("Чай", 9000, 900, "Напитки", "Медеу")]
    assert pick(r, "amount", kind="discount") == [(500,)] and pick(r, "amount", kind="total") == [(49000,)]


def test_1c_report_keeps_groups_in_outline_levels(tmp_path):
    f = tmp_path / "a.xlsx"
    f.write_bytes(book([["Продажи"], ["Период: 01.03.2025 - 31.03.2025"], ["Контрагент, Номенклатура", "Количество", "Выручка", "Рентабельность, %"], ["ИП Асанов", 15, 40000, 62.5], ["Лагман", 10, 25000, 64], ["Шурпа", 5, 15000, 60],
                        ["ТОО Гранит", 4, 10000, 64], ["Лагман", 4, 10000, 64], ["Итого", 19, 50000, None]], levels=[0, 0, 0, 0, 1, 1, 0, 1, 0]).getvalue())
    sh = parsers.read_xlsx(f)[0]
    r = import_sheet(sh, detect(sh, "Продажи"))
    assert pick(r, "counterparty", "item", "amount", "date", kind="sale") == [("ИП Асанов", "Лагман", 25000, date(2025, 3, 31)), ("ИП Асанов", "Шурпа", 15000, date(2025, 3, 31)), ("ТОО Гранит", "Лагман", 10000, date(2025, 3, 31))]
    assert all("period_sum" in x["flags"] for x in r.records if x["kind"] == "sale")


OSV = [["Счет", "Сальдо на начало периода", None, "Обороты за период", None, "Сальдо на конец периода", None], ["Контрагенты", "Дебет", "Кредит", "Дебет", "Кредит", "Дебет", "Кредит"]]


def test_trial_balance_of_one_account():
    rows = [["Оборотно-сальдовая ведомость по счету 3310 за Март 2025 г."], *OSV, ["Договоры"], ["3310", None, 200000, 600000, 700000, None, 300000], ["ТОО Алма", None, 200000, 600000, 650000, None, 250000],
            ["Договор 1", None, 200000, 600000, 650000, None, 250000], ["ИП Мясо", None, None, None, 50000, None, 50000], ["Без договора", None, None, None, 50000, None, 50000], ["Итого", None, 200000, 600000, 700000, None, 300000]]
    m, r = read(rows, levels=[0, 0, 0, 0, 0, 1, 2, 1, 2, 0])
    assert m.dataset == "osv" and pick(r, "kind", "counterparty", "amount", "date", "status") == [("payable", "ТОО Алма", 250000, date(2025, 3, 31), "confirmed"), ("payable", "ИП Мясо", 50000, date(2025, 3, 31), "confirmed")]
    _, flat = read(rows)  # levels are lost: contracts look like counterparties, the sum betrays it
    assert "Проверьте вложенные строки" in flat.problems[0] and {x["status"] for x in flat.records} == {"review"}


def test_trial_balance_with_quantities_and_the_whole_chart():
    head = [["Счет", "Показа-тели", *OSV[0][1:]], ["Номенклатура", None, *OSV[1][1:]]]
    _, r = read([["Оборотно-сальдовая ведомость по счету 1330 за Март 2025 г."], *head, ["1330", "БУ", 300, None, 700, 650, 350, None], [None, "Кол.", 60, None, 140, 130, 70, None], ["Мука", "БУ", 100, None, 200, 250, 50, None], [None, "Кол.", 20, None, 40, 50, 10, None],
                 ["Мясо", "БУ", 200, None, 500, 400, 300, None], [None, "Кол.", 40, None, 100, 80, 60, None]])
    assert pick(r, "kind", "item", "qty", "amount") == [("stock_book", "Мука", 10, 50), ("stock_book", "Мясо", 60, 300)]
    _, r = read([["Оборотно-сальдовая ведомость за Март 2025 г."], ["Счет", "Наименование счета", *OSV[0][1:]], [None, None, *OSV[1][1:]], ["1200", "Дебиторы", 100, None, 500, 450, 150, None], ["1210", "Покупатели", 100, None, 500, 450, 150, None], ["6010", "Доход", None, None, 1650, 1650, None, None]])
    assert pick(r, "doc_number", "item", "amount", kind="acc_end") == [("1210", "Покупатели", 150)] and pick(r, "doc_number", kind="acc_credit") == [("1210",), ("6010",)]


def test_invoice_details_are_above_the_table():
    m, r = read([["Накладная на отпуск запасов на сторону № 125 от 05.03.2025"], ["Поставщик: ТОО «Алма Фуд», БИН 070740000000"], ["№ п/п", "Наименование, характеристика", "Ед. изм.", "Количество", None, "Цена", "Сумма без НДС", "Сумма НДС", "Сумма с НДС"],
                 [None, None, None, "подлежит отпуску", "отпущено", None, None, None, None], [1, 2, 3, 4, 5, 6, 7, 8, 9], [1, "Мука", "кг", 50, 48, 250, 12000, 1440, 13440], ["Итого", None, None, 50, 48, None, 12000, 1440, 13440]])
    assert m.dataset == "purchases" and pick(r, "date", "doc_number", "counterparty", "item", "qty", "amount", kind="purchase") == [(date(2025, 3, 5), "125", "ТОО «Алма Фуд»", "Мука", 48, 13440)]


def test_months_and_days_across_the_columns():
    _, r = read([["Расходы за 2025 год"], ["Статья", "Январь", "Февраль", "Итого"], ["Аренда", 300, 310, 610], ["Зарплата", 600, None, 600], ["Итого", 900, 310, 1210]])
    assert pick(r, "kind", "category", "date", "amount") == [("expense", "rent", date(2025, 1, 31), 300), ("expense", "rent", date(2025, 2, 28), 310), ("payroll", "salary", date(2025, 1, 31), 600)]
    _, r = read([["Отчет о прибылях и убытках"], ["Показатель", "Январь 2025", "Февраль 2025"], ["Выручка", 1000, 1200], ["Себестоимость", 350, 420], ["Валовая прибыль", 650, 780], ["Аренда", 200, 200], ["Чистая прибыль", 450, 580]])
    assert [x[0] for x in pick(r, "kind")] == ["sale", "sale", "purchase", "purchase", "expense", "expense"]
    _, r = read([["Табель за март 2025"], ["ФИО", "Должность", *range(1, 8), "Всего"], ["Асель", "повар", 12, "10:00-22:00", None, "В", 8, None, None, 32]])
    assert pick(r, "kind", "employee", "date", "qty") == [("shift", "Асель", date(2025, 3, 1), 12), ("shift", "Асель", date(2025, 3, 2), 12), ("shift", "Асель", date(2025, 3, 5), 8)]


def test_sheet_per_month_with_day_numbers_and_ways_of_payment():
    _, r = read([["День", "Наличные", "Kaspi", "Итого", "Расход"], [1, 30, 20, 50, 8], [2, 25, 15, 40, None]], title="Январь 2025")
    assert pick(r, "date", "payment", "amount", kind="sale") == [(date(2025, 1, 1), "cash", 30), (date(2025, 1, 1), "transfer", 20), (date(2025, 1, 2), "cash", 25), (date(2025, 1, 2), "transfer", 15)]
    assert pick(r, "date", "amount", kind="expense") == [(date(2025, 1, 1), 8)]


def test_month_first_dates_and_percent_columns():
    _, r = read([["Date", "Item", "Qty", "Amount", "Discount, %"], ["3/1/2025", "Tea", 1, 500, 10], ["3/15/2025", "Tea", 2, 900, 10]])
    assert pick(r, "kind", "date", "amount") == [("sale", date(2025, 3, 1), 500), ("sale", date(2025, 3, 15), 900)]
    _, r = read([["Дата", "Чек", "Сумма без скидки", "Сумма скидки", "Тип оплаты"], ["01.03.2025", 1, "10 000", "1 000", "Наличные"], ["01.03.2025", 2, "5 000", "-", "Kaspi QR"]], title="Чеки")
    assert pick(r, "kind", "amount", "payment") == [("sale", 9000, "cash"), ("discount", 1000, "cash"), ("sale", 5000, "transfer")]


@pytest.mark.parametrize("name, rows, kinds, asks", [
    ("долги", [["Покупатель", "Долг"], ["ТОО Альфа", "120000"], ["ИП Бета", "45000"]], [("receivable", 120000), ("receivable", 45000)], False),
    ("Лист1", [["Поставщик", "Задолженность"], ["ТОО Альфа", "120000"]], [("payable", 120000)], False),
    ("кто", [["Контрагент", "Долг", "Срок оплаты"], ["ТОО Альфа", "120000", "01.03.2025"]], [("receivable", 120000)], True),
    ("сальдо", [["Контрагент", "Сумма долга"], ["ТОО Альфа", 120000], ["ИП Бета", -3000]], [("receivable", 120000), ("payable", 3000)], False),
    ("Продажи", [["Дата", "Товар", "Долг", "Сумма"], ["01.03.2025", "Чай", 0, 300]], [("sale", 300)], False),
    ("Взаиморасчеты с клиентами за март 2025", [["Контрагент", "Долг на начало", "Приход", "Расход", "Долг на конец"], ["ТОО Альфа", 100, 50, 30, 120], ["ИП Бета", 10, 0, 30, -20]], [("receivable", 120), ("payable", 20)], False),
    ("Ведомость март 2025", [["Поставщик", "Сальдо на начало", "Приход", "Расход", "Сальдо на конец"], ["ТОО Альфа", 100, 50, 30, 120]], [("payable", 120)], False),
    ("Лист", [["Кому должны", "Сумма"], ["Мясокомбинат", "50000"]], [("payable", 50000)], False),
    ("Лист", [["Должник", "Сумма"], ["Асель", "5000"]], [("receivable", 5000)], False),
    ("касса", [["Дата", "Контрагент", "Остаток на начало", "Приход", "Расход", "Остаток на конец"], ["01.03.2025", "ТОО Альфа", 0, 500, 100, 400]], [("cash_open", 0), ("cash_in", 500), ("cash_out", 100), ("cash_close", 400)], False),
])
def test_short_lists_of_debts(name, rows, kinds, asks):
    r = read(rows, name, on=date(2025, 3, 31))[1]
    assert pick(r, "kind", "amount") == kinds and any("кто кому должен" in p for p in r.problems) == asks


@pytest.mark.parametrize("name, rows, expected", [
    ("скидки", [["Дата", "Чек", "Сумма без скидки", "Скидка", "Итого"], ["01.03.2025", "15", 10000, 1000, 9000]], [("discount", 1000, None)]),
    ("возвраты", [["Дата", "Чек", "Сумма чека", "Сумма возврата"], ["01.03.2025", "15", 10000, 1000]], [("refund", 1000, None)]),
    ("чеки", [["Номер чека", "Дата", "Блюдо", "Сумма", "Отменён"], ["15", "01.03.2025", "Плов", 4000, "нет"], ["16", "01.03.2025", "Чай", 300, "да"]], [("sale", 4000, None), ("void", 300, None)]),
    ("расходы", [["Дата", "На что", "Сколько"], ["02.03.2025", "Такси", "2000"]], [("expense", 2000, "transport")]),
    ("касса", [["Дата", "Утро", "Наличка", "Расход", "Вечер"], ["01.03.2025", 100, 500, 50, 550]], [("cash_open", 100, None), ("cash_in", 500, None), ("cash_out", 50, None), ("cash_close", 550, None)]),  # revenue of a cash book is derived later and marked as an estimate
    ("расходы", [["Месяц", "Аренда", "Свет", "Итого"], ["Январь 2025", 200000, 30000, 230000], ["Итого", 200000, 30000, 230000]], [("expense", 200000, "rent"), ("expense", 30000, "electricity")]),
    ("учёт", [["Дата", "Выручка", "Закуп", "Аренда", "Зарплата", "Остаток"], ["01.03.2025", 100000, 30000, 5000, 20000, 45000]],
     [("sale", 100000, None), ("purchase", 30000, None), ("expense", 5000, "rent"), ("payroll", 20000, "salary")]),
    ("учёт", [["Дата", "Наличка", "Каспи", "Аренда", "Зарплата", "Итого"], ["01.03.2025", 60000, 40000, 5000, 20000, 100000]],
     [("expense", 5000, "rent"), ("payroll", 20000, "salary"), ("sale", 60000, None), ("sale", 40000, None)]),
])
def test_ordinary_hand_made_tables(name, rows, expected):
    assert pick(read(rows, name)[1], "kind", "amount", "category") == expected


def test_ambiguous_weight_is_settled_by_the_money():
    _, r = read([["Дата", "Поставщик", "Товар", "Кол-во", "Ед.", "Цена", "Сумма"], ["01.03.2025", "А", "Мясо", "1.250", "кг", "3000", "3750"], ["01.03.2025", "А", "Салфетки", "1.250", "шт", "2", "2500"], [None, None, "Стаканы", "10.000", "шт", "5", "50"]])
    assert [x["qty"] for x in r.records] == [D("1.25"), 1250, 10] and r.records[2]["counterparty"] == "А"


def test_web_page_with_xls_extension(tmp_path):
    f = tmp_path / "a.xls"
    f.write_text("<html><meta charset='windows-1251'><table><tr><th>Дата</th><th>Товар</th><th>Сумма</th></tr><tr><td>01.03.2025</td><td>Чай</td><td>1 200,00</td></tr></table></html>", encoding="cp1251")
    sh = parsers.read_xls(f)[0]
    assert pick(import_sheet(sh, detect(sh, "a")), "item", "amount") == [("Чай", 1200)]
    f.write_text('<?xml version="1.0"?><Workbook xmlns:ss="x"><Worksheet ss:Name="Расходы"><Table><Row><Cell><Data ss:Type="String">Дата</Data></Cell><Cell><Data ss:Type="String">Статья</Data></Cell><Cell><Data ss:Type="String">Сумма</Data></Cell></Row>'
                 '<Row><Cell><Data ss:Type="String">01.03.2025</Data></Cell><Cell ss:Index="3"><Data ss:Type="Number">300.5</Data></Cell></Row></Table></Worksheet></Workbook>', encoding="utf-8")
    sh = parsers.read_xls(f)[0]
    assert sh.name == "Расходы" and pick(import_sheet(sh, detect(sh, "a")), "kind", "amount") == [("expense", D("300.5"))]


# ---------------------------------------------------------------- the truth
class Shop:
    MENU = {"Лагман": 2500, "Плов": 2200, "Чай": 300}
    GOODS = {"Мясо": 3000, "Мука": 280, "Рис": 700}
    CARDS = {"Лагман": {"Мясо": D("0.15"), "Мука": D("0.2")}, "Плов": {"Мясо": D("0.12"), "Рис": D("0.18")}, "Чай": {}}

    def __init__(self, seed):
        rnd, self.days = random.Random(seed), [date(2025, 1, 1) + timedelta(days=i) for i in range(90)]
        cost = {d: sum(q * self.GOODS[g] for g, q in c.items()) for d, c in self.CARDS.items()}
        self.sales = [(d, dish, q, q * p, q * cost[dish]) for d in self.days for dish, p in self.MENU.items() for q in [rnd.randint(5, 40)]]
        self.refunds = [(rnd.choice(self.days), 2500 * rnd.randint(1, 3)) for _ in range(6)]
        self.costs = {k: [rnd.randrange(50, 400) * 1000 for _ in range(3)] for k in ("Аренда", "Электроэнергия", "Реклама", "Зарплата")}
        need = defaultdict(D)
        for _, dish, q, _, _ in self.sales:
            for g, n in self.CARDS[dish].items():
                need[g] += n * q
        self.open = {g: D(rnd.randint(20, 60)) for g in self.GOODS}
        self.buys = [(d, g, D(int(need[g] / 9)) + rnd.randint(1, 5)) for d in self.days[4::10] for g in self.GOODS]
        self.lost = {"Мясо": D("7.5"), "Мука": D(0), "Рис": D(12)}  # vanished without a trace
        bought = defaultdict(D)
        for _, g, q in self.buys:
            bought[g] += q
        self.book = {g: self.open[g] + bought[g] - need[g] for g in self.GOODS}
        self.fact = {g: self.book[g] - self.lost[g] for g in self.GOODS}

    # what the ledger must find
    def truth(self):
        s = lambda xs: D(sum(xs))  # noqa: E731
        rev, ref, cogs = s(x[3] for x in self.sales), s(x[1] for x in self.refunds), s(x[4] for x in self.sales)
        opex = s(sum(v) for v in self.costs.values())
        return {"revenue": rev - ref, "refunds": ref, "cogs": cogs, "gross_profit": rev - ref - cogs, "opex": opex, "payroll": s(self.costs["Зарплата"]), "rent": s(self.costs["Аренда"]), "utilities": s(self.costs["Электроэнергия"]),
                "fixed": s(self.costs["Аренда"]) + s(self.costs["Зарплата"]), "variable": s(self.costs["Электроэнергия"]) + s(self.costs["Реклама"]),
                "purchases": s(q * self.GOODS[g] for _, g, q in self.buys), "stock": s(q * self.GOODS[g] for g, q in self.book.items()), "net_profit": rev - ref - cogs - opex}

    # files
    def files(self):
        for m in (1, 2, 3):  # iiko: one report per month, groups printed once
            rows, day_rows = [["OLAP Отчет по продажам"], [], ["Учетный день", "Блюдо", "Количество блюд", "Сумма со скидкой, тг.", "Себестоимость, тг.", "Себестоимость, %"]], [x for x in self.sales if x[0].month == m]
            for d in sorted({x[0] for x in day_rows}):
                today = [x for x in day_rows if x[0] == d]
                rows += [[datetime(d.year, d.month, d.day) if not i else None, dish, q, a, float(c), 35] for i, (_, dish, q, a, c) in enumerate(today)]
                rows.append([f"{d:%d.%m.%Y} всего", None, sum(x[2] for x in today), sum(x[3] for x in today), float(sum(x[4] for x in today)), 35])
            rows.append(["Итого", None, sum(x[2] for x in day_rows), sum(x[3] for x in day_rows), float(sum(x[4] for x in day_rows)), 35])
            yield f"iiko продажи {m:02}.2025.xlsx", book(rows)
        yield "iiko возвраты.xlsx", book([["Возвраты"], ["Дата", "Сумма"], *([f"{d:%d.%m.%Y}", a] for d, a in self.refunds)])
        yield "Расходы.xlsx", book([["Расходы за 2025 год"], ["Статья", "Январь", "Февраль", "Март", "Итого"], *([k, *v, sum(v)] for k, v in self.costs.items())], "2025")
        rev = [sum(x[3] for x in self.sales if x[0].month == m) for m in (1, 2, 3)]
        yield "ОПиУ.xlsx", book([["Отчет о прибылях и убытках"], ["Показатель", "Январь 2025", "Февраль 2025", "Март 2025"], ["Выручка", *rev], ["Аренда", *self.costs["Аренда"]], ["Зарплата", *self.costs["Зарплата"]], ["Чистая прибыль", 1, 2, 3]])
        lines = ["Дата;№ накладной;Поставщик;Товар;Кол-во;Ед.;Цена;Сумма"]
        for d in sorted({b[0] for b in self.buys}):  # number, date and supplier only in the first line; weights with three decimals
            lines += [";".join([*([f"{d:%d.%m.%Y}", f"Н-{d:%m%d}", "ТОО Алма"] if not i else ["", "", ""]), g, f"{q:.3f}", "кг", f"{self.GOODS[g]:,}", f"{q * self.GOODS[g]:,.0f}"]) for i, (_, g, q) in enumerate(b for b in self.buys if b[0] == d)]
        yield "Реестр накладных.csv", io.BytesIO("\n".join(lines).encode("cp1251"))
        yield "Инвентаризация начало.xlsx", book([["Инвентаризация на 31.12.2024"], ["Товар", "Ед. изм.", "Факт", "Цена"], *([g, "кг", float(q), self.GOODS[g]] for g, q in self.open.items())])
        yield "Инвентаризация конец.xlsx", book([["Инвентаризация на 31.03.2025"], ["Товар", "Ед. изм.", "Факт", "Цена"], *([g, "г", float(q * 1000), self.GOODS[g] / 1000] for g, q in self.fact.items())])  # counted in grams
        yield "1С Ведомость по товарам на складах.xlsx", book([["Ведомость по товарам на складах"], ["Период: 01.01.2025 - 31.03.2025"], ["Номенклатура", "Ед. изм.", "Начальный остаток", "Приход", "Расход", "Конечный остаток"], *([g, "кг", 0, 0, 0, float(q)] for g, q in self.book.items())])
        yield "Техкарты.xlsx", book([["Блюдо", "Ингредиент", "Норма", "Ед. изм."], *([dish, g, float(n * 1000), "г"] for dish, c in self.CARDS.items() for g, n in c.items())])
        acc = float(self.truth()["revenue"]) - 1_000_000  # the accountant did not book a million
        yield "1С ОСВ.xlsx", book([["Оборотно-сальдовая ведомость за 1 квартал 2025 г."], ["Счет", "Наименование счета", *OSV[0][1:]], [None, None, *OSV[1][1:]], ["6010", "Доход от реализации", None, None, acc, acc, None, None]])


@pytest.mark.parametrize("seed", [1, 2, 3])
async def test_ledger_agrees_with_the_business(system, biz, seed):
    shop, s = Shop(seed), system()
    for name, f in shop.files():
        await add(s, biz, f, name)
    await settle(s)
    led = ledger.load(ledger.Scope(biz))
    assert led.excluded == 0, "every row of these files is readable"
    got = led.metrics()
    assert got["stock"].status == "estimate" and "оценены по средней закупочной цене" in got["stock"].warnings[0]  # 1C printed quantities only
    truth = shop.truth()
    assert {k: got[k].value for k in truth} == {k: v.quantize(D("0.01")) for k, v in truth.items()}
    assert got["net_profit"].status == "actual"
    det = Detectors(led)
    cards = {d.rule: d for d in det.stock() + det.foodcost() + det.accounting() + det.purchase()}
    lost = sum(q * shop.GOODS[g] for g, q in shop.lost.items())
    assert abs(cards["STK-01"].amount - lost) <= 1 and "другого документа" in cards["STK-01"].problem
    assert abs(cards["ACC-08"].amount - 1_000_000) <= 1
    assert not {"ACC-07", "PUR-04", "PUR-01", "FDC-02", "OCR-01"} & cards.keys()
    # actual use of products against the recipes finds the same loss from the other side, where it is above the 5% threshold
    use = {d.extra["item"]: D(d.extra["over_qty"]) for d in det.foodcost() if d.rule == "FDC-01"}
    assert all(abs(use[g] - shop.lost[g]) < D("0.01") for g in use)


async def test_cash_book_alone_gives_an_estimate(system, biz):
    s = system()
    await add(s, biz, book([["Дата", "Остаток на начало", "Выручка", "Расход", "Назначение", "Остаток на конец"], *([datetime(2025, 3, d), 0, 50000, 20000, "Аренда" if d == 1 else "Закуп продуктов", 30000] for d in range(1, 11))], "Касса"), "касса.xlsx")
    await settle(s)
    m = ledger.load(ledger.Scope(biz)).metrics()
    assert (m["revenue"].value, m["opex"].value, m["cogs"].value, m["net_profit"].value) == (500000, 20000, 180000, 300000)
    assert m["revenue"].status == "estimate" and "приход кассы" in m["revenue"].warnings[-1] and m["net_profit"].status == "estimate"


async def test_month_report_is_not_added_to_daily_records(system, biz):
    s = system()
    await add(s, biz, book([["Дата", "Выручка"], *([datetime(2025, 3, d), 1000] for d in range(1, 32))], "Продажи"), "дни.xlsx")
    await add(s, biz, book([["Отчет о прибылях и убытках"], ["Показатель", "Март 2025", "Апрель 2025"], ["Выручка", 35000, 40000], ["Аренда", 5000, 5000]]), "опиу.xlsx")
    await settle(s)
    led = ledger.load(ledger.Scope(biz))
    m = led.metrics()
    assert m["revenue"].value == 71000 and led.days[0] == date(2025, 3, 1) and [x["profit"] for x in led.monthly()] == [26000, 35000]
    card = next(d for d in Detectors(led).accounting() if d.rule == "ACC-07")
    assert card.amount == 4000
    assert [p["key"] for p in led.series("month")] == ["2025-03", "2025-04"] and led.series("day")[-1]["revenue"] == 1000
    assert ledger.load(ledger.Scope(biz, date(2025, 4, 10), date(2025, 4, 30))).metrics()["revenue"].value is None  # half of a monthly sum is unknown


async def test_log_of_actions(system, biz):
    s, people = system(), ["Асель", "Дана", "Ержан", "Мира"]
    log = [[datetime(2025, 3, d, 14), p, "Удаление блюда из заказа", f"{d}{i}", 1500, ""] for d in range(1, 11) for i, p in enumerate(people) if p == "Ержан" or d in (2, i)]
    log += [[datetime(2025, 3, 5, 9), "Мира", "Вход в систему", None, None, None]]
    await add(s, biz, book([["Журнал событий"], ["Дата и время", "Сотрудник", "Событие", "№ заказа", "Сумма", "Комментарий"], *log], "События"), "события.xlsx")
    await add(s, biz, book([["Дата", "Сотрудник", "Часы"], *([datetime(2025, 3, d), p, 10] for d in range(1, 11) for p in people if (p, d) not in (("Ержан", 6), ("Ержан", 7)))], "Табель"), "табель.xlsx")
    await settle(s)
    led = ledger.load(ledger.Scope(biz))
    assert {r.kind for r in led.rows} == {"action", "shift"} and len(led.of("action")) == len(log)
    cards = {d.rule: d for d in Detectors(led).hr()}
    assert cards["HRA-05"].extra["employee"] == "Ержан" and cards["HRA-05"].amount == 15000 and cards["HRA-05"].category == "suspicious"
    assert "07.03" in cards["HRA-06"].problem and "06.03" not in cards["HRA-06"].problem, "a night shift may end on the next day"
