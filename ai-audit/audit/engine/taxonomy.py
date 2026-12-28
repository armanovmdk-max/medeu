"""Shared vocabulary: record kinds, categories, document types, sources."""

from __future__ import annotations

import re

KINDS = {
    "sale": "Продажа / выручка", "refund": "Возврат", "void": "Отмена", "discount": "Скидка",
    "purchase": "Закупка (накладная)", "receipt": "Поступление на склад", "writeoff": "Списание",
    "transfer": "Перемещение", "stock_book": "Остаток по учёту", "stock_fact": "Остаток фактический", "stock_diff": "Отклонение по инвентаризации",
    "expense": "Расход", "payroll": "Зарплата", "shift": "Смена",
    "cash_open": "Касса: остаток на начало", "cash_close": "Касса: остаток на конец", "cash_in": "Касса: приход",
    "cash_out": "Касса: расход", "cash_deposit": "Инкассация", "bank_in": "Банк: поступление",
    "bank_out": "Банк: списание", "receivable": "Дебиторская задолженность", "payable": "Кредиторская задолженность",
    "acc_debit": "Счёт учёта: оборот по дебету", "acc_credit": "Счёт учёта: оборот по кредиту", "acc_end": "Счёт учёта: сальдо на конец",
    "action": "Действие в программе", "recipe": "Техкарта: норма", "visits": "Количество гостей", "total": "Итог в документе", "note": "Заметка",
}
# kinds that make no sense without an amount of money
MONEY_KINDS = {"sale", "refund", "void", "discount", "purchase", "writeoff", "expense", "payroll", "cash_open",
               "cash_close", "cash_in", "cash_out", "cash_deposit", "bank_in", "bank_out", "receivable", "payable",
               "acc_debit", "acc_credit", "acc_end", "total"}
UNDATED_KINDS = {"recipe", "note"}
# actions in a cash program that change money after the order was made
RISKY_ACTIONS = re.compile(r"отмен|удал|сторн|возврат|скидк|пречек|без (оплат|продаж|чек)|открыт\w* (денежн\w* )?ящик|(изменен|корректир)\w* (цен|сумм|заказ|чек)|обнул|перенос\w* (блюд|заказ|позиц)"
                           r"|cancel|delet|remov|storno|refund|return|discount|without|changeprice", re.I)

EXPENSE_CATEGORIES = {
    "rent": "Аренда", "electricity": "Электроэнергия", "water": "Вода", "gas": "Газ / отопление",
    "utilities": "Коммунальные (общие)", "salary": "Зарплата", "purchases": "Закупки", "repair": "Ремонт",
    "maintenance": "Обслуживание", "taxes": "Налоги", "marketing": "Реклама", "bank_fees": "Банк и эквайринг",
    "transport": "Транспорт и доставка", "household": "Хозтовары", "communication": "Связь и интернет",
    "loan": "Кредиты и проценты", "owner": "Изъятия собственника", "other_out": "Прочие расходы",
    "unclassified_out": "Не классифицировано",
}
INCOME_CATEGORIES = {
    "visits": "Посещения", "rent_in": "Аренда", "services": "Услуги", "goods": "Продажа товаров",
    "kitchen": "Кухня", "bar": "Бар", "other_in": "Другие поступления", "unclassified_in": "Не классифицировано",
}
UTILITIES = ("electricity", "water", "gas", "utilities")
DEFAULT_FIXED = ("rent", "salary", "communication", "maintenance", "loan", "taxes")
# below the operating line: shown in cash flow, not in profit
NON_OPERATING = ("owner",)

