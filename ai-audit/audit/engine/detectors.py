"""Deterministic search for deviations. No language model is involved here.

Every draft carries `terms`: a machine-readable formula
    amount = Σ sign × factor × Σ field(records)
that the quality controller recomputes from the database independently.

Categories
* confirmed_loss: the loss itself is documented (write-off act, inventory list);
* deviation: numbers do not agree, the reason is unknown;
* suspicious: unusual operation that needs a check. It is never an accusation.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Any

from audit.documents import paper
from audit.engine import taxonomy as tx
from audit.engine.ledger import COST_PRIORITY, D0, Ledger, Row, by_month, month_key, month_name, total
from audit.engine.values import base_unit, norm_doc, norm_name, parse_date, plural

THRESHOLDS: dict[str, tuple[float, str]] = {
    "cash_tolerance": (100, "Допустимое расхождение кассы за день, в валюте"),
    "refund_share_pct": (3, "Возвраты, % от выручки"),
    "discount_share_pct": (10, "Скидки, % от выручки"),
    "employee_ratio": (2.5, "Во сколько раз показатель сотрудника выше среднего по остальным"),
    "voids_per_day": (4, "Отмен у одного сотрудника за день"),
    "price_growth_pct": (10, "Рост закупочной цены, %"),
    "overuse_pct": (5, "Перерасход продуктов против норм, %"),
    "writeoff_share_pct": (3, "Списания, % от закупок"),
    "payroll_share_pct": (35, "Зарплата, % от выручки"),
    "foodcost_pct": (35, "Себестоимость блюда, % от цены"),
    "stock_days": (30, "Запас товара, дней продаж"),
    "source_diff_pct": (1, "Допустимое отличие источников, %"),
    "debt_days": (30, "Возраст долга, дней"),
    "low_day_ratio": (0.5, "Слабый день: доля от обычной выручки этого дня недели"),
    "cost_growth_pct": (20, "Рост статьи расходов, %"),
    "acquiring_pct": (3, "Комиссия эквайринга, %"),
}


@dataclass
class Draft:
    rule: str
    category: str
    title: str
    problem: str
    formula: str
    amount: Decimal | None = None
    date: date | None = None
    terms: list[dict[str, Any]] = field(default_factory=list)
    records: list[int] = field(default_factory=list)
    risk: str = "mid"
    confidence: float = 0.7
    alternatives: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    details: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


def m(v: Decimal | float | int | None) -> str:
    if v is None:
        return "нет данных"
    v = Decimal(str(v))
    s = f"{v:,.2f}".replace(",", " ")
    return s[:-3] if s.endswith(".00") else s.replace(".", ",")


def term(label: str, rows: list[Row], sign: int = 1, fld: str = "amount", factor: Decimal | int = 1) -> dict[str, Any]:
    return {"label": label, "records": [r.id for r in rows], "sign": sign, "field": fld, "factor": str(factor)}


def ids(*groups: list[Row], limit: int = 500) -> list[int]:
    return list(dict.fromkeys(r.id for g in groups for r in g))[:limit]


def by(rows: list[Row], key: Callable[[Row], Any]) -> dict[Any, list[Row]]:
    g: dict[Any, list[Row]] = defaultdict(list)
    for r in rows:
        g[key(r)].append(r)
    return g


def month_range(a: date, b: date) -> list[str]:
    """2025-01, 2025-02, … for a period."""
    out, d = [], a.replace(day=1)
    while d <= b:
        out.append(month_key(d))
        d = (d + timedelta(days=32)).replace(day=1)
    return out


class Detectors:
    def __init__(self, led: Ledger, on_progress: Callable[[str, int], None] | None = None):
        self.led = led
        self._t = {k: Decimal(str((led.profile.get("thresholds") or {}).get(k, v[0]))) for k, v in THRESHOLDS.items()}
        self.limits: list[str] = []  # what could not be checked and why
        self.seen: set[int] = set()
        self.repeated: set[int] = set()  # rows of invoices that were entered twice
        self._progress = on_progress or (lambda step, n: None)

    def t(self, k: str) -> Decimal:
        return self._t[k]

    def use(self, step: str, *groups: list[Row]) -> None:
        for g in groups:
            self.seen.update(r.id for r in g)
        self._progress(step, len(self.seen))

    def skip(self, why: str) -> list[Draft]:
        self.limits.append(why)
        return []

    # ------------------------------------------------------------------ cash
    def cash(self) -> list[Draft]:
        return self._cash_days() + self._refunds() + self._voids() + self._discounts()

    def _cash_days(self) -> list[Draft]:
        rows = self.led.of("cash_open", "cash_close", "cash_in", "cash_out", "cash_deposit")
        self.use("Сверка кассы по дням", rows)
        if not any(r.kind == "cash_close" for r in rows):
            return self.skip("Касса: нет остатков на конец дня, баланс кассы проверить нельзя.")
        out: list[Draft] = []
        g = by([r for r in rows if r.date and r.amount is not None], lambda r: (r.source, r.branch, r.date))
        sales = by([r for r in self.led.of("sale") if r.payment == "cash" and r.date and r.amount is not None],
                   lambda r: (r.source, r.branch, r.date))
        exp = by([r for r in self.led.of("expense", "payroll", "purchase") if r.payment == "cash" and r.date and r.amount is not None],
                 lambda r: (r.source, r.branch, r.date))
        chain: dict[tuple, list[tuple[date, list[Row], list[Row]]]] = defaultdict(list)
        for (src, br, d), rs in sorted(g.items(), key=lambda kv: (kv[0][0], str(kv[0][1]), kv[0][2])):
            k = by(rs, lambda r: r.kind)
            op, cl = k.get("cash_open", []), k.get("cash_close", [])
            chain[(src, br)].append((d, op, cl))
            if not op or not cl:
                continue
            inc = k.get("cash_in") or sales.get((src, br, d), [])
            outg = k.get("cash_out") or exp.get((src, br, d), [])
            dep = k.get("cash_deposit", [])
            expected = total(op) + (total(inc) or D0) - (total(outg) or D0) - (total(dep) or D0)
            diff = expected - total(cl)
            if abs(diff) <= self.t("cash_tolerance"):
                continue
            short = diff > 0
            out.append(Draft(
                "CSH-01", "deviation", f"{'Недостача' if short else 'Излишек'} кассы {d:%d.%m.%Y}",
                f"По записям в кассе должно быть {m(expected)}, фактически записано {m(total(cl))}.",
                f"{m(total(op))} + {m(total(inc) or 0)} − {m(total(outg) or 0)} − {m(total(dep) or 0)} − {m(total(cl))} = {m(diff)}",
                abs(diff), d,
                [term("остаток на начало", op), term("приход", inc), term("расход", outg, -1), term("инкассация", dep, -1),
                 term("остаток на конец", cl, -1)],
                ids(op, inc, outg, dep, cl), "high" if short else "mid", 0.85,
                ["расход из кассы не записан в журнал", "ошибка пересчёта наличных", "размен или предоплата, не отражённые в отчёте"],
                ["Сверить Z-отчёт и акт пересчёта за эту дату", "Проверить расходные ордера и чеки за день"],
                extra={"short": short}))
        for days in chain.values():
            for (d1, _, cl), (d2, op, _) in zip(days, days[1:], strict=False):
                if cl and op and (d2 - d1).days <= 3 and abs(diff := total(cl) - total(op)) > self.t("cash_tolerance"):
                    out.append(Draft(
                        "CSH-02", "deviation", f"Остаток кассы не перешёл с {d1:%d.%m} на {d2:%d.%m.%Y}",
                        f"На конец {d1:%d.%m.%Y} записано {m(total(cl))}, на начало {d2:%d.%m.%Y} — {m(total(op))}.",
                        f"{m(total(cl))} − {m(total(op))} = {m(diff)}", abs(diff), d2,
                        [term("остаток на конец", cl), term("остаток на начало", op, -1)], ids(cl, op),
                        "high" if diff > 0 else "mid", 0.85, ["инкассация или выплата после закрытия смены"],
                        ["Выяснить, что происходило с наличными между сменами"], extra={"short": diff > 0}))
        return out

    def _by_employee(self, rows: list[Row]) -> tuple[dict[str, list[Row]], dict[str, str]]:
        g, names = defaultdict(list), {}
        for r in rows:
            if r.employee:
                k = norm_name(r.employee)
                g[k].append(r)
                names.setdefault(k, r.employee)
        return g, names

    def _employee_outliers(self, rule: str, rows: list[Row], what: str, min_count: int, alternatives: list[str],
                           checks: list[str]) -> list[Draft]:
        g, names = self._by_employee(rows)
        sales, _ = self._by_employee(self.led.primary("sale"))
        out = []
        if len(sales) < 3:
            return out
        for k, rs in g.items():
            own = total(sales.get(k, []))
            rest_sales = sum((total(v) or D0 for e, v in sales.items() if e != k), D0)
            rest = sum((total(v) or D0 for e, v in g.items() if e != k), D0)
            amt = total(rs)
            if len(rs) < min_count or not own or not rest_sales or amt is None:
                continue
            share, avg = amt / own, rest / rest_sales
            if share > Decimal("0.02") and share > avg * self.t("employee_ratio"):
                times = f"в {share / avg:.1f} раза больше" if avg else "у остальных таких операций нет"
                out.append(Draft(
                    rule, "suspicious", f"Необычно много операций «{what}»: {names[k]}",
                    f"{what.capitalize()} составляют {share * 100:.1f}% от продаж сотрудника, у остальных в среднем {avg * 100:.1f}% ({times}). "
                    f"Операций: {len(rs)}.",
                    f"{m(amt)} ÷ {m(own)} × 100% = {share * 100:.1f}%; остальные {m(rest)} ÷ {m(rest_sales)} = {avg * 100:.1f}%",
                    amt, max((r.date for r in rs if r.date), default=None), [term(what, rs)], ids(rs), "high", 0.6,
                    alternatives, checks, extra={"employee": names[k], "signal": what}))
        return out

    def _refunds(self) -> list[Draft]:
        rs, sales = self.led.primary("refund"), self.led.primary("sale")
        self.use("Проверка возвратов", rs, sales)
        if not rs:
            return self.skip("Возвраты: в источниках нет данных о возвратах.")
        out, s, r = [], total(sales), total(rs)
        if s and r / s * 100 > self.t("refund_share_pct"):
            out.append(Draft(
                "CSH-03", "suspicious", f"Возвраты {r / s * 100:.1f}% от выручки",
                f"За период возвращено {m(r)} при продажах {m(s)}. Порог — {self.t('refund_share_pct')}%.",
                f"{m(r)} ÷ {m(s)} × 100% = {r / s * 100:.1f}%", r, None, [term("возвраты", rs)], ids(rs), "mid", 0.7,
                ["проблемы с качеством или ошибки заказа"], ["Сопоставить возвраты с заявлениями гостей и видеозаписью"]))
        out += self._employee_outliers("CSH-04", rs, "возвраты", 3, ["сотрудник оформляет возвраты за всю смену", "новый сотрудник ошибается при вводе"],
                                       ["Проверить чеки возврата и подписи гостей", "Сравнить время возвратов с записью камер"])
        numbered = [x for x in rs if norm_doc(x.doc_number)]
        known = {norm_doc(x.doc_number) for x in sales if x.doc_number}
        orphan = [x for x in numbered if norm_doc(x.doc_number) not in known]
        if known and numbered and len(orphan) < len(numbered) * 0.5 and orphan:
            out.append(Draft(
                "CSH-05", "suspicious", f"Возвраты без исходной продажи: {len(orphan)}",
                "Для этих возвратов в данных нет чека продажи с тем же номером.", f"Σ возвратов без чека = {m(total(orphan))}", total(orphan),
                orphan[0].date, [term("возвраты без чека", orphan)], ids(orphan), "high", 0.6,
                ["продажа была до начала проверяемого периода", "номер чека введён с ошибкой"], ["Найти исходные чеки"]))
        return out

    def _voids(self) -> list[Draft]:
        vs = self.led.primary("void")
        self.use("Проверка отмен", vs)
        if not vs:
            return self.skip("Отмены: в источниках нет данных об отменах.")
        out = []
        for (e, d), rs in by([v for v in vs if v.employee], lambda r: (norm_name(r.employee), r.date)).items():
            if len(rs) >= self.t("voids_per_day"):
                out.append(Draft(
                    "CSH-06", "suspicious", f"Повторяющиеся отмены {d:%d.%m.%Y}: {rs[0].employee}",
                    f"За один день: {plural(len(rs), 'отмена', 'отмены', 'отмен')} на {m(total(rs))}.", f"Σ {len(rs)} отмен = {m(total(rs))}", total(rs), d,
                    [term("отмены", rs)], ids(rs), "high", 0.6, ["сбой кассы или ошибки ввода", "отмены выполняет старший смены за всех"],
                    ["Проверить причины отмен в журнале кассы", "Сверить отменённые позиции со списаниями кухни"],
                    extra={"employee": rs[0].employee, "signal": "отмены", "key": e}))
        return out + self._employee_outliers("CSH-07", vs, "отмены", 4, ["отмены оформляет один ответственный"], ["Проверить право на отмену и причины"])

    def _discounts(self) -> list[Draft]:
        ds, sales = self.led.primary("discount"), self.led.primary("sale")
        self.use("Проверка скидок", ds)
        if not ds:
            return self.skip("Скидки: в источниках нет данных о скидках.")
        out, s, d = [], total(sales), total(ds)
        if s and d / s * 100 > self.t("discount_share_pct"):
            out.append(Draft("CSH-08", "suspicious", f"Скидки {d / s * 100:.1f}% от выручки",
                             f"Предоставлено скидок на {m(d)}. Порог — {self.t('discount_share_pct')}%.", f"{m(d)} ÷ {m(s)} × 100% = {d / s * 100:.1f}%",
                             d, None, [term("скидки", ds)], ids(ds), "mid", 0.7, ["маркетинговая акция"], ["Сверить скидки с условиями акций"]))
        return out + self._employee_outliers("CSH-09", ds, "скидки", 3, ["сотрудник обслуживает постоянных гостей"],
                                             ["Проверить карты гостей и основания скидок"])

    # ----------------------------------------------------------------- stock
    def avg_price(self) -> dict[tuple[str, str | None], Decimal]:
        """Weighted purchase price per base unit."""
        acc: dict[tuple, list[Decimal]] = defaultdict(lambda: [D0, D0])
        for r in self.led.of("purchase"):
            if r.item and r.qty and r.qty > 0 and r.amount is not None:
                u, k = base_unit(r.unit)
                a = acc[(norm_name(r.item), u)]
                a[0] += r.amount
                a[1] += r.qty * k
        return {k: a / q for k, (a, q) in acc.items() if q}

    def stock(self) -> list[Draft]:
        return self._inventory() + self._movement() + self._writeoffs()

    def _inventory(self) -> list[Draft]:
        book, fact = self.led.of("stock_book"), self.led.of("stock_fact")
        self.use("Сверка инвентаризации", book, fact)
        out = []
        neg = [r for r in book if r.qty is not None and r.qty < 0]
        if neg:
            last = {norm_name(r.item): r for r in sorted(neg, key=lambda r: r.date or date.min)}  # one item may be negative for several months
            out.append(Draft("STK-05", "deviation", f"Отрицательные остатки по учёту: {len(last)}",
                             "Товар продан или списан без прихода: " + ", ".join((r.item or "?") + (f" ({r.date:%d.%m.%Y})" if r.date else "") for r in list(last.values())[:5]) + ".",
                             "остаток по учёту < 0", None, neg[0].date, [], ids(neg), "mid", 0.9, ["приход внесён позже расхода"],
                             ["Проверить непроведённые накладные"]))
        if not fact:
            if not self.led.of("stock_diff"):
                self.skip("Склад: нет инвентаризаций, складские расхождения проверить нельзя.")
            return out + self._differences([])
        prices = self.avg_price()
        groups: dict[tuple, list[tuple[Row, Row, Decimal, Decimal, Decimal, Decimal]]] = defaultdict(list)
        for f, b in self._counted(book, fact):
            (u, kb), (_, kf) = base_unit(b.unit), base_unit(f.unit)
            q = b.qty * kb - f.qty * kf
            p = b.price / kb if b.price else f.price / kf if f.price else b.amount / (b.qty * kb) if b.amount and b.qty > 0 else prices.get((norm_name(b.item), u))
            if q and p:
                groups[(f.document_id, f.date, f.branch, b.document_id)].append((b, f, q, p, kb, kf))
        for (doc, d, br, other), items in groups.items():
            lack = [i for i in items if i[2] > 0]
            extra = [i for i in items if i[2] < 0]
            if lack:
                amt = sum((i[2] * i[3] for i in lack), D0)
                lack.sort(key=lambda i: -(i[2] * i[3]))
                terms = [t for b, f, _, p, kb, kf in lack for t in (term(f"{b.item}: учёт", [b], 1, "qty", p * kb), term(f"{b.item}: факт", [f], -1, "qty", p * kf))]
                src = "" if doc == other else f" Остатки по учёту взяты из другого документа ({tx.SOURCES.get(lack[0][0].source, '')}, {lack[0][0].date:%d.%m.%Y})."
                out.append(Draft(
                    "STK-01", "confirmed_loss" if doc == other else "deviation", f"Недостача по инвентаризации{f' {d:%d.%m.%Y}' if d else ''}{f', {br}' if br else ''}",
                    f"Не хватает товара: {plural(len(lack), 'позиция', 'позиции', 'позиций')}. Больше всего: " + ", ".join(
                        f"{b.item} — {m(q)} {base_unit(b.unit)[0] or ''} на {m(q * p)}" for b, _, q, p, _, _ in lack[:4]) + "." + src,
                    f"Σ (остаток по учёту − факт) × цена = {m(amt)}", amt, d, terms, ids([i[0] for i in lack], [i[1] for i in lack]),
                    "high", 0.9 if doc == other else 0.75, ["ошибка пересчёта", "не проведены списания или перемещения", "пересорт: излишки других позиций на "
                                  + m(-sum((i[2] * i[3] for i in extra), D0)), *([] if doc == other else ["остатки сняты в разное время дня"])],
                    ["Пересчитать позиции с наибольшей недостачей", "Проверить непроведённые документы на дату инвентаризации"],
                    [{"товар": b.item, "учёт": float(b.qty * kb), "факт": float(f.qty * kf), "разница": float(q), "цена": float(p), "сумма": float(q * p)}
                     for b, f, q, p, kb, kf in lack[:50]]))
        return out + self._differences(groups)

    def _differences(self, known: Iterable[tuple]) -> list[Draft]:
        """An accounting program sends only the differences of an inventory, without both balances."""
        seen, out = {k[1] for k in known if k[1]}, []
        rows = [r for r in self.led.of("stock_diff") if r.date and not any(abs((r.date - d).days) <= 1 for d in seen)]
        for (_, d), rs in by(rows, lambda r: (r.document_id, r.date)).items():
            lack = sorted((r for r in rs if r.amount is not None and r.amount < 0), key=lambda r: r.amount)
            if not lack:
                continue
            amt, extra = -total(lack), total([r for r in rs if r.amount is not None and r.amount > 0]) or D0
            out.append(Draft("STK-01", "confirmed_loss", f"Недостача по инвентаризации {d:%d.%m.%Y}", f"Не хватает товара: {plural(len(lack), 'позиция', 'позиции', 'позиций')}. Больше всего: "
                             + ", ".join(f"{r.item} — {m(-(r.qty or D0))} {r.unit or ''} на {m(-r.amount)}".replace("  ", " ") for r in lack[:4]) + ".", f"Σ недостач = {m(amt)}", amt, d,
                             [term("недостача", lack, -1)], ids(lack), "high", 0.85, ["ошибка пересчёта", "не проведены списания или перемещения", f"пересорт: излишки других позиций на {m(extra)}"],
                             ["Пересчитать позиции с наибольшей недостачей", "Проверить непроведённые документы на дату инвентаризации"]))
        return out

    def _counted(self, book: list[Row], fact: list[Row]) -> list[tuple[Row, Row]]:
        """(counted, by the books) for every item of an inventory list. The books may be in the same document
        or in another one: balances of 1C or iiko on the same day."""
        near = by([b for b in book if b.item and b.qty is not None], lambda b: norm_name(b.item))
        out, alone = [], defaultdict(list)
        has_pair = {b.document_id for b in book}
        for f in fact:
            if not f.item or f.qty is None:
                continue
            unit = base_unit(f.unit)[0]
            same = [b for b in near.get(norm_name(f.item), []) if base_unit(b.unit)[0] == unit or None in (unit, base_unit(b.unit)[0])]
            own = [b for b in same if b.document_id == f.document_id and b.date == f.date and b.branch == f.branch]
            if own:
                out.append((f, own[-1]))
                continue
            if f.document_id in has_pair or not f.date:
                continue
            other = [b for b in same if b.date and b.document_id != f.document_id and (b.branch == f.branch or None in (b.branch, f.branch))]
            days = [b for b in other if abs((b.date - f.date).days) <= 1]
            if days:
                best = min(days, key=lambda b: (abs((b.date - f.date).days), COST_PRIORITY.index(b.source) if b.source in COST_PRIORITY else 99, -b.id))
                out.append((f, best))
            elif other:
                alone[f.date].append(min((b.date for b in other), key=lambda x: abs((x - f.date).days)))
        for d, ds in alone.items():
            self.skip(f"Склад: инвентаризация {d:%d.%m.%Y} не сверена с остатками по учёту, они есть только на {min(ds, key=lambda x: abs((x - d).days)):%d.%m.%Y}. Загрузите остатки на день инвентаризации.")
        return out

    def _flow(self) -> dict[tuple[str, str | None], dict[str, Any]]:
        """Movement of each item between its first and last physical count, in base units."""
        fl: dict[tuple, dict[str, Any]] = {}
        for k, rs in by([r for r in self.led.of("stock_fact") if r.item and r.qty is not None and r.date],
                        lambda r: (norm_name(r.item), base_unit(r.unit)[0])).items():
            ds = sorted({r.date for r in rs})
            if len(ds) < 2:
                continue
            fl[k] = {"d1": ds[0], "d2": ds[-1], "name": rs[0].item, "unit": k[1], "open": [r for r in rs if r.date == ds[0]],
                     "close": [r for r in rs if r.date == ds[-1]], "in": [], "off": [], "sold": []}
        by_name = {k[0]: v for k, v in fl.items()}
        have_receipts = bool(self.led.of("receipt"))
        for kind, slot in (("receipt" if have_receipts else "purchase", "in"), ("writeoff", "off"), ("sale", "sold")):
            for r in ({"receipt": self.led.of("receipt"), "sale": self.led.sold_items()}.get(kind) or self.led.primary(kind)):
                k = (norm_name(r.item), base_unit(r.unit)[0])
                f = fl.get(k) or (by_name.get(k[0]) if r.unit is None else None)
                if f and r.qty is not None and r.date and f["d1"] < r.date <= f["d2"]:
                    f[slot].append(r)
        return fl

    def _sales_known(self, d1: date, d2: date) -> bool:
        """Sales by goods cover the time between two counts. Otherwise missing sales would look like missing goods."""
        rows = self.led.sold_items()
        daily, whole = {r.date for r in rows if not r.whole and d1 < r.date <= d2}, {month_key(r.date) for r in rows if r.whole}
        if daily and min(daily) <= d1 + timedelta(days=5) and max(daily) >= d2 - timedelta(days=5):
            return True
        first = d1 + timedelta(days=1)  # monthly sums fit only when both counts stand at the edges of months
        return first.day == 1 and (d2 + timedelta(days=1)).day == 1 and set(month_range(first, d2)) <= whole | {month_key(d) for d in daily}

    @staticmethod
    def _q(rows: list[Row]) -> Decimal:
        return sum((r.qty * base_unit(r.unit)[1] for r in rows), D0)

    def _qterms(self, label: str, rows: list[Row], sign: int, price: Decimal) -> list[dict[str, Any]]:
        return [term(label, rs, sign, "qty", price * k) for k, rs in by(rows, lambda r: base_unit(r.unit)[1]).items()]

    def _movement(self) -> list[Draft]:
        flow, prices = self._flow(), self.avg_price()
        if not flow:
            return self.skip("Склад: нужны две инвентаризации с разными датами, чтобы сверить движение товара.")
        in_recipes = {norm_name(r.item) for r in self.led.of("recipe")}
        out = []
        if not all(self._sales_known(a, b) for a, b in {(f["d1"], f["d2"]) for f in flow.values()}):
            return self.skip("Склад: продажи по товарам есть не за всё время между инвентаризациями, движение товара сверить нельзя.")
        for k, f in flow.items():
            self.use("Движение товара", f["open"], f["in"], f["off"], f["sold"], f["close"])
            if k[0] in in_recipes or k not in prices or not f["sold"]:
                continue
            exp = self._q(f["open"]) + self._q(f["in"]) - self._q(f["off"]) - self._q(f["sold"])
            diff, p = exp - self._q(f["close"]), prices[k]
            if diff <= 0 or diff * p <= self.t("cash_tolerance") or diff < self._q(f["sold"]) * Decimal("0.02"):
                continue
            out.append(Draft(
                "STK-02", "deviation", f"Товар «{f['name']}»: расход больше продаж",
                f"С {f['d1']:%d.%m} по {f['d2']:%d.%m.%Y} должно было остаться {m(exp)} {f['unit'] or ''}, по факту {m(self._q(f['close']))}.",
                f"({m(self._q(f['open']))} + {m(self._q(f['in']))} − {m(self._q(f['off']))} − {m(self._q(f['sold']))} − {m(self._q(f['close']))}) × {m(p)} = {m(diff * p)}",
                diff * p, f["d2"], self._qterms("начало", f["open"], 1, p) + self._qterms("приход", f["in"], 1, p)
                + self._qterms("списано", f["off"], -1, p) + self._qterms("продано", f["sold"], -1, p) + self._qterms("конец", f["close"], -1, p),
                ids(f["open"], f["in"], f["off"], f["sold"], f["close"]), "high", 0.75,
                ["продажи без чека или бесплатная выдача", "непроведённые списания", "разные единицы измерения"], ["Выборочно пересчитать товар"],
                extra={"item": f["name"]}))
        return out

    def _writeoffs(self) -> list[Draft]:
        ws, pu = self.led.primary("writeoff"), self.led.primary("purchase")
        self.use("Проверка списаний", ws)
        if not ws:
            return self.skip("Списания: в источниках нет актов списания.")
        out, w, p = [], total(ws), total(pu)
        if w and p and w / p * 100 > self.t("writeoff_share_pct"):
            top = sorted(by(ws, lambda r: r.item or "не указано").items(), key=lambda kv: -(total(kv[1]) or 0))[:4]
            out.append(Draft(
                "STK-03", "confirmed_loss", f"Списания {w / p * 100:.1f}% от закупок",
                f"Списано на {m(w)} при закупках {m(p)}. Порог — {self.t('writeoff_share_pct')}%. Больше всего: "
                + ", ".join(f"{k} ({m(total(v))})" for k, v in top) + ".", f"Σ актов списания = {m(w)}; {m(w)} ÷ {m(p)} = {w / p * 100:.1f}%",
                w, None, [term("списания", ws)], ids(ws), "high", 0.9, ["разовая порча оборудования или отключение электричества"],
                ["Проверить причины и подписи в актах списания"], extra={"norm": str(p * self.t("writeoff_share_pct") / 100)}))
        blank = [r for r in ws if not (r.text or "").split("|")[0].strip() or (r.text or "").count("|") >= 2]
        if blank and len(blank) < len(ws) and total(blank):
            out.append(Draft("STK-04", "suspicious", f"Списания без причины: {len(blank)}", "В актах не указана причина списания.",
                             f"Σ списаний без причины = {m(total(blank))}", total(blank), blank[0].date, [term("списания", blank)], ids(blank), "mid", 0.6,
                             ["причина записана в бумажном акте"], ["Запросить акты списания"]))
        return out

    # -------------------------------------------------------------- food cost
    def recipes(self) -> dict[str, list[Row]]:
        return by([r for r in self.led.of("recipe") if r.parent_item and r.item], lambda r: norm_name(r.parent_item))

    def dish_cost(self) -> dict[str, tuple[Decimal | None, list[str]]]:
        prices, out = self.avg_price(), {}
        for dish, rs in self.recipes().items():
            c, missing = D0, []
            for r in rs:
                u, k = base_unit(r.unit)
                p = prices.get((norm_name(r.item), u))
                if p is None or r.qty is None:
                    missing.append(r.item)
                else:
                    c += r.qty * k * p
            out[dish] = (None if missing else c, missing)
        return out

    def foodcost(self) -> list[Draft]:
        rec, sales = self.recipes(), self.led.sold_items()
        rows = self.led.of("recipe")
        self.use("Проверка техкарт", rows)
        if not rec:
            self.skip("Себестоимость: техкарты не загружены, нормы расхода проверить нельзя.")
        out = self._recipe_errors(rec, sales) if rec else []
        out += self._dish_margin(sales)
        return out + (self._overuse(rec, sales) if rec else [])

    def _recipe_errors(self, rec: dict[str, list[Row]], sales: list[Row]) -> list[Draft]:
        bad, why = [], []
        for rs in rec.values():
            names = Counter(norm_name(r.item) for r in rs)
            for r in rs:
                if r.qty is None or r.qty <= 0:
                    bad.append(r)
                    why.append(f"«{r.parent_item}» — у «{r.item}» нет нормы")
                elif names[norm_name(r.item)] > 1:
                    bad.append(r)
                    why.append(f"«{r.parent_item}» — «{r.item}» указан дважды")
        out = []
        if bad:
            out.append(Draft("FDC-02", "deviation", f"Ошибки в техкартах: {len(bad)}", "; ".join(dict.fromkeys(why[:6])) + ".",
                             "норма ≤ 0 или ингредиент повторяется", None, None, [], ids(bad), "mid", 0.95, [], ["Исправить техкарты у технолога"]))
        sold = by([s for s in sales if s.item], lambda r: norm_name(r.item))
        no_card = {k: v for k, v in sold.items() if k not in rec}
        goods = {norm_name(r.item) for r in self.led.of("purchase", "stock_fact")}
        no_card = {k: v for k, v in no_card.items() if k not in goods}
        if no_card and len(no_card) < len(sold) * 0.7:
            rs = [r for v in no_card.values() for r in v]
            out.append(Draft("FDC-04", "deviation", f"Продажи блюд без техкарт: {len(no_card)}",
                             "Нельзя проверить расход продуктов: " + ", ".join(v[0].item for v in list(no_card.values())[:6]) + ".",
                             f"выручка по этим блюдам {m(total(rs))}", None, None, [], ids(rs, limit=100), "low", 0.9, ["название в меню и в техкарте отличается"],
                             ["Завести техкарты или исправить названия"]))
        return out

    def dish_stats(self, sales: list[Row]) -> list[dict[str, Any]]:
        costs, out = self.dish_cost(), []
        for k, rs in by([s for s in sales if s.item and s.qty and s.qty > 0 and s.amount], lambda r: norm_name(r.item)).items():
            q, rev = total(rs, "qty"), total(rs)
            own = [r for r in rs if r.cost is not None]
            if len(own) == len(rs):
                cost, basis, terms = total(rs, "cost"), "данные о себестоимости продаж", [term("себестоимость", rs, 1, "cost")]
            elif costs.get(k, (None, []))[0] is not None:
                cost, basis, terms = costs[k][0] * q, "техкарта × средняя цена закупки", [term("количество × себестоимость порции", rs, 1, "qty", costs[k][0])]
            else:
                continue
            out.append({"key": k, "name": rs[0].item, "qty": q, "revenue": rev, "cost": cost, "share": cost / rev * 100, "rows": rs,
                        "basis": basis, "terms": terms})
        return out

    def _dish_margin(self, sales: list[Row]) -> list[Draft]:
        self.use("Себестоимость блюд", sales)
        stats, out = self.dish_stats(sales), []
        if not stats:
            return self.skip("Себестоимость блюд: нет ни себестоимости продаж, ни техкарт с ценами закупки.")
        for d in sorted(stats, key=lambda x: -(x["cost"] - x["revenue"] * self.t("foodcost_pct") / 100)):
            if d["share"] <= self.t("foodcost_pct") or len(out) >= 10:
                continue
            loss = d["share"] > 100
            over = d["cost"] - d["revenue"] * self.t("foodcost_pct") / 100
            out.append(Draft(
                "FDC-03", "deviation", f"«{d['name']}»: себестоимость {d['share']:.0f}% от цены" + (" — продаётся в убыток" if loss else ""),
                f"Продано {m(d['qty'])} порций на {m(d['revenue'])}, себестоимость {m(d['cost'])}. Цель — не выше {self.t('foodcost_pct')}%.",
                f"{m(d['cost'])} − {m(d['revenue'])} × {self.t('foodcost_pct')}% = {m(over)} (основа: {d['basis']})", over, None,
                [*d["terms"], term("выручка × целевая доля", d["rows"], -1, "amount", self.t("foodcost_pct") / 100)],
                ids(d["rows"], limit=100), "high" if loss else "mid", 0.75, ["блюдо специально продаётся с низкой наценкой", "устаревшая техкарта"],
                ["Проверить техкарту и цену продажи"]))
        return out

    def _overuse(self, rec: dict[str, list[Row]], sales: list[Row]) -> list[Draft]:
        flow, prices = self._flow(), self.avg_price()
        if not flow:
            return self.skip("Перерасход: нужны две инвентаризации, чтобы посчитать фактический расход продуктов.")
        if not all(self._sales_known(a, b) for a, b in {(f["d1"], f["d2"]) for f in flow.values()}):
            return self.skip("Перерасход: продажи блюд есть не за всё время между инвентаризациями, норму расхода посчитать нельзя.")
        sold = by([s for s in sales if s.item and s.qty and s.date], lambda r: norm_name(r.item))
        out = []
        for k, f in flow.items():
            uses = [r for rs in rec.values() for r in rs if norm_name(r.item) == k[0] and base_unit(r.unit)[0] == k[1] and r.qty]
            if not uses or k not in prices:
                continue
            p, norm, terms, sr = prices[k], D0, [], []
            for u in uses:
                rows = [s for s in sold.get(norm_name(u.parent_item), []) if f["d1"] < s.date <= f["d2"]]
                per = u.qty * base_unit(u.unit)[1]
                norm += (total(rows, "qty") or D0) * per
                if rows:
                    terms.append(term(f"норма на «{u.parent_item}»", rows, -1, "qty", per * p))
                    sr += rows
            fact = self._q(f["open"]) + self._q(f["in"]) - self._q(f["off"]) - self._q(f["close"])
            self.use("Фактический расход против норм", f["open"], f["in"], f["off"], f["close"], sr)
            if norm <= 0 or fact <= norm * (1 + self.t("overuse_pct") / 100) or (fact - norm) * p <= self.t("cash_tolerance"):
                continue
            diff = fact - norm
            out.append(Draft(
                "FDC-01", "deviation", f"Перерасход «{f['name']}»: {diff / norm * 100:.0f}% сверх нормы",
                f"С {f['d1']:%d.%m} по {f['d2']:%d.%m.%Y} израсходовано {m(fact)} {k[1] or ''}, по техкартам нужно {m(norm)}.",
                f"({m(fact)} − {m(norm)}) × {m(p)} = {m(diff * p)}", diff * p, f["d2"],
                self._qterms("начало", f["open"], 1, p) + self._qterms("приход", f["in"], 1, p) + self._qterms("списано", f["off"], -1, p)
                + self._qterms("конец", f["close"], -1, p) + terms, ids(f["open"], f["in"], f["off"], f["close"], sr, limit=300), "high", 0.75,
                ["заготовки не учтены в остатках", "порции больше нормы", "техкарта занижает норму", "продажи мимо кассы"],
                ["Сделать контрольную проработку блюда", "Пересчитать остаток продукта"], extra={"over_qty": str(diff), "item": f["name"]}))
        return sorted(out, key=lambda d: -d.amount)

    # -------------------------------------------------------------- purchases
    def purchase(self) -> list[Draft]:
        ps = [r for r in self.led.of("purchase")]
        self.use("Проверка накладных", ps)
        if not ps:
            return self.skip("Закупки: накладные не загружены.")
        return self._dup_invoices(ps) + self._price_growth() + self._receipts(ps) + self._line_math(ps)

    def _dup_invoices(self, ps: list[Row]) -> list[Draft]:
        out, used = [], set()
        inv = by([r for r in ps if r.amount is not None], lambda r: (r.source, norm_name(r.counterparty), norm_doc(r.doc_number), r.date, r.document_id))

        def report(a: list[Row], b: list[Row], why: str, conf: float) -> None:
            if (key := (min(a[0].id, b[0].id), max(a[0].id, b[0].id))) in used:
                return
            used.add(key)
            self.repeated.update(r.id for r in b)
            no, got = norm_doc(b[0].doc_number), ""
            taken = [r for r in self.led.of("receipt") if no and norm_doc(r.doc_number) == no and norm_name(r.item) == norm_name(b[0].item)]
            if taken and b[0].qty and (total(taken, "qty") or D0) <= b[0].qty * Decimal("1.05"):
                got, conf = " На склад по этому номеру товар принят один раз.", min(0.95, conf + 0.1)
            out.append(Draft(
                "PUR-01", "suspicious", f"Возможный дубль накладной №{b[0].doc_number or 'б/н'}: {b[0].counterparty or 'поставщик не указан'}",
                f"{why} Первая: {a[0].date:%d.%m.%Y}, {m(total(a))}; вторая: {b[0].date:%d.%m.%Y}, {m(total(b))}.{got} Есть риск двойной оплаты.",
                f"сумма повторной накладной = {m(total(b))}", total(b), b[0].date, [term("повторная накладная", b)], ids(b, a), "high", conf,
                ["две одинаковые поставки", "накладная загружена из двух файлов"], ["Сверить оригиналы накладных и акт сверки с поставщиком"]))

        items = [(k, rs) for k, rs in inv.items() if k[3]]
        same_no = by(items, lambda kv: (kv[0][0], kv[0][1], kv[0][2]))
        for (_, sup, no), lst in same_no.items():
            if no and sup:
                lst.sort(key=lambda kv: (kv[0][3], kv[0][4]))
                for a, b in zip(lst, lst[1:], strict=False):
                    if abs((total(a[1]) or D0) - (total(b[1]) or D0)) <= 1 and (b[0][3] - a[0][3]).days <= 90:
                        report(a[1], b[1], "Поставщик, номер и сумма совпадают.", 0.8)

        def sig(rs: list[Row]) -> tuple:
            return tuple(sorted((norm_name(r.item), str(r.qty), str(r.amount)) for r in rs))
        for (_, sup, _), lst in by(items, lambda kv: (kv[0][0], kv[0][1], sig(kv[1]))).items():
            lst.sort(key=lambda kv: (kv[0][3], kv[0][4]))
            for a, b in zip(lst, lst[1:], strict=False):
                if sup and len(a[1]) >= 2 and (b[0][3] - a[0][3]).days <= 3 and a[0][2] != b[0][2]:
                    report(a[1], b[1], "Поставщик, состав и суммы строк совпадают, номера разные.", 0.6)
        # the same line repeated inside one invoice
        for rs in inv.values():
            for same in by([r for r in rs if r.item and r.qty], lambda r: (norm_name(r.item), r.qty, r.amount)).values():
                if len(same) > 1 and rs[0].doc_number:
                    out.append(Draft("PUR-06", "suspicious", f"Строка повторяется в накладной №{rs[0].doc_number}",
                                     f"«{same[0].item}» указан {plural(len(same), 'раз', 'раза', 'раз')} с одинаковым количеством и суммой.",
                                     f"Σ повторных строк = {m(total(same[1:]))}", total(same[1:]), same[0].date, [term("повторы", same[1:])], ids(same),
                                     "mid", 0.6, ["две упаковки записаны отдельными строками"], ["Проверить оригинал накладной"]))
        return out

    def _price_growth(self) -> list[Draft]:
        rows = [r for r in self.led.primary("purchase") if r.item and r.qty and r.qty > 0 and r.amount]
        out = []
        for (_, u), rs in by(rows, lambda r: (norm_name(r.item), base_unit(r.unit)[0])).items():
            rs.sort(key=lambda r: (r.date, r.id))
            if len({r.date for r in rs}) < 3:
                continue
            price = {r.id: r.amount / (r.qty * base_unit(r.unit)[1]) for r in rs}
            first = rs[: max(1, len(rs) // 3)]
            base = Decimal(str(median(price[r.id] for r in first))).quantize(Decimal("0.0001"))
            up = [r for r in rs[len(first):] if price[r.id] > base * (1 + self.t("price_growth_pct") / 100)]
            if base <= 0 or len(up) < 2:  # a single jump is usually a mistake in one invoice: see PUR-04
                continue
            over = sum((r.amount - base * r.qty * base_unit(r.unit)[1] for r in up), D0)
            last = price[rs[-1].id]
            out.append(Draft(
                "PUR-02", "deviation", f"Рост цены «{rs[0].item}»: с {m(base.quantize(Decimal('0.01')))} до {m(last.quantize(Decimal('0.01')))} за {u or 'ед.'}",
                f"Цена выше начальной более чем на {self.t('price_growth_pct')}% в {plural(len(up), 'поставке', 'поставках', 'поставках')}. Поставщики: "
                + ", ".join(sorted({r.counterparty or 'не указан' for r in up})[:3]) + ".",
                f"Σ (сумма − количество × {m(base)}) по {len(up)} поставкам = {m(over)}", over, up[0].date,
                [term("закупки по новой цене", up)] + [term("по начальной цене", x, -1, "qty", base * k) for k, x in by(up, lambda r: base_unit(r.unit)[1]).items()],
                ids(up, first), "mid", 0.85, ["сезонный или рыночный рост цен", "более дорогой сорт под тем же названием"],
                ["Запросить цены у других поставщиков", "Проверить договор на право менять цену"], extra={"growth": str(last / base * 100 - 100)}))
        return sorted(out, key=lambda d: -d.amount)[:15]

    def _receipts(self, ps: list[Row]) -> list[Draft]:
        rc = self.led.of("receipt")
        if not rc:
            return self.skip("Закупки: нет документов приёмки на склад, накладные с фактическим приходом не сверены.")
        self.use("Сверка накладных с приёмкой", rc)
        got = by(rc, lambda r: (norm_doc(r.doc_number), norm_name(r.item)))
        docs = {norm_doc(r.doc_number) for r in rc}
        items = {norm_name(r.item) for r in rc}
        out, lack, terms, details = [], [], [], []
        for (no, it), rs in by([r for r in ps if r.doc_number and r.item and r.qty and r.id not in self.repeated],
                               lambda r: (norm_doc(r.doc_number), norm_name(r.item))).items():
            if no not in docs and it not in items:
                continue
            g = got.get((no, it), [])
            q, qg = total(rs, "qty"), total(g, "qty") or D0
            p = (total(rs) / q) if total(rs) else None
            if p and q > qg:
                lack.append((q - qg) * p)
                terms += [term(f"{rs[0].item}: накладная", rs, 1, "qty", p), term(f"{rs[0].item}: принято", g, -1, "qty", p)]
                details.append({"товар": rs[0].item, "накладная": rs[0].doc_number, "по накладной": float(q), "принято": float(qg), "сумма": float((q - qg) * p)})
        if lack:
            rids = [i for t in terms for i in t["records"]]
            out.append(Draft("PUR-03", "deviation", f"Принято меньше, чем в накладных: {plural(len(lack), 'позиция', 'позиции', 'позиций')}",
                             "Оплачиваемое количество больше принятого на склад: " + ", ".join(
                                 f"{d['товар']} (№{d['накладная']}: {m(d['по накладной'])} и {m(d['принято'])})" for d in details[:4]) + ".",
                             f"Σ (по накладной − принято) × цена = {m(sum(lack))}", sum(lack, D0), None, terms, rids[:500], "high", 0.85,
                             ["приёмка оформлена другим документом или днём"], ["Сверить с поставщиком и кладовщиком", "Запросить корректировку накладной"], details))
        return out

    def _line_math(self, ps: list[Row]) -> list[Draft]:
        bad = [b for b in paper.line_math(ps) if b["diff"] > 0]
        if not bad:
            return []
        rs = [self.led.by_id[b["record_id"]] for b in bad]
        amt = sum((b["diff"] for b in bad), D0)
        return [Draft("PUR-04", "deviation", f"Сумма в накладной больше, чем количество × цена: {len(bad)}",
                      "; ".join(f"{r.item}: {b['formula']}" for r, b in list(zip(rs, bad, strict=True))[:4]) + ".",
                      f"Σ (сумма − количество × цена) = {m(amt)}", amt, rs[0].date,
                      [t for r in rs for t in (term(f"{r.item}: сумма", [r]), term(f"{r.item}: количество × цена", [r], -1, "qty", r.price))], ids(rs),
                      "mid", 0.85, ["в сумму включён НДС или доставка"], ["Проверить оригиналы накладных"])]

    # --------------------------------------------------------------------- hr
    def hr(self) -> list[Draft]:
        pay, shifts, out = self.led.primary("payroll"), self.led.of("shift"), self._actions()
        self.use("Проверка выплат", pay, shifts)
        if not pay:
            self.skip("Персонал: данных о зарплате нет.")
            return out
        for rs in by([p for p in pay if p.employee], lambda r: (norm_name(r.employee), r.date, r.amount)).values():
            if len(rs) > 1:
                out.append(Draft("HRA-01", "suspicious", f"Повторная выплата {rs[0].date:%d.%m.%Y}: {rs[0].employee}",
                                 f"{plural(len(rs), 'одинаковая выплата', 'одинаковые выплаты', 'одинаковых выплат')} по {m(rs[0].amount)}.", f"{m(rs[0].amount)} × {len(rs) - 1} = {m(total(rs[1:]))}", total(rs[1:]),
                                 rs[0].date, [term("повторные выплаты", rs[1:])], ids(rs), "high", 0.7, ["выплата двумя частями", "оплата за две недели"],
                                 ["Сверить с ведомостью и подписью сотрудника"], extra={"employee": rs[0].employee}))
        if shifts:
            worked = {(norm_name(s.employee), month_key(s.date)) for s in shifts if s.employee and s.date}
            months = {k for _, k in worked}
            ghost = [p for p in pay if p.employee and p.date and month_key(p.date) in months and not any(
                (norm_name(p.employee), k) in worked for k in (month_key(p.date), month_key(p.date.replace(day=1) - timedelta(days=1))))]
            for rs in by(ghost, lambda r: norm_name(r.employee)).values():
                out.append(Draft("HRA-02", "suspicious", f"Выплаты без смен: {rs[0].employee}", "В табеле нет смен этого сотрудника ни в месяце выплаты, ни в предыдущем.",
                                 f"Σ выплат = {m(total(rs))}", total(rs), rs[0].date, [term("выплаты", rs)], ids(rs), "high", 0.6,
                                 ["сотрудник на окладе и не отмечается в табеле", "имя записано по-разному"], ["Проверить договор и табель"], extra={"employee": rs[0].employee}))
            for (_, d), rs in by([s for s in shifts if s.employee and s.date], lambda r: (norm_name(r.employee), r.date)).items():
                h = total(rs, "qty")
                if h and h > 16:
                    out.append(Draft("HRA-04", "suspicious", f"Смена {m(h)} ч {d:%d.%m.%Y}: {rs[0].employee}", "Больше 16 часов за один день.",
                                     f"Σ часов = {m(h)}", None, d, [], ids(rs), "mid", 0.7, ["суточная смена"], ["Проверить табель"]))
        else:
            self.skip("Персонал: табеля смен нет, выплаты со сменами не сверены.")
        rev, p = self.led.metrics()["revenue"].value, total(pay)
        if rev and p / rev * 100 > self.t("payroll_share_pct"):
            sales = self.led.primary("sale")
            refs = self.led.primary("refund")
            k = self.t("payroll_share_pct") / 100
            out.append(Draft("HRA-03", "deviation", f"Зарплата {p / rev * 100:.0f}% от выручки", f"Выплачено {m(p)} при выручке {m(rev)}. Порог — {self.t('payroll_share_pct')}%.",
                             f"{m(p)} − {m(rev)} × {self.t('payroll_share_pct')}% = {m(p - rev * k)}", p - rev * k, None,
                             [term("зарплата", pay), term("выручка × порог", sales, -1, "amount", k), term("возвраты × порог", refs, 1, "amount", k)], ids(pay), "mid", 0.8,
                             ["сезонный спад выручки", "зарплата за прошлые периоды"], ["Сопоставить график смен с загрузкой по дням"]))
        return out

    def _actions(self) -> list[Draft]:
        """Logs of actions: who cancels, returns and deletes much more often than the others, and who acts on a day off."""
        log = [r for r in self.led.of("action") if r.employee and r.item and r.date]
        if not log:
            return self.skip("Персонал: журнала действий сотрудников нет, отмены и правки по сотрудникам не проверены.")
        self.use("Журнал действий", log)
        out = []
        for what, rs in by([r for r in log if tx.RISKY_ACTIONS.search(r.item)], lambda r: norm_name(r.item)).items():
            people = sorted(by(rs, lambda r: norm_name(r.employee)).values(), key=len, reverse=True)
            top, rest = people[0], people[1:]
            if len(rs) < 10 or len(people) < 3:
                continue
            usual = Decimal(len(rs) - len(top)) / len(rest)
            if len(top) < self.t("employee_ratio") * usual or len(top) < 6:
                continue
            days = {r.date for r in top}
            amt = total(top)
            out.append(Draft("HRA-05", "suspicious", f"«{top[0].item}» чаще других: {top[0].employee}", f"{plural(len(top), 'раз', 'раза', 'раз')} за {plural(len(days), 'день', 'дня', 'дней')}, у остальных в среднем {m(usual.quantize(Decimal('0.1')))} на человека.",
                             f"{len(top)} ÷ {m(usual.quantize(Decimal('0.1')))} = {len(top) / float(usual or 1):.1f} раза" + (f"; Σ сумм = {m(amt)}" if amt else ""), abs(amt) if amt else None, min(days),
                             [term("суммы действий", [r for r in top if r.amount is not None], 1 if amt > 0 else -1)] if amt else [], ids(top), "high", 0.6,
                             ["у сотрудника больше смен или обязанности администратора", "под этой учётной записью работают несколько человек"],
                             ["Сравнить число действий с числом смен", "Проверить причины отмен по чекам", "Уточнить, кто знает пароль этой учётной записи"], extra={"employee": top[0].employee, "signal": what}))
        shifts = [s for s in self.led.of("shift") if s.employee and s.date]
        came, open_days = {(norm_name(s.employee), s.date) for s in shifts}, {s.date for s in shifts}
        known = {n for n, _ in came}
        off = [r for r in log if norm_name(r.employee) in known and r.date in open_days and not {(norm_name(r.employee), r.date), (norm_name(r.employee), r.date - timedelta(days=1))} & came]
        for rs in by(off, lambda r: norm_name(r.employee)).values():
            days = sorted({r.date for r in rs})
            out.append(Draft("HRA-06", "suspicious", f"Действия в день без смены: {rs[0].employee}", f"{plural(len(rs), 'действие', 'действия', 'действий')} под этой учётной записью за {plural(len(days), 'день', 'дня', 'дней')}, когда в табеле смены нет: "
                             + ", ".join(f"{d:%d.%m}" for d in days[:6]) + ("…" if len(days) > 6 else "") + ".", "день действия есть в табеле у других, но не у этого сотрудника", None, days[0], [], ids(rs), "high", 0.6,
                             ["смену не внесли в табель", "вход выполнил другой человек под этой учётной записью"], ["Проверить табель и камеру за эти дни", "Сменить пароль учётной записи"],
                             extra={"employee": rs[0].employee, "signal": "действия без смены"}))
        return out

    # ------------------------------------------------------------------ sales
    def sales(self) -> list[Draft]:
        rows = self.led.primary("sale")
        self.use("Анализ продаж", rows)
        if not rows:
            return self.skip("Продажи: данных о выручке нет.")
        out = []
        if whole := [r for r in rows if r.whole]:
            self.skip("Продажи: за " + ", ".join(month_name(k) for k in sorted(by_month(whole))) + " есть только сумма за месяц, дни проверить нельзя.")
            rows = [r for r in rows if not r.whole]
        if not rows:
            return self._trend(whole)
        day = {d: total(rs) for d, rs in by(rows, lambda r: r.date).items()}
        first, last = min(day), max(day)
        cal = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        week: dict[int, list[Decimal]] = defaultdict(list)
        for d, v in day.items():
            week[d.weekday()].append(v)
        cnt = Counter(d.weekday() for d in cal)
        miss = [d for d in cal if d not in day and cnt[d.weekday()] >= 3 and len(week[d.weekday()]) / cnt[d.weekday()] >= 0.6]
        if miss:
            est = sum((Decimal(str(median(week[d.weekday()]))) for d in miss), D0)
            out.append(Draft("SAL-01", "suspicious", f"Дни без выручки: {len(miss)}",
                             "Обычно в эти дни недели продажи есть, но записей нет: " + ", ".join(f"{d:%d.%m}" for d in miss[:12]) + ("…" if len(miss) > 12 else "")
                             + f". Типичная выручка за такие дни — около {m(est.quantize(Decimal(1)))} (оценка, в потери не включена).",
                             "дни периода − дни с записями о продажах", None, miss[0], [], [], "high" if len(miss) >= 3 else "mid", 0.6,
                             ["выходной или санитарный день", "страницы журнала не загружены"], ["Уточнить, работало ли предприятие в эти дни"],
                             extra={"estimate": str(est), "days": [d.isoformat() for d in miss]}))
        low = [d for d, v in day.items() if len(week[d.weekday()]) >= 4 and v < Decimal(str(median(week[d.weekday()]))) * self.t("low_day_ratio")]
        if low:
            low.sort()
            lr = [r for r in rows if r.date in set(low)]
            out.append(Draft("SAL-02", "suspicious", f"Необычно низкая выручка: {len(low)} дн.",
                             "; ".join(f"{d:%d.%m} — {m(day[d])} при обычных {m(median(week[d.weekday()]))}" for d in low[:6]) + ".",
                             f"выручка дня < {self.t('low_day_ratio')} × медиана того же дня недели", None, low[0], [], ids(lr, limit=200), "mid", 0.55,
                             ["погода, праздник, ремонт", "часть чеков не выгружена"], ["Сравнить с Z-отчётом и посещаемостью за эти дни"]))
        return out + self._trend(rows + whole)

    def _trend(self, rows: list[Row]) -> list[Draft]:
        ms = by_month(rows)
        days = {k: len({r.date for r in rs}) if not any(r.whole for r in rs) else (rs[0].date.replace(day=28) + timedelta(days=4)).replace(day=1).toordinal() - rs[0].date.replace(day=1).toordinal()
                for k, rs in ms.items()}
        full = [k for k in sorted(ms) if days[k] >= 20]
        if len(full) < 3:
            return []
        avg = {k: total(ms[k]) / days[k] for k in full}
        prev = sum((avg[k] for k in full[:-1]), D0) / (len(full) - 1)
        if not prev or (ch := avg[full[-1]] / prev * 100 - 100) >= -10:
            return []
        a, b = m(avg[full[-1]].quantize(Decimal(1))), m(prev.quantize(Decimal(1)))
        return [Draft("SAL-03", "deviation", f"Выручка снизилась на {-ch:.0f}%", f"Средняя за день, {month_name(full[-1])}: {a}, раньше {b}.", f"{a} ÷ {b} − 1 = {ch:.0f}%", None, None, [], [], "high", 0.8,
                      ["сезонность"], ["Сравнить с тем же месяцем прошлого года", "Проверить число гостей и средний чек"])]

    # ------------------------------------------------------------------ fraud
    def fraud(self, earlier: list[dict[str, Any]] | None = None) -> list[Draft]:
        out = self._sources() + self._dup_expenses() + self._unclassified()
        sig: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in earlier or []:
            if (e := (f.get("extra") or {}).get("employee")):
                sig[norm_name(e)].append(f)
        for fs in sig.values():
            kinds = {(f["extra"].get("signal") or f["rule"]) for f in fs}
            if len(kinds) >= 2:
                name = fs[0]["extra"]["employee"]
                rids = list(dict.fromkeys(i for f in fs for i in f["records"]))
                rs = [self.led.by_id[i] for i in rids if i in self.led.by_id]
                out.append(Draft("FRD-04", "suspicious", f"Несколько сигналов по одному сотруднику: {name}",
                                 "Совпали необычные показатели: " + ", ".join(sorted(kinds)) + ". Это повод для проверки, а не доказательство нарушения.",
                                 "число разных сигналов ≥ 2; суммы — в связанных карточках", None, None, [], ids(rs), "high", 0.55,
                                 ["сотрудник отвечает за эти операции по должности"], ["Проверить права доступа в кассе", "Запросить пояснения без обвинений"],
                                 extra={"employee": name, "linked": [f["number"] for f in fs]}))
        return out

    def _sources(self) -> list[Draft]:
        table = self.led.daily_by_source()
        rank = {s: i for i, s in enumerate(self.led.sales_priority)}
        pairs: dict[tuple[str, str], list[tuple[date, Decimal, Decimal]]] = defaultdict(list)
        for d, src in table.items():
            ss = sorted((s for s in src if s != "1c" or len(src) == 1), key=lambda s: rank.get(s, 99))  # 1C is compared in ACC-01
            for other in ss[1:]:
                pairs[(ss[0], other)].append((d, src[ss[0]], src[other]))
        self.use("Сверка источников выручки", self.led.of("sale"))
        if not pairs:
            return [] if any(len(x) > 1 for x in table.values()) else self.skip(
                "Сверка источников: выручка есть только в одном источнике, сравнить не с чем.")
        out = []
        for (a, b), days in pairs.items():
            thr = self.t("source_diff_pct") / 100
            more = [(d, x, y) for d, x, y in days if y > x * (1 + thr) and y - x > self.t("cash_tolerance")]
            less = [(d, x, y) for d, x, y in days if y < x * (1 - thr) and x - y > self.t("cash_tolerance")]
            for lst, up in ((more, True), (less, False)):
                if not lst:
                    continue
                ds = {d for d, _, _ in lst}
                ra = [r for r in self.led.of("sale") if r.date in ds and r.source == a and r.amount is not None]
                rb = [r for r in self.led.of("sale") if r.date in ds and r.source == b and r.amount is not None]
                amt = sum((abs(y - x) for _, x, y in lst), D0)
                exact = (total(rb) or D0) - (total(ra) or D0)
                la, lb = tx.SOURCES.get(a, a), tx.SOURCES.get(b, b)
                lst.sort(key=lambda t: -abs(t[2] - t[1]))
                terms = [term(lb, rb, 1 if up else -1), term(la, ra, -1 if up else 1)] if abs(abs(exact) - amt) <= 1 else []
                out.append(Draft(
                    "FRD-01" if up else "FRD-02", "suspicious" if up else "deviation",
                    f"{'Возможная неучтённая выручка' if up else 'Выручка записана не полностью'}: {lb} и {la}, {len(lst)} дн.",
                    (f"В источнике «{lb}» выручка больше, чем в «{la}»" if up else f"В источнике «{lb}» выручка меньше, чем в «{la}»")
                    + f" в {len(lst)} из {len(days)} общих дней. Больше всего: " + "; ".join(f"{d:%d.%m} — {m(y)} и {m(x)}" for d, x, y in lst[:4]) + ".",
                    f"Σ |{lb} − {la}| по дням с расхождением = {m(amt)}", amt, min(ds), terms, ids(rb, ra), "high" if up else "mid", 0.75 if len(lst) >= 3 else 0.6,
                    ["выручка записана на следующий день", "в журнал включены предоплаты или чаевые", "часть чеков пробита в другой смене"],
                    ["Сверить Z-отчёты с журналом по дням из списка", "Уточнить, кто и когда ведёт журнал"],
                    [{"дата": d.isoformat(), la: float(x), lb: float(y), "разница": float(y - x)} for d, x, y in lst[:60]], {"source_a": a, "source_b": b}))
        return out

    def _dup_expenses(self) -> list[Draft]:
        rows = [r for r in self.led.of("expense") if r.date and r.amount]
        self.use("Поиск повторных расходов", rows)
        out = []
        for rs in by(rows, lambda r: (r.source, r.date, r.amount, r.category, norm_name(r.counterparty or r.text)[:60])).values():
            if len(rs) > 1:
                out.append(Draft("FRD-03", "suspicious", f"Одинаковый расход записан {plural(len(rs), 'раз', 'раза', 'раз')} {rs[0].date:%d.%m.%Y}",
                                 f"{tx.EXPENSE_CATEGORIES.get(rs[0].category, 'Расход')}: {m(rs[0].amount)} — {(rs[0].counterparty or rs[0].text)[:80]}.",
                                 f"{m(rs[0].amount)} × {len(rs) - 1} = {m(total(rs[1:]))}", total(rs[1:]), rs[0].date, [term("повторы", rs[1:])], ids(rs), "mid", 0.6,
                                 ["две одинаковые покупки в один день"], ["Запросить чеки по обеим записям"]))
        return out

    def _unclassified(self) -> list[Draft]:
        ex = self.led.primary("expense")
        un = [r for r in ex if r.category in ("unclassified_out", None)]
        if not un or not total(ex) or total(un) / total(ex) < Decimal("0.05"):
            return []
        return [Draft("FRD-05", "suspicious", f"Расходы без понятного назначения: {len(un)}", f"{total(un) / total(ex) * 100:.0f}% расходов не удалось отнести ни к одной статье.",
                      f"Σ = {m(total(un))}", total(un), None, [term("расходы", un)], ids(un), "mid", 0.6, ["краткие записи в журнале"],
                      ["Указать статью и запросить чеки по крупным суммам"])]

    # ------------------------------------------------------------- accounting
    def accounting(self) -> list[Draft]:
        out = self._mgmt_vs_books() + self._monthly_reports() + self._accounts() + self._card_vs_bank() + self._bank_out() + self._debts()
        num = paper.numbering([r for r in self.led.rows if r.kind in ("sale", "expense", "cash_in", "cash_out", "writeoff")])
        self.use("Проверка нумерации", [])
        for g in num["missing"]:
            ns = g["numbers"]
            out.append(Draft("ACC-05", "suspicious", f"Пропущены номера документов: {len(ns)}", f"{tx.KINDS.get(g['kind'])}: в ряду {g['range'][0]}–{g['range'][1]} нет номеров "
                             + ", ".join(map(str, ns[:15])) + ("…" if len(ns) > 15 else "") + ".", "все номера ряда − имеющиеся", None, None, [], g["neighbours"], "mid", 0.65,
                             ["документ испорчен и аннулирован", "страница или файл не загружены"], ["Запросить недостающие документы"]))
        return out

    def _mgmt_vs_books(self) -> list[Draft]:
        books = self.led.only("1c").primary("sale")
        mg = [r for r in self.led.primary("sale") if r.source != "1c"]
        if not books or not mg:
            alt = [r for r in self.led.of("sale") if r.source in ("iiko", "pos", "paper", "file") and r.date]
            if not (books and alt):
                return self.skip("Бухгалтерия: нет одновременно управленческих и бухгалтерских данных о выручке.")
            mg = alt
        self.use("Сверка с бухгалтерией", books)
        out, bm = [], by(books, lambda r: month_key(r.date))
        for k, rs in by(mg, lambda r: month_key(r.date)).items():
            if k not in bm:
                continue
            a, b = total(rs), total(bm[k])
            if abs(a - b) > max(a, b) * self.t("source_diff_pct") / 100:
                out.append(Draft("ACC-01", "deviation", f"Управленческий и бухгалтерский учёт расходятся: {month_name(k)}", f"Управленческая выручка {m(a)}, в 1С {m(b)}.", f"{m(a)} − {m(b)} = {m(a - b)}",
                                 abs(a - b), max(r.date for r in rs), [term("управленческий учёт", rs), term("1С", bm[k], -1)], ids(rs, bm[k]), "high", 0.8,
                                 ["выручка отражена в другом месяце", "НДС учтён по-разному"], ["Сверить с бухгалтером и налоговой отчётностью"]))
        return out

    def _monthly_reports(self) -> list[Draft]:
        """A report for the whole month against the daily records of the same month."""
        daily = by_month([r for r in self.led.primary("sale") if not r.whole and r.kind == "sale"])
        whole = by([r for r in self.led.of("sale") if r.whole and r.date and r.amount is not None and r.source != "1c"], lambda r: (month_key(r.date), r.document_id))
        out = []
        for (k, _), rs in whole.items():
            if k not in daily or len({r.date for r in daily[k]}) < 20 or {r.branch for r in rs} - {r.branch for r in daily[k]} - {None}:
                continue
            a, b = total(rs), total(daily[k])
            if abs(a - b) > max(a, b) * self.t("source_diff_pct") / 100:
                out.append(Draft("ACC-07", "deviation", f"Отчёт за {month_name(k)} расходится с ежедневными записями", f"В отчёте за месяц выручка {m(a)}, по дням записано {m(b)}.", f"{m(a)} − {m(b)} = {m(a - b)}", abs(a - b),
                                 rs[0].date, [term("отчёт за месяц", rs), term("записи по дням", daily[k], -1)], ids(rs, daily[k]), "mid", 0.75, ["в отчёт включены предоплаты или другие поступления", "часть дней не выгружена"],
                                 ["Спросить, по каким документам составлен отчёт за месяц"]))
        return out

    def _accounts(self) -> list[Draft]:
        """Trial balance of the accountant against the records of the business."""
        led, out = self.led, []
        docs = by(led.of("acc_debit", "acc_credit", "acc_end"), lambda r: r.document_id)
        for rows in docs.values():
            self.use("Сверка с оборотно-сальдовой ведомостью", rows)
            p = re.search(r"Период (\S+)–(\S+)", rows[0].text or "")
            d1, d2 = (parse_date(p[1]), parse_date(p[2])) if p else (None, None)
            if not d1 or not d2:
                continue
            of = {(role, kind): [r for r in rows if r.kind == kind and tx.account_role(r.doc_number) == role]
                  for role in ("revenue", "expense", "receivable", "payable", "stock", "cash", "bank") for kind in ("acc_debit", "acc_credit", "acc_end")}
            months = set(month_range(d1, d2))

            def inside(rs: list[Row], a: date = d1, b: date = d2) -> list[Row]:
                return [r for r in rs if r.date and a <= r.date <= b and r.amount is not None]

            def compare(rule: str, what: str, books: list[Row], own: list[tuple[list[Row], int]], sign: int, own_name: str, alt: list[str], check: str, floor: Decimal = D0) -> None:
                if not books or not any(rs for rs, _ in own):
                    return
                a, b = (total(books) or D0) * sign, sum(((total(rs) or D0) * k for rs, k in own), D0)
                if abs(a - b) <= max(abs(a), abs(b)) * self.t("source_diff_pct") / 100 or abs(a - b) <= max(floor, self.t("cash_tolerance")):
                    return
                span = f"{d1:%d.%m}–{d2:%d.%m.%Y}"
                acc = ", ".join(sorted({r.doc_number or "" for r in books}))
                out.append(Draft(rule, "deviation", f"{what}: бухгалтерия и {own_name} расходятся, {span}", f"По счёту {acc} — {m(a)}, {own_name} — {m(b)}.", f"{m(a)} − {m(b)} = {m(a - b)}", abs(a - b), d2,
                                 [term(f"счёт {acc}", books, sign), *(term(own_name, rs, -k) for rs, k in own if rs)], ids(books, *(rs for rs, _ in own)), "high" if rule == "ACC-08" else "mid", 0.7, alt, [check]))

            sales = inside([r for r in led.primary("sale") if r.kind == "sale"])
            if months <= set(by_month(sales)):
                compare("ACC-08", "Выручка", of["revenue", "acc_credit"], [(sales, 1), (inside(led.primary("refund")), -1)], 1, "управленческий учёт",
                        ["в бухгалтерии выручка без НДС", "часть продаж проведена другим месяцем или другой организацией"], "Сверить с бухгалтером, какие продажи не проведены")
            elif of["revenue", "acc_credit"]:
                self.skip("Бухгалтерия: управленческой выручки за весь период ведомости нет, счёт доходов не сверен.")
            costs = inside([r for r in led.primary("expense") if r.category not in tx.NON_OPERATING] + led.primary("payroll"))
            if months <= set(by_month(costs)):
                compare("ACC-09", "Расходы", of["expense", "acc_debit"], [(costs, 1)], 1, "управленческий учёт", ["амортизация и налоги начислены, но не оплачены", "расходы оплачены наличными без документов"],
                        "Сравнить расходы по статьям с бухгалтером")
            for role, kind, name in (("receivable", "receivable", "Долги покупателей"), ("payable", "payable", "Долги поставщикам")):
                rs = [r for r in led.latest_debts(kind) if r.date and abs((r.date - d2).days) <= 5]
                compare("ACC-10", name, of[role, "acc_end"], [(rs, 1)], 1 if role == "receivable" else -1, "список долгов", ["в список вошли не все контрагенты"], "Сделать акты сверки с крупнейшими контрагентами")
            fact = [r for r in led.of("stock_fact") if r.date and abs((r.date - d2).days) <= 1 and r.amount is not None]
            compare("ACC-11", "Товар на складе", of["stock", "acc_end"], [(fact, 1)], 1, "инвентаризация", ["в инвентаризации посчитаны не все группы товара"], "Провести инвентаризацию по всем позициям счёта")
            desk = [r for r in led.of("cash_close") if r.date == d2 and r.amount is not None]
            compare("ACC-12", "Касса на конец периода", of["cash", "acc_end"], [(desk, 1)], 1, "кассовый отчёт", ["деньги в пути", "несколько касс"], "Пересчитать наличные и сверить с кассовой книгой")
            bank_in, bank_out = inside(led.of("bank_in")), inside(led.of("bank_out"))
            if months <= set(by_month(bank_in + bank_out)):
                compare("ACC-13", "Поступления на счёт", of["bank", "acc_debit"], [(bank_in, 1)], 1, "выписка банка", ["загружены выписки не по всем счетам"], "Загрузить выписки по всем счетам")
                compare("ACC-13", "Платежи со счёта", of["bank", "acc_credit"], [(bank_out, 1)], 1, "выписка банка", ["загружены выписки не по всем счетам"], "Загрузить выписки по всем счетам")
        return out

    def _card_vs_bank(self) -> list[Draft]:
        cards = [r for r in self.led.primary("sale") if r.payment in ("card", "transfer")]
        bank = [r for r in self.led.of("bank_in") if r.date and r.amount is not None]
        if not cards or not bank:
            return self.skip("Банк: нет выписки или разбивки продаж по способам оплаты, безналичная выручка не сверена.")
        self.use("Сверка карт с банком", cards, bank)
        out, bm = [], by(bank, lambda r: month_key(r.date))
        keep = 1 - self.t("acquiring_pct") / 100
        for k, rs in by(cards, lambda r: month_key(r.date)).items():
            got = total(bm.get(k, [])) or D0
            need = total(rs) * keep
            if k in bm and need - got > max(self.t("cash_tolerance"), need * Decimal("0.01")):
                out.append(Draft("ACC-02", "deviation", f"Безналичная выручка не дошла до банка: {month_name(k)}", f"Продажи по картам и переводам {m(total(rs))}, на счёт поступило {m(got)}.",
                                 f"{m(total(rs))} × {keep} − {m(got)} = {m(need - got)}", need - got, max(r.date for r in rs), [term("безналичные продажи за вычетом комиссии", rs, 1, "amount", keep),
                                 term("поступило в банк", bm[k], -1)], ids(bm[k], rs), "high", 0.7, ["деньги поступили в следующем месяце", "терминал привязан к другому счёту"],
                                 ["Проверить, на чей счёт настроен терминал и QR", "Запросить отчёт эквайринга"]))
        return out

    def _bank_out(self) -> list[Draft]:
        outg = [r for r in self.led.of("bank_out") if r.date and r.amount]
        known = [r for r in self.led.of("expense", "purchase", "payroll") if r.date and r.amount and r.source != "bank"]
        if not outg or not known:
            return []
        self.use("Сверка платежей банка", outg)
        inv = by(known, lambda r: (r.document_id, norm_doc(r.doc_number), r.date) if r.doc_number else r.id)
        pool = [[total(rs), rs[0].date, False] for rs in inv.values()]
        idx: dict[Decimal, list] = defaultdict(list)
        for p in pool:
            idx[p[0]].append(p)
        lost = []
        for r in outg:
            hit = next((p for p in idx.get(r.amount, []) if not p[2] and abs((p[1] - r.date).days) <= 31), None)
            if hit:
                hit[2] = True
            elif not tx.classify_expense(r.text) == "bank_fees":
                lost.append(r)
        s = total(lost)
        if not lost or s < total(outg) * Decimal("0.05"):
            return []
        lost.sort(key=lambda r: -r.amount)
        return [Draft("ACC-03", "suspicious", f"Платежи банка без записи в расходах: {len(lost)}", "Для этих списаний нет расхода или накладной с такой же суммой: " + "; ".join(
            f"{r.date:%d.%m} {m(r.amount)} — {(r.counterparty or r.text)[:40]}" for r in lost[:4]) + ".", f"Σ = {m(s)}", s, lost[0].date, [term("платежи", lost)], ids(lost), "high", 0.55,
            ["оплата нескольких накладных одним платежом", "расход внесён в другом месяце"], ["Запросить основания крупных платежей"])]

    def _debts(self) -> list[Draft]:
        out = []
        ds = self.led.days
        if not ds:
            return out
        end = ds[-1]
        for kind, name in (("receivable", "Нам не вернули долг"), ("payable", "Просроченный долг поставщикам")):
            rows = self.led.latest_debts(kind)
            self.use("Проверка задолженностей", rows)
            late = [r for r in rows if (r.due_date and r.due_date < end) or (not r.due_date and r.date and r.document_id not in self.led.snapshots and (end - r.date).days > self.t("debt_days"))]
            if any(r.amount and not r.due_date and r.document_id in self.led.snapshots for r in rows):  # the day of the balance is not the day of the debt
                self.skip(f"{tx.KINDS[kind]}: остатки из 1С показывают сумму, но не срок долга. Просрочку проверьте по актам сверки.")
            if late:
                late.sort(key=lambda r: -r.amount)
                out.append(Draft("ACC-04", "deviation", f"{name}: {len(late)}", "; ".join(f"{r.counterparty or r.employee or r.text[:30]} — {m(r.amount)}" + (f", срок {r.due_date:%d.%m.%Y}" if r.due_date else f", с {r.date:%d.%m.%Y}")
                                 for r in late[:5]) + ".", f"Σ просроченных долгов = {m(total(late))}", total(late), end, [term("долги", late)], ids(late), "high" if kind == "receivable" else "mid", 0.8,
                                 ["оплата не отражена в учёте"], ["Сделать акт сверки с каждым должником"], extra={"kind": kind}))
            nameless = [r for r in rows if not r.counterparty and not r.employee]
            if nameless and total(nameless):
                out.append(Draft("ACC-06", "suspicious", f"Долги без имени: {len(nameless)}", "Не указано, кто должен.", f"Σ = {m(total(nameless))}", total(nameless), None, [term("долги", nameless)], ids(nameless), "mid", 0.6,
                                 [], ["Установить должников"]))
        return out

    # -------------------------------------------------------------------- ocr
    def ocr(self) -> list[Draft]:
        rows = [r for r in self.led.rows]
        self.use("Арифметика журналов и отчётов", rows)
        out = []
        for a in paper.arithmetic(rows):
            if a["ok"]:
                continue
            doubt = bool(a["doubtful_ids"]) or self.led.by_id[a["total_id"]].source == "paper" and self.led.by_id[a["total_id"]].status != "confirmed"
            t = self.led.by_id[a["total_id"]]
            used = [self.led.by_id[i] for i in a["record_ids"]]
            simple = a["scope"] not in ("balance", "guests")
            out.append(Draft(
                "OCR-01", "suspicious" if doubt else "deviation", f"Итог не сходится с суммой строк{f' {t.date:%d.%m.%Y}' if t.date else ''}",
                f"В документе записан итог {m(a['stated'])}, сумма строк ({a['items']}) — {m(a['computed'])}." + (" Возможна ошибка распознавания: часть строк не подтверждена." if doubt else ""),
                a["formula"], abs(a["diff"]) if a["scope"] != "guests" else None, t.date, [term("итог в документе", [t]), term("строки", used, -1)] if simple else [],
                [t.id, *a["record_ids"]][:300], "mid", 0.5 if doubt else 0.85, ["ошибка сложения автора", "ошибка распознавания", "не все строки внесены"], ["Сверить строки с оригиналом"]))
        paper_rows = [r for r in rows if r.source == "paper"]
        if paper_rows:
            d = paper.date_order(paper_rows)
            if d["back"]:
                out.append(Draft("OCR-02", "suspicious", f"Нарушен порядок дат в журнале: {len(d['back'])}", "; ".join(b["text"] for b in d["back"][:5]) + ".", "дата строки < дата предыдущей строки", None, None, [],
                                 list({i for b in d["back"] for i in (b["record_id"], b["previous_id"])}), "mid", 0.6, ["запись внесена задним числом", "дата распознана неверно"], ["Посмотреть оригинал страницы"]))
            if d["gaps"]:
                out.append(Draft("OCR-03", "suspicious", f"Пропуски в датах журнала: {len(d['gaps'])}", "; ".join(f"{g['from']:%d.%m}–{g['to']:%d.%m.%Y} ({g['days']} дн.)" for g in d["gaps"][:6]) + ".",
                                 "нет записей 3 дня подряд и более", None, d["gaps"][0]["from"], [], [], "mid", 0.6, ["предприятие не работало", "не все страницы сфотографированы"], ["Проверить, все ли страницы загружены"]))
        for s in paper.page_similarity(rows)[:10]:
            ra = [r for r in rows if (r.document_id, r.page_id) == s["a"]]
            rb = [r for r in rows if (r.document_id, r.page_id) == s["b"]]
            if ra[0].source == rb[0].source:
                out.append(Draft("OCR-04", "suspicious", "Две страницы почти одинаковы", f"Совпадает {s['similarity'] * 100:.0f}% строк (дата, сумма, наименование). Возможно, одна страница загружена дважды.",
                                 "общие строки ÷ все строки ≥ 60%", None, None, [], ids(ra[:50], rb[:50]), "mid", 0.7, ["два экземпляра одного отчёта"], ["Отклонить лишний документ, чтобы суммы не удвоились"]))
        return out

    # ---------------------------------------------------------------- finance
    def finance(self) -> list[Draft]:
        months = self.led.monthly()
        self.use("Прибыль по месяцам", self.led.primary("sale"), self.led.primary("expense"), self.led.primary("payroll"))
        full, out = [x for x in months if x["complete"]], []
        if not full:
            return self.skip("Финансы: нет месяца, где есть и доходы, и расходы, прибыль рассчитать нельзя.")
        for x in full:
            if x["profit"] < 0:
                out.append(Draft("FIN-01", "deviation", f"Убыток за {month_name(x['key'])}", f"Выручка {m(x['revenue'])}, себестоимость {m(x['cogs'])}, расходы {m(x['opex'])}.",
                                 f"{m(x['revenue'])} − {m(x['cogs'] or 0)} − {m(x['opex'] or 0)}" + (f" − {m(x['writeoffs'])} списания" if self.led.cogs_method == "sales" and x["writeoffs"] else "") + f" = {m(x['profit'])}",
                                 None, None, [], [], "high", 0.8, ["крупная разовая закупка", "сезон"], ["Разобрать крупнейшие расходы месяца"], extra={"loss": str(-x["profit"])}))
        rows = [r for r in self.led.primary("expense") if r.category not in tx.NON_OPERATING] + self.led.primary("payroll")
        keys = [x["key"] for x in full]
        if len(keys) >= 3:
            last, prev = keys[-1], keys[:-1]
            for c, rs in by(rows, lambda r: "salary" if r.kind == "payroll" else r.category).items():
                g = by(rs, lambda r: month_key(r.date))
                if last not in g or sum(k in g for k in prev) < 2:
                    continue
                base = sum((total(g[k]) for k in prev if k in g), D0) / sum(k in g for k in prev)
                cur = total(g[last])
                if base > 0 and cur > base * (1 + self.t("cost_growth_pct") / 100) and cur - base > self.t("cash_tolerance"):
                    out.append(Draft("FIN-02", "deviation", f"{tx.EXPENSE_CATEGORIES.get(c, c)}: рост на {cur / base * 100 - 100:.0f}%, {month_name(last)}", f"В среднем раньше {m(base.quantize(Decimal(1)))} в месяц, {month_name(last)} — {m(cur)}.",
                                     f"{m(cur)} − {m(base.quantize(Decimal('0.01')))} = {m(cur - base)}", cur - base, max(r.date for r in g[last]),
                                     [term(month_name(last), g[last])] + [term("среднее раньше", [r for k in prev for r in g.get(k, [])], -1, "amount", Decimal(1) / sum(k in g for k in prev))], ids(g[last]), "mid", 0.75,
                                     ["сезонное отопление или разовый платёж", "оплата за несколько месяцев"], ["Проверить счета за месяц"], extra={"category": c}))
                gone = [k for k in keys if k not in g]
                if gone and len(g) / len(keys) >= 0.6 and c not in ("unclassified_out", "other_out", "repair"):
                    out.append(Draft("FIN-03", "suspicious", f"Нет регулярного расхода «{tx.EXPENSE_CATEGORIES.get(c, c)}»: {', '.join(month_name(k) for k in gone)}", "В остальные месяцы эта статья есть. Возможно, расход не записан, и прибыль завышена.",
                                     "месяцы периода − месяцы с этой статьёй", None, None, [], [], "mid", 0.65, ["оплата вперёд за несколько месяцев"], ["Запросить счёт за пропущенный месяц"]))
        own = [r for r in self.led.primary("expense") if r.category == "owner"]
        if own:
            out.append(Draft("FIN-04", "deviation", f"Изъятия собственника: {m(total(own))}", "Не входят в расходы и прибыль, но уменьшают деньги бизнеса.", f"Σ = {m(total(own))}", total(own), None, [term("изъятия", own)], ids(own), "low", 0.9, [],
                             ["Зафиксировать правила изъятия денег"]))
        return out


RUNNERS = {"cash": "cash", "stock": "stock", "foodcost": "foodcost", "purchase": "purchase", "hr": "hr", "sales": "sales", "fraud": "fraud",
           "accounting": "accounting", "ocr": "ocr", "finance": "finance"}
