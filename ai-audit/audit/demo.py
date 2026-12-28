"""DEMO data: an invented cafe with planted problems.

Everything created here carries the word DEMO: business, documents, exports and
reports. The files go through the same pipeline as real ones. The generator is
seeded, so the planted amounts are known and are used by the tests.
"""

from __future__ import annotations

import csv
import io
import random
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import openpyxl
from PIL import Image, ImageDraw, ImageFont

START, END = date(2026, 9, 1), date(2026, 11, 30)
NAME = "DEMO · Кафе «Пример»"
WAITERS = ["Официант Первый", "Официант Второй", "Официант Третий", "Официант Четвёртый"]
KITCHEN = ["Повар Первый", "Повар Второй"]
# dish: price, base quantity a day, recipe {ingredient: kg}
MENU: dict[str, tuple[int, float, dict[str, float]]] = {
    "Плов": (2400, 14, {"Рис": 0.12, "Говядина": 0.13, "Морковь": 0.08, "Масло растительное": 0.03}),
    "Бифштекс": (3200, 8, {"Говядина": 0.22, "Масло растительное": 0.02}),
    "Лагман": (2100, 11, {"Мука": 0.12, "Говядина": 0.1, "Морковь": 0.05}),
    "Салат с сыром": (1700, 9, {"Сыр": 0.09, "Томаты": 0.12}),
    "Пицца": (2600, 7, {"Мука": 0.18, "Сыр": 0.16, "Томаты": 0.1}),
    "Стейк премиум": (4200, 3, {"Говядина": 0.5, "Масло растительное": 0.02}),
}
GOODS = {"Вода 0,5 л": (400, 18, 160), "Сок 1 л": (1200, 6, 640)}
PRICES = {"Рис": 620, "Говядина": 3600, "Морковь": 220, "Масло растительное": 950, "Мука": 280, "Сыр": 3900, "Томаты": 700}
SUPPLIERS = {"Рис": "ТОО DEMO Бакалея", "Мука": "ТОО DEMO Бакалея", "Масло растительное": "ТОО DEMO Бакалея", "Говядина": "ИП DEMO Мясной двор", "Морковь": "ИП DEMO Овощи", "Томаты": "ИП DEMO Овощи",
             "Сыр": "ТОО DEMO Молоко", "Вода 0,5 л": "ТОО DEMO Напитки", "Сок 1 л": "ТОО DEMO Напитки"}
WEEKDAY = (0.62, 0.8, 0.9, 1.0, 1.35, 1.5, 1.2)


def days() -> list[date]:
    return [START + timedelta(days=i) for i in range((END - START).days + 1)]