DOC_TYPES = {
    "sales": "Продажи", "refunds": "Возвраты", "voids": "Отмены", "discounts": "Скидки", "purchases": "Накладные / закупки",
    "receipts": "Поступления на склад", "writeoffs": "Списания", "transfers": "Перемещения", "stock": "Остатки / инвентаризация",
    "expenses": "Расходы", "payroll": "Зарплата", "shifts": "Смены", "cash": "Кассовый отчёт", "bank": "Банковская выписка",
    "debts": "Задолженности", "osv": "Оборотно-сальдовая ведомость", "actions": "Журнал действий сотрудников", "recipes": "Техкарты", "journal": "Журнал ручного учёта", "mixed": "Смешанный документ",
    "unknown": "Не определён",
}
JOURNAL_KINDS = {
    "cash": "Кассовый журнал", "expenses": "Журнал расходов", "purchases": "Журнал закупок", "sales": "Журнал продаж",
    "payroll": "Журнал сотрудников", "debts": "Журнал долгов", "stock": "Журнал складского учёта",
    "purchase_note": "Рукописные накладные", "shifts": "Журнал смен", "mixed": "Смешанный / другой журнал",
}
SOURCES = {
    "iiko": "iikoChain", "pos": "Касса / ККМ", "1c": "1С", "bank": "Банк", "file": "Файл", "paper": "Бумажный журнал",
}
PAYMENTS = {"cash": "Наличные", "card": "Карта", "transfer": "Перевод"}
BUSINESS_KINDS = {
    "restaurant": "Ресторан", "cafe": "Кафе", "banya": "Баня", "shop": "Магазин", "trade": "Торговая компания",
    "production": "Производство", "service": "Сервисная компания", "other": "Другой бизнес",
}
FLAGS = {
    "illegible": "неразборчиво", "date_inferred": "дата выведена", "no_date": "нет даты", "no_amount": "нет суммы",
    "low_conf": "низкая уверенность", "no_category": "категория не определена", "amount_mismatch": "сумма не совпадает с исходным текстом",
    "bad_date": "дата не распознана", "not_in_total": "не входит в итог", "edited": "исправлено вручную",
    "future_date": "дата в будущем", "bad_number": "число не распознано", "period_sum": "сумма за период целиком", "out_of_period": "вне периода журнала",
}
RECORD_STATUSES = {"recognized": "Распознано", "review": "Ожидает проверки", "confirmed": "Подтверждено",
                   "rejected": "Отклонено"}

# Only unambiguous words. Anything else stays unclassified: categories are not guessed.
EXPENSE_WORDS = {
    "rent": ("аренд",), "electricity": ("электр", "свет ", "за свет"), "water": ("вода ", "водоснаб", "водоканал", "за воду"),
    "gas": ("газ ", "за газ", "отоплен", "теплоснаб", "дрова", "уголь"), "utilities": ("коммунал", "ком. услуг", "ксқ", "кск", "оси "),
    "salary": ("зарплат", "з/п", "зп ", "аванс сотр", "оклад", "премия", "жалақы"), "repair": ("ремонт",),
    "maintenance": ("обслуживан", "техобслуж", "заправка картридж"), "taxes": ("налог", "ндс", "кпн", "ипн", "соц. отч", "осмс", "опв"),
    "marketing": ("реклам", "таргет", "маркетинг", "инстаграм", "instagram", "2гис"),
    "bank_fees": ("эквайр", "комиссия банка", "банковск", "рко"), "transport": ("такси", "доставк", "гсм", "бензин", "транспорт"),
    "household": ("хозтовар", "моющ", "салфет", "бытов"), "communication": ("интернет", "связь", "телефон"),
    "loan": ("кредит", "займ", "процент"), "owner": ("собственник", "учредител", "дивиденд", "хозяину", "изъят"),
    "purchases": ("закуп", "продукты", "поставщик", "товар"),
}


def classify_expense(*texts: str | None) -> str | None:
    s = " " + " ".join(t for t in texts if t).lower().replace("ё", "е") + " "
    hits = [cat for cat, words in EXPENSE_WORDS.items() if any(w in s for w in words)]
    return hits[0] if len(hits) == 1 else None


# standard charts of accounts: four digits in Kazakhstan, two in Russia
_ROLES = (
    ("salary", ("3350",), ("70",)), ("receivable", ("12", "17"), ("62", "76")), ("payable", ("33", "35", "41"), ("60",)), ("stock", ("13",), ("10", "41", "43")),
    ("cash", ("1010", "1020"), ("50",)), ("bank", ("1030", "1040", "1050", "1060"), ("51", "52")),
    ("revenue", ("6010",), ("90.01",)), ("cost", ("70",), ("90.02",)), ("expense", ("71", "72", "73", "74"), ("26", "44", "91.02")),
)


def account_role(code: str | None) -> str | None:
    """What an account of the accounting plan holds. Unknown accounts stay unknown."""
    base = (code or "").strip()
    kz = len(base.split(".")[0]) == 4
    for role, k, r in _ROLES:
        if any(base.startswith(x) for x in (k if kz else r)):
            return role
    return None


def label(kind: str) -> str:
    return KINDS.get(kind, kind)