def _xlsx(title: str, head: list[str], rows: list[list[Any]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([f"DEMO · {title}"])
    ws.append([])
    ws.append(head)
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _csv(title: str, head: list[str], rows: list[list[Any]]) -> bytes:
    b = io.StringIO()
    w = csv.writer(b, delimiter=";")
    w.writerows([[f"DEMO · {title}"], head, *rows])
    return b.getvalue().encode("cp1251")


def build(seed: int = 7) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Files and the list of planted facts."""
    rnd = random.Random(seed)
    sales, day_total, cash_total, use = [], defaultdict(int), defaultdict(int), defaultdict(float)
    sold_goods: dict[str, int] = defaultdict(int)
    need: dict[tuple[str, int], float] = defaultdict(float)
    receipt = 1000
    by_waiter: dict[tuple[date, str], int] = defaultdict(int)
    for d in days():
        k = WEEKDAY[d.weekday()] * rnd.uniform(0.9, 1.1)
        for item, (price, base) in [(i, v[:2]) for i, v in MENU.items()] + [(i, v[:2]) for i, v in GOODS.items()]:
            left = round(base * k * rnd.uniform(0.85, 1.15))
            for w in rnd.sample(WAITERS, 3):
                q = min(left, max(0, round(left / 2)))
                left -= q
                if not q:
                    continue
                receipt += 1
                pay = "Наличные" if rnd.random() < 0.4 else "Карта"
                sales.append([d.strftime("%d.%m.%Y"), str(receipt), f"{rnd.randint(11, 22)}:{rnd.randint(10, 59)}", item, q, price, q * price, w, pay])
                day_total[d] += q * price
                by_waiter[(d, w)] += q * price
                if pay == "Наличные":
                    cash_total[d] += q * price
                week = (d - START).days // 7
                if item in GOODS:
                    sold_goods[item] += q
                    need[(item, week)] += q
                else:
                    for ing, n in MENU[item][2].items():
                        use[ing] += q * n
                        need[(ing, week)] += q * n
    facts: dict[str, Any] = {}

    # refunds: one waiter stands out
    refunds = []
    for i, d in enumerate(days()):
        if i % 11 == 5:
            refunds.append([d.strftime("%d.%m.%Y"), str(1100 + i), "Плов", 1, 2400, "Официант Первый", "гость передумал"])
        if i % 5 == 2:
            refunds.append([d.strftime("%d.%m.%Y"), str(1300 + i), "Стейк премиум", 1, 4200, "Официант Третий", "возврат"])
    voids = [[date(2026, 10, 17).strftime("%d.%m.%Y"), str(2400 + i), "Бифштекс", 1, 3200, "Официант Третий", ""] for i in range(6)]
    voids += [[d.strftime("%d.%m.%Y"), str(2500 + i), "Лагман", 1, 2100, WAITERS[i % 4], "ошибка заказа"] for i, d in enumerate(days()[::13])]
    discounts = [[d.strftime("%d.%m.%Y"), str(3000 + i), WAITERS[i % 4], round(day_total[d] * 0.02)] for i, d in enumerate(days()[::3])]

    # purchases follow consumption; beef is consumed 12% above the norm and gets more expensive
    over = {"Говядина": 1.12}
    opening = {i: round(max(v for (x, _), v in need.items() if x == i) * 1.1, 1) for i in list(PRICES) + list(GOODS)}
    stock, bought, purchases, receipts, writeoffs = dict(opening), defaultdict(float), [], [], []
    no = 500
    for week in range(13):
        d = START + timedelta(days=week * 7)
        per_sup: dict[str, list] = defaultdict(list)
        for item in opening:
            p = PRICES.get(item) or GOODS[item][2]
            if item == "Говядина" and d >= date(2026, 10, 12):
                p = round(p * 1.18)
            q = round(need[(item, week)] * over.get(item, 1.0), 1) if item in PRICES else round(need[(item, week)])
            sup = SUPPLIERS[item]
            if item == "Сыр" and week % 3 == 1:
                sup, p = "ИП DEMO Сырная лавка", 3300
            per_sup[sup].append((item, "кг" if item in PRICES and "Масло" not in item else "л" if "Масло" in item else "шт", q, p))
            stock[item] += q - need[(item, week)] * over.get(item, 1.0)
            bought[item] += q
        for sup, lines in per_sup.items():
            no += 1
            for item, u, q, p in lines:
                purchases.append([d.strftime("%d.%m.%Y"), f"Н-{no}", sup, item, u, q, p, round(q * p)])
                got = q
                if week == 6 and item == "Томаты":
                    got = round(q - 4, 1)
                    facts["short_receipt"] = 4 * p
                    stock[item] -= 4
                receipts.append([d.strftime("%d.%m.%Y"), f"Н-{no}", sup, item, u, got])
        if week % 2 == 0:
            w = round(need[("Томаты", week)] * 0.12, 1)
            writeoffs.append([(d + timedelta(days=5)).strftime("%d.%m.%Y"), f"С-{101 + week // 2 + (week > 6)}", "Томаты", "кг", w, round(w * 700), "порча"])
            stock["Томаты"] -= w
            bought["Томаты"] -= w
    dup = [r for r in purchases if r[2] == "ТОО DEMO Молоко" and r[0] == "15.09.2026"]
    for r in dup:
        purchases.append(["22.09.2026", *r[1:]])
    facts["duplicate_invoice"] = sum(r[7] for r in dup)
    bad = next(r for r in purchases if r[3] == "Рис" and r[0] == "06.10.2026")
    bad[7] += 5000
    facts["line_error"] = 5000

    # inventory: book balance by documents and recipes, fact after losses
    inv0, inv1 = [], []
    lost = {"Вода 0,5 л": 48, "Сыр": 6.5}
    for item in opening:
        u = "шт" if item in GOODS else "л" if "Масло" in item else "кг"
        used = use.get(item, sold_goods.get(item, 0))
        book = round(opening[item] + bought[item] - used, 1)
        fact = round(stock[item] - lost.get(item, 0), 1)
        p = PRICES.get(item) or GOODS[item][2]
        inv0.append([item, u, opening[item], opening[item], p])
        inv1.append([item, u, book, max(0, fact), p])
        if book < 0:
            raise AssertionError(item)
    facts["shortage"] = round(sum((r[2] - r[3]) * r[4] for r in inv1 if r[2] > r[3]))
    for r in dup:  # the repeated invoice never reached the warehouse
        assert r[3] == "Сыр"

    shifts, pay = [], []
    for d in days():
        for w in WAITERS[: 3 if d.weekday() < 5 else 4] + KITCHEN:
            shifts.append([d.strftime("%d.%m.%Y"), w, 10])
    count = defaultdict(int)
    for s in shifts:
        count[(s[1], s[0][3:5])] += 1
    for mon in ("09", "10", "11"):
        last = {"09": "30", "10": "31", "11": "30"}[mon]
        for w in WAITERS + KITCHEN:
            pay.append([f"{last}.{mon}.2026", w, "зарплата", count[(w, mon)] * (6500 if w in WAITERS else 9500)])
    pay.append(["31.10.2026", "Официант Второй", "зарплата", count[("Официант Второй", "10")] * 6500])
    facts["double_pay"] = pay[-1][3]
    pay.append(["30.11.2026", "Разнорабочий Без Смен", "зарплата", 120000])
    facts["ghost_pay"] = 120000

    exp = []
    for mon, power in (("09", 98000), ("10", 104000), ("11", 171000)):
        exp += [[f"03.{mon}.2026", "Аренда", "аренда помещения", "ТОО DEMO Арендодатель", 450000], [f"20.{mon}.2026", "Электроэнергия", "счёт за месяц", "DEMO Энергосбыт", power],
                [f"20.{mon}.2026", "Вода", "счёт за месяц", "DEMO Водоканал", 21000], [f"05.{mon}.2026", "Интернет и связь", "абонплата", "DEMO Телеком", 12000],
                [f"25.{mon}.2026", "Налоги", "налог", "", 185000], [f"10.{mon}.2026", "Реклама", "продвижение", "DEMO Реклама", 60000]]
    exp += [["14.10.2026", "Ремонт", "ремонт холодильника", "DEMO Мастер", 78000], ["14.10.2026", "Ремонт", "ремонт холодильника", "DEMO Мастер", 78000]]
    facts["double_expense"] = 78000
    facts["power_growth"] = 171000 - (98000 + 104000) / 2

    cash, bal = [], 50000
    for d in days():
        spent = 3000 + rnd.randint(0, 20) * 100
        dep = cash_total[d] - spent if cash_total[d] > spent else 0
        end = bal + cash_total[d] - spent - dep
        if d == date(2026, 10, 9):
            end -= 24000
            facts["cash_short"] = 24000
        cash.append([d.strftime("%d.%m.%Y"), bal, cash_total[d], spent, dep, end])
        bal = 50000 if d == date(2026, 10, 9) else end
    bank = []
    for d in days():
        card = day_total[d] - cash_total[d]
        got = round(card * 0.985)
        if date(2026, 10, 20) <= d <= date(2026, 10, 23):
            facts["bank_gap"] = facts.get("bank_gap", 0) + got
            continue
        bank.append([d.strftime("%d.%m.%Y"), "Эквайринг", "", got, "поступление по картам"])
    bank += [[e[0], e[3] or "Бюджет", e[4], "", e[2]] for e in exp if e[1] != "Ремонт"]
    books = [[d.strftime("%d.%m.%Y"), day_total[d] if d.month != 11 else round(day_total[d] * 0.9)] for d in days()]

    # paper journal of daily revenue: on four days the notebook shows more than the cash system
    more = {date(2026, 9, 12): 38000, date(2026, 9, 19): 26500, date(2026, 9, 26): 41000, date(2026, 9, 27): 17500}
    notebook = [(d, day_total[d] + more.get(d, 0)) for d in days()[:30]]
    facts["unrecorded"] = sum(more.values())

    files = [
        ("DEMO iiko продажи сентябрь-ноябрь.xlsx", "sales", "iiko", _xlsx("Отчёт о продажах", ["Дата", "Номер чека", "Время", "Блюдо", "Кол-во", "Цена", "Сумма", "Официант", "Тип оплаты"], sales)),
        ("DEMO iiko возвраты.xlsx", "refunds", "iiko", _xlsx("Возвраты", ["Дата", "Номер чека", "Блюдо", "Кол-во", "Сумма", "Официант", "Причина"], refunds)),
        ("DEMO iiko отмены.xlsx", "voids", "iiko", _xlsx("Отменённые позиции", ["Дата", "Номер чека", "Блюдо", "Кол-во", "Сумма", "Официант", "Причина"], voids)),
        ("DEMO iiko скидки.xlsx", "discounts", "iiko", _xlsx("Скидки", ["Дата", "Номер чека", "Официант", "Сумма"], discounts)),
        ("DEMO iiko техкарты.xlsx", "recipes", "iiko", _xlsx("Технологические карты", ["Блюдо", "Ингредиент", "Норма", "Ед. изм."], [[k, i, n, "л" if "Масло" in i else "кг"] for k, v in MENU.items() for i, n in v[2].items()])),
        ("DEMO 1С накладные поставщиков.xlsx", "purchases", "1c", _xlsx("Приходные накладные", ["Дата", "Номер накладной", "Поставщик", "Номенклатура", "Ед. изм.", "Количество", "Цена", "Сумма"], purchases)),
        ("DEMO iiko поступления на склад.xlsx", "receipts", "iiko", _xlsx("Поступления на склад", ["Дата", "Номер накладной", "Поставщик", "Номенклатура", "Ед. изм.", "Количество"], receipts)),
        ("DEMO iiko списания.xlsx", "writeoffs", "iiko", _xlsx("Акты списания", ["Дата", "Номер документа", "Номенклатура", "Ед. изм.", "Количество", "Сумма", "Причина"], writeoffs)),
        ("DEMO инвентаризация 31.08.2026.csv", "stock", "iiko", _csv("Инвентаризация на 31.08.2026", ["Номенклатура", "Ед. изм.", "Остаток учётный", "Остаток фактический", "Цена"], inv0)),
        ("DEMO инвентаризация 30.11.2026.csv", "stock", "iiko", _csv("Инвентаризация на 30.11.2026", ["Номенклатура", "Ед. изм.", "Остаток учётный", "Остаток фактический", "Цена"], inv1)),
        ("DEMO 1С расходы.xlsx", "expenses", "1c", _xlsx("Расходы", ["Дата", "Статья", "Комментарий", "Контрагент", "Сумма"], exp)),
        ("DEMO зарплатная ведомость.xlsx", "payroll", "1c", _xlsx("Зарплата", ["Дата", "Сотрудник", "Комментарий", "Сумма"], pay)),
        ("DEMO табель смен.xlsx", "shifts", "file", _xlsx("Табель смен", ["Дата", "Сотрудник", "Часы"], shifts)),
        ("DEMO кассовый отчёт.xlsx", "cash", "pos", _xlsx("Кассовый отчёт", ["Дата", "Остаток на начало", "Приход", "Расход", "Инкассация", "Остаток на конец"], cash)),
        ("DEMO банк выписка.csv", "bank", "bank", _csv("Банковская выписка", ["Дата", "Контрагент", "Дебет", "Кредит", "Назначение платежа"], bank)),
        ("DEMO 1С выручка по дням.xlsx", "sales", "1c", _xlsx("Реализация", ["Дата", "Сумма"], books)),
    ]
    out = [{"name": n, "doc_type": t, "source": s, "data": b} for n, t, s, b in files]
    for i in range(3):
        out.append({"name": f"DEMO журнал выручки стр. {i + 1}.jpg", "journal": True, "source": "paper", "data": _page_image(i + 1, notebook[i * 10:(i + 1) * 10]), "lines": notebook[i * 10:(i + 1) * 10]})
    return out, facts


def _page_image(number: int, lines: list[tuple[date, int]]) -> bytes:
    """A drawn notebook page. It is a picture, not real handwriting, and it says DEMO."""
    rnd = random.Random(number)
    fonts = Path(__file__).parent / "assets" / "fonts"
    im = Image.new("RGB", (1240, 1000), (247, 244, 233))
    g = ImageDraw.Draw(im)
    big, small = ImageFont.truetype(str(fonts / "DejaVuSans.ttf"), 34), ImageFont.truetype(str(fonts / "DejaVuSans.ttf"), 24)
    for y in range(150, 960, 62):
        g.line([(40, y), (1200, y)], fill=(170, 190, 215), width=2)
    g.line([(330, 100), (330, 960)], fill=(215, 150, 150), width=2)
    g.text((60, 30), f"Журнал выручки, стр. {number}", font=big, fill=(30, 45, 110))
    g.text((900, 40), "DEMO", font=big, fill=(190, 40, 40))
    y = 166
    for d, v in lines:
        x = rnd.randint(-4, 6)
        g.text((60 + x, y), f"{d:%d.%m.%Y}", font=big, fill=(30, 45, 110))
        g.text((370 + x, y), "выручка за день", font=small, fill=(30, 45, 110))
        g.text((800 + x, y), f"{v:,}".replace(",", " "), font=big, fill=(30, 45, 110))
        y += 62
    g.text((370, y), "Итого", font=big, fill=(30, 45, 110))
    g.text((800, y), f"{sum(v for _, v in lines):,}".replace(",", " "), font=big, fill=(30, 45, 110))
    b = io.BytesIO()
    im.rotate(rnd.uniform(-1.2, 1.2), fillcolor=(120, 105, 90), expand=True).save(b, "JPEG", quality=88)
    return b.getvalue()


def load(service: Any, user: str = "demo", with_manual_rows: bool = True) -> int:
    """Create the DEMO business and send its files through the usual pipeline."""
    from audit.db.models import Business, Journal, Record
    from audit.db.session import session_scope
    from audit.documents.service import register

    files, facts = build()
    with session_scope() as db:
        b = Business(name=NAME, kind="cafe", demo=True, profile={"about": "Вымышленное кафе с намеренно заложенными ошибками. Все данные DEMO.", "demo_facts": facts})
        db.add(b)
        db.flush()
        biz = b.id
        j = Journal(business_id=biz, title="DEMO журнал выручки", kind="sales", year_hint=2026, hint="дата, выручка за день; внизу страницы итог", period_from=date(2026, 9, 1), period_to=date(2026, 9, 30))
        db.add(j)
        db.flush()
        jid = j.id
    for f in files:
        paper = f.get("journal")
        doc = register(biz, io.BytesIO(f["data"]), f["name"], user=user, journal_id=jid if paper else None, source=f["source"], doc_type=f.get("doc_type"), demo=True,
                       meta={"demo_note": "Строки этой страницы введены генератором DEMO, а не распознаны Claude."} if paper and with_manual_rows else None)
        if paper and with_manual_rows:
            with session_scope() as db:
                rows = [*f["lines"], (None, sum(v for _, v in f["lines"]))]
                db.add_all([Record(business_id=biz, document_id=doc, row=i + 1, source="paper", kind="sale" if d else "total", total_scope=None if d else "sale", date=d, date_raw=f"{d:%d.%m.%Y}" if d else "",
                                   amount=v, amount_raw=str(v), text="выручка за день" if d else "Итого", category="unclassified_in" if d else None, status="confirmed", manual=True,
                                   confidence=1.0, flags=[]) for i, (d, v) in enumerate(rows)])
        service.submit(doc)
    return biz
