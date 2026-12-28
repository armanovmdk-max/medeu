"""Deterministic financial engine: from records to profit and loss.

Rules
* only confirmed records are counted unless the audit asks for a preliminary view;
* one operation often exists in several sources (iiko, 1C, notebook). For each
  day (sales) or month (costs) ONE primary source is used; the others serve for
  reconciliation. Nothing is counted twice;
* a report "for the whole month" (flag period_sum) is used only where there are no
  detailed records: it is the same money written once more;
* a cash book without separate sales is the only trace of revenue: money put into the
  desk is shown as an estimate, never mixed with real sales of the same month;
* a missing value is None, never 0;
* profit is stated only for months that have both revenue and costs;
* every number keeps the ids of the records it was made of.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select

from audit.db.models import Business, Connection, Document, Record
from audit.db.session import session_scope
from audit.engine import taxonomy as tx
from audit.engine.values import base_unit, norm_name, plural

D0 = Decimal(0)
SALES_PRIORITY = ("iiko", "pos", "1c", "file", "paper")
COST_PRIORITY = ("1c", "iiko", "pos", "file", "paper", "bank")
_COLS = ("id", "document_id", "page_id", "row", "source", "kind", "date", "time", "amount", "qty", "unit", "price", "cost", "item",
         "parent_item", "category", "counterparty", "employee", "branch", "doc_number", "payment", "guests", "due_date",
         "total_scope", "text", "confidence", "flags", "status", "manual")


@dataclass(slots=True)
class Row:
    id: int
    document_id: int
    page_id: int | None
    row: int
    source: str
    kind: str
    date: date | None
    time: str | None
    amount: Decimal | None
    qty: Decimal | None
    unit: str | None
    price: Decimal | None
    cost: Decimal | None
    item: str | None
    parent_item: str | None
    category: str | None
    counterparty: str | None
    employee: str | None
    branch: str | None
    doc_number: str | None
    payment: str | None
    guests: int | None
    due_date: date | None
    total_scope: str | None
    text: str
    confidence: float | None
    flags: list[str]
    status: str
    manual: bool

    @property
    def whole(self) -> bool:
        """The sum of a whole month, not one operation."""
        return "period_sum" in self.flags


@dataclass(frozen=True)
class Scope:
    business_id: int
    date_from: date | None = None
    date_to: date | None = None
    branches: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    include_unconfirmed: bool = False
    category: str | None = None
    supplier: str | None = None
    employee: str | None = None


_BALANCE_KINDS = {"note", "recipe", "action", "stock_book", "stock_fact", "stock_diff", "receivable", "payable", "acc_debit", "acc_credit", "acc_end"}


def by_month(rows: Iterable[Any]) -> dict[str, list[Any]]:
    g: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        g[month_key(r.date)].append(r)
    return g


def money(v: Decimal | None) -> Decimal | None:
    return None if v is None else v.quantize(Decimal("0.01"))


def total(rows: Iterable[Row], f: str = "amount") -> Decimal | None:
    """Sum of known values; None when nothing is known."""
    vals = [v for r in rows if (v := getattr(r, f)) is not None]
    return sum(vals, D0) if vals else None


def month_key(d: date) -> str:
    return f"{d:%Y-%m}"


MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")


def month_name(k: str) -> str:
    """2026-11 → ноябрь 2026"""
    return f"{MONTHS[int(k[5:7]) - 1]} {k[:4]}"


def short(v: Decimal) -> str:
    """3.0 → 3, 2.48 → 2,5"""
    return f"{v:.1f}".removesuffix(".0").replace(".", ",")


def week_key(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def bucket(d: date, step: str) -> str:
    return d.isoformat() if step == "day" else week_key(d) if step == "week" else month_key(d)


@dataclass
class Metric:
    key: str
    label: str
    value: Decimal | None = None
    status: str = "none"  # actual | partial | estimate | none
    unit: str = "money"
    formula: str = ""
    parts: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "value": None if self.value is None else float(self.value),
                "status": self.status, "unit": self.unit, "formula": self.formula, "parts": self.parts,
                "warnings": self.warnings, "records": len(self.rows)}


class Ledger:
    def __init__(self, rows: list[Row], profile: dict[str, Any] | None = None, excluded: int = 0, snapshots: dict[int, bool] | None = None):
        self.rows = rows
        self.by_id = {r.id: r for r in rows}
        self.profile = profile or {}
        self.excluded = excluded  # unconfirmed rows left out
        self.snapshots = snapshots or {}  # documents with balances of a whole system: is it the last one
        self._kinds: dict[str, list[Row]] = defaultdict(list)
        for r in rows:
            self._kinds[r.kind].append(r)
        self.fixed = set(self.profile.get("fixed_categories") or tx.DEFAULT_FIXED)
        self.sales_priority = tuple(self.profile.get("sales_priority") or SALES_PRIORITY)
        self.cost_priority = tuple(self.profile.get("cost_priority") or COST_PRIORITY)
        self.overlaps: list[dict[str, Any]] = []
        self._cache: dict[str, list[Row]] = {}
        self._desk: list[Row] | None = None
        self.from_desk: set[str] = set()  # months where revenue is known from the cash book only

    # ---------- selection ----------
    def of(self, *kinds: str) -> list[Row]:
        return [r for k in kinds for r in self._kinds.get(k, [])]

    def _pick(self, rows: list[Row], priority: tuple[str, ...], key) -> list[Row]:  # noqa: ANN001
        groups: dict[Any, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
        for r in rows:
            if r.date and r.amount is not None:
                groups[(key(r.date), r.branch)][r.source].append(r)
        # a source without branches covers the whole business for that period
        out: list[Row] = []
        rank = {s: i for i, s in enumerate(priority)}
        by_period: dict[Any, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
        for (p, _), src in groups.items():
            for s, rs in src.items():
                by_period[p][s] += rs
        for p, src in by_period.items():
            best = min(src, key=lambda s: rank.get(s, 99))
            out += self._drop_same_data(p, src[best])
            if (known := {r.branch for r in src[best]}) and None not in known:
                for s in sorted((s for s in src if s != best), key=lambda s: rank.get(s, 99)):
                    extra = [r for r in src[s] if r.branch and r.branch not in known]
                    known |= {r.branch for r in extra}
                    out += extra
        return out

    def _drop_same_data(self, period: Any, rows: list[Row]) -> list[Row]:
        """Two exports of one source with equal sums are the same data in different detail."""
        docs: dict[int, list[Row]] = defaultdict(list)
        for r in rows:
            docs[r.document_id].append(r)
        if len(docs) < 2:
            return rows
        kept: list[tuple[Decimal, list[Row]]] = []
        for doc_id, rs in sorted(docs.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            s = total(rs) or D0
            twin = None
            for ks, krs in kept:
                if rs[0].source == "paper":
                    same = len(rs) >= 2 and sorted(r.amount for r in rs) == sorted(r.amount for r in krs)
                else:
                    same = s != 0 and abs(ks - s) <= abs(ks) * Decimal("0.005") and {r.branch for r in rs} & (
                        {r.branch for r in krs} | {None})
                if same:
                    twin = krs[0].document_id
                    break
            if twin is None:
                kept.append((s, rs))
            else:
                note = {"period": str(period), "document_id": doc_id, "same_as": twin, "amount": s, "kind": rs[0].kind}
                if note not in self.overlaps:
                    self.overlaps.append(note)
        return [r for _, rs in kept for r in rs]

    def only(self, source: str) -> Ledger:
        """The same data as one source sees it."""
        return Ledger([r for r in self.rows if r.source == source], self.profile, snapshots=self.snapshots)

    def primary(self, group: str) -> list[Row]:
        """Rows of one group from the primary source of each period."""
        if group in self._cache:
            return self._cache[group]
        if group in ("sale", "refund", "void", "discount"):
            rows = self._sales(group)
        else:
            rows = self.of(group)
            if group == "payroll":
                rows = rows + [r for r in self.of("expense") + self._desk_costs() if r.category == "salary"]
            elif group == "purchase":
                rows = rows + [r for r in self.of("expense") + self._desk_costs() if r.category == "purchases"]
            elif group == "expense":
                rows = [r for r in rows + self._desk_costs() if r.category not in ("salary", "purchases")]
            rows = self._costs(group, rows)
        self._cache[group] = rows
        return rows

    def _costs(self, group: str, rows: list[Row]) -> list[Row]:
        """Detailed records first; a monthly sheet adds only the lines that are not written anywhere else."""
        out = self._pick([r for r in rows if not r.whole], self.cost_priority, month_key)
        def line(r: Row) -> tuple:
            return month_key(r.date), r.category if group == "expense" else None

        have: dict[Any, Decimal] = defaultdict(lambda: D0)
        places: dict[Any, set[str | None]] = defaultdict(set)
        for r in out:
            have[line(r)] += r.amount
            places[line(r)].add(r.branch)
        lines: dict[Any, list[Row]] = defaultdict(list)
        for r in rows:
            if not r.whole or not r.date or r.amount is None:
                continue
            if (k := line(r)) in have and (r.branch is None or None in places[k] or r.branch in places[k]):
                self._note(k[0], r, have[k])
            else:  # "other" costs of two sheets are the same money only when they have the same name
                lines[(*k, norm_name((r.item or r.text or "").split(" · ")[0]) if r.category in (None, "other_out", "unclassified_out") else None)].append(r)
        for rs in lines.values():
            out += self._one_summary(rs, self.cost_priority)
        return out

    def _sales(self, group: str) -> list[Row]:
        daily = self._pick([r for r in self.of(group) if not r.whole], self.sales_priority, lambda d: d)
        whole = by_month([r for r in self.of(group) if r.whole and r.date and r.amount is not None])
        days = by_month(daily)
        for k, rs in whole.items():
            rs = self._one_summary(rs)
            have, stated = total(days.get(k, [])), total(rs) or D0
            if have is not None and (len({r.date for r in days[k]}) >= 20 or have >= stated * Decimal("0.9")):
                self._note(k, rs[0], have, stated)
                continue
            if have is not None:  # only a few days of this month are recorded: the monthly report is more complete
                self._note(k, days[k][0], stated, have)
            days[k] = rs
        rows = [r for k in sorted(days) for r in days[k]]
        if group == "sale":
            known = set(days)
            desk = [r for r in self.of("cash_in") if r.date and r.amount is not None and month_key(r.date) not in known]
            self.from_desk = {month_key(r.date) for r in desk}
            rows += self._pick(desk, self.sales_priority, lambda d: d)
        return rows

    def _one_summary(self, rows: list[Row], priority: tuple[str, ...] | None = None) -> list[Row]:
        """Several reports about one month repeat each other: the most detailed one of the best source is used."""
        docs: dict[Any, list[Row]] = defaultdict(list)
        for r in rows:
            docs[(r.document_id, r.branch)].append(r)
        rank = {s: i for i, s in enumerate(priority or self.sales_priority)}
        out: dict[Any, list[Row]] = {}
        for (_, br), rs in sorted(docs.items(), key=lambda kv: (rank.get(kv[1][0].source, 99), -len(kv[1]), str(kv[0]))):
            if br not in out and not (None in out or (br is None and out)):
                out[br] = rs
            else:
                self._note(month_key(rs[0].date), rs[0], total(next(iter(out.values()))) or D0, total(rs) or D0)
        return [r for rs in out.values() for r in rs]

    def _note(self, month: str, r: Row, used: Decimal, stated: Decimal | None = None) -> None:
        note = {"period": month, "document_id": r.document_id, "same_as": None, "amount": r.amount if stated is None else stated, "used": used, "kind": r.kind, "category": r.category}
        if note not in self.overlaps:
            self.overlaps.append(note)

    def _desk_costs(self) -> list[Row]:
        """Money taken from the desk in months where no costs are recorded at all."""
        if self._desk is None:
            known = {month_key(r.date) for r in self.of("expense", "payroll", "purchase") if r.date}
            self._desk = [replace(r, category=tx.classify_expense(r.category, r.text, r.item, r.counterparty) or "unclassified_out")
                          for r in self.of("cash_out") if r.date and r.amount is not None and month_key(r.date) not in known]
        return self._desk

    def sold_items(self) -> list[Row]:
        """Sales by goods. The primary source of revenue often has only daily sums: then another source tells what was sold."""
        if "items" not in self._cache:
            out: list[Row] = []
            good = by_month([r for r in self.primary("sale") if r.item and r.qty is not None])
            spare = by_month([r for r in self.of("sale") if r.item and r.qty is not None and r.date and r.amount is not None])
            for k in sorted(set(good) | set(spare)):
                if k in good:
                    out += good[k]
                    continue
                rs = [r for r in spare[k] if not r.whole]
                out += self._pick(rs, self.sales_priority, lambda d: d) if rs else self._one_summary(spare[k])
            self._cache["items"] = out
        return self._cache["items"]

    @property
    def days(self) -> list[date]:
        """Days with operations. The day of a balance is not one of them, a monthly sum covers its month."""
        ops = {r.date for r in self.rows if r.date and r.kind not in _BALANCE_KINDS}
        ops |= {r.date.replace(day=1) for r in self.rows if r.date and r.whole and r.kind not in _BALANCE_KINDS}
        return sorted(ops or {r.date for r in self.rows if r.date and r.kind not in ("note", "recipe") and r.document_id not in self.snapshots})

    # ---------- stock value ----------
    def stock_value(self) -> tuple[tuple[date, Decimal] | None, tuple[date, Decimal] | None]:
        """Value of goods at the first and the last inventory (two different dates are required)."""
        by_day: dict[date, Decimal] = defaultdict(lambda: D0)
        for r in self.of("stock_fact"):
            if r.date and r.amount is not None:
                by_day[r.date] += r.amount
        ds = sorted(by_day)
        return ((ds[0], by_day[ds[0]]), (ds[-1], by_day[ds[-1]])) if len(ds) >= 2 else (None, None)

    def latest_stock(self) -> list[Row]:
        """Goods by the books on the last known day, from one source: two systems often keep the same goods."""
        src: dict[str, list[Row]] = defaultdict(list)
        for r in self.of("stock_book"):
            if r.date and self.snapshots.get(r.document_id) is not False:
                src[r.source].append(r)
        rank = {s: i for i, s in enumerate(self.cost_priority)}
        for s in sorted(src, key=lambda s: (all(r.amount is None for r in src[s]), rank.get(s, 99))):
            if live := [r for r in src[s] if r.document_id in self.snapshots]:
                return live
            last = max(r.date for r in src[s])
            return [r for r in src[s] if r.date == last]
        return []

    def latest_accounts(self, role: str) -> list[Row]:
        """Balances of accounting accounts of one role from the last trial balance."""
        rows = [r for r in self.of("acc_end") if r.date and tx.account_role(r.doc_number) == role]
        if not rows:
            return []
        last = max(r.date for r in rows)
        doc = max(r.document_id for r in rows if r.date == last)
        return [r for r in rows if r.date == last and r.document_id == doc]

    def _covers_period(self, first: date, last: date, slack: int = 5) -> bool:
        """Two inventories describe the period only when they stand at its edges."""
        ds = [d for r in self.primary("sale") for d in ((r.date, r.date.replace(day=1)) if r.whole else (r.date,))]
        return bool(ds) and (first - min(ds)).days <= slack and (max(ds) - last).days <= slack

    # ---------- profit and loss ----------
    def metrics(self) -> dict[str, Metric]:
        cat = tx.EXPENSE_CATEGORIES
        out: dict[str, Metric] = {}

        def put(key: str, label: str, value: Decimal | None, formula: str, rows: list[Row], status: str = "actual",
                parts: list | None = None, warnings: list[str] | None = None, unit: str = "money") -> Metric:
            m = Metric(key, label, money(value) if unit == "money" else value, status if value is not None else "none", unit,
                       formula, parts or [], warnings or [], rows)
            out[key] = m
            return m

        def part(label: str, v: Decimal | None, rows: list[Row], sign: str = "+") -> dict[str, Any]:
            return {"label": label, "value": None if v is None else float(v), "sign": sign, "records": len(rows)}

        sales, refunds, discounts = self.primary("sale"), self.primary("refund"), self.primary("discount")
        voids, writeoffs = self.primary("void"), self.primary("writeoff")
        payroll, expense, purchase = self.primary("payroll"), self.primary("expense"), self.primary("purchase")
        opex = [r for r in expense if r.category not in tx.NON_OPERATING]
        gross, ref = total(sales), total(refunds)
        revenue = None if gross is None else gross - (ref or D0)
        src = sorted({r.source for r in sales})
        desk = [r for r in sales if r.kind == "cash_in"]
        put("revenue", "Общая выручка", revenue, "Σ продаж − Σ возвратов" if len(desk) < len(sales) or not sales else "Σ прихода кассы − Σ возвратов", sales + refunds,
            "estimate" if desk else "actual",
            parts=[part("Продажи", total([r for r in sales if r.kind != "cash_in"]), [r for r in sales if r.kind != "cash_in"]), *([part("Приход кассы", total(desk), desk)] if desk else []),
                   part("Возвраты", ref, refunds, "−")],
            warnings=([] if refunds or gross is None else ["Данных о возвратах нет: выручка показана без их вычета."])
            + (["Продажи отдельно не записаны: выручкой считается приход кассы (" + ", ".join(month_name(k) for k in sorted(self.from_desk)) + "). В него могли войти размен, займы и предоплаты."] if desk else []))
        out["revenue"].parts += [{"label": f"источник: {tx.SOURCES.get(s, s)}", "value": float(total(
            [r for r in sales if r.source == s]) or 0), "sign": "", "records": sum(r.source == s for r in sales)} for s in src
        ] if len(src) > 1 else []

        # cost of goods sold: three methods from exact to approximate
        costed = [r for r in sales if r.cost is not None]
        op, cl = self.stock_value()
        pur_sum = total(purchase)
        method = "none"
        share = Decimal(len(costed)) / len(sales) if sales else D0
        if costed and share >= Decimal("0.8"):
            method = "sales"
            put("cogs", "Себестоимость", total(costed, "cost"), "Σ себестоимости проданных позиций", costed,
                "actual" if share == 1 else "partial",
                warnings=[] if share == 1 else [f"Себестоимость указана только в {len(costed)} из {len(sales)} строк продаж."])
        elif op and cl and pur_sum is not None and self._covers_period(op[0], cl[0]):
            method = "inventory"
            put("cogs", "Себестоимость", op[1] + pur_sum - cl[1],
                "остатки на начало + закупки − остатки на конец", purchase + self.of("stock_fact"), "estimate",
                parts=[part(f"Остатки {op[0]:%d.%m.%Y}", op[1], []), part("Закупки", pur_sum, purchase),
                       part(f"Остатки {cl[0]:%d.%m.%Y}", cl[1], [], "−")])
        elif pur_sum is not None:
            method = "purchases"
            put("cogs", "Себестоимость", pur_sum, "≈ сумма закупок за период", purchase, "estimate",
                warnings=["Нет себестоимости продаж и двух инвентаризаций: закупки приняты за себестоимость. "
                          "Если склад вырос, прибыль занижена, если уменьшился — завышена."])
        else:
            put("cogs", "Себестоимость", None, "нет данных о себестоимости и закупках", [])
        self.cogs_method = method

        cogs = out["cogs"].value
        put("gross_profit", "Валовая прибыль", None if revenue is None or cogs is None else revenue - cogs,
            "выручка − себестоимость", out["revenue"].rows + out["cogs"].rows, out["cogs"].status,
            parts=[part("Выручка", revenue, out["revenue"].rows), part("Себестоимость", cogs, out["cogs"].rows, "−")])

        by_cat: dict[str, list[Row]] = defaultdict(list)
        for r in opex:
            by_cat[r.category or "unclassified_out"].append(r)
        if payroll:
            by_cat["salary"] = payroll
        fixed = [r for c, rs in by_cat.items() if c in self.fixed for r in rs]
        variable = [r for c, rs in by_cat.items() if c not in self.fixed for r in rs]

        def cats(rows: list[Row]) -> list[dict[str, Any]]:
            g: dict[str, list[Row]] = defaultdict(list)
            for r in rows:
                g["salary" if r.kind == "payroll" else (r.category or "unclassified_out")].append(r)
            return sorted((part(cat.get(c, c), total(rs), rs) for c, rs in g.items()), key=lambda p: -(p["value"] or 0))

        costs = opex + payroll
        out_desk = any(r.kind == "cash_out" for r in costs)
        put("opex", "Операционные расходы", total(costs), "Σ расходов + Σ зарплаты (без закупок и изъятий собственника)", costs, "estimate" if out_desk else "actual",
            parts=cats(costs), warnings=["Расходы отдельно не записаны: взяты выдачи из кассы. Безналичных расходов здесь нет."] if out_desk else [])
        put("fixed", "Постоянные расходы", total(fixed), "Σ по постоянным статьям: " + ", ".join(
            cat.get(c, c).lower() for c in sorted(self.fixed)), fixed, parts=cats(fixed))
        put("variable", "Переменные расходы", total(variable), "Σ остальных статей (без себестоимости)", variable, parts=cats(variable))
        put("payroll", "Зарплатные расходы", total(payroll), "Σ выплат сотрудникам", payroll)
        put("rent", "Аренда", total(by_cat.get("rent", [])), "Σ расходов по статье «Аренда»", by_cat.get("rent", []))
        util = [r for c in tx.UTILITIES for r in by_cat.get(c, [])]
        put("utilities", "Коммунальные расходы", total(util), "Σ электроэнергия + вода + газ + коммунальные", util, parts=cats(util))
        put("writeoffs", "Списания", total(writeoffs), "Σ списаний по себестоимости", writeoffs)
        put("refunds", "Возвраты", ref, "Σ возвратов", refunds)
        put("discounts", "Скидки", total(discounts), "Σ предоставленных скидок", discounts)
        put("voids", "Отмены", total(voids), "Σ отменённых позиций и чеков", voids)
        put("purchases", "Закупки", pur_sum, "Σ приходных накладных", purchase)

        months = self.monthly(method)
        full = [m for m in months if m["complete"]]
        fr = [r for r in out["revenue"].rows + out["cogs"].rows + costs
              + (writeoffs if method == "sales" else []) if r.date and month_key(r.date) in {m["key"] for m in full}]
        net = sum((m["profit"] for m in full), D0) if full else None
        warn = []
        if (skipped := [m["key"] for m in months if not m["complete"]]) and full:
            warn.append("Не вошли месяцы без доходов или без расходов: " + ", ".join(skipped))
        if full and cogs is None and not self.profile.get("no_cogs"):
            warn.append("Себестоимость неизвестна: реальная прибыль может быть ниже.")
        f = "выручка − себестоимость − операционные расходы" + (" − списания" if method == "sales" else "")
        put("net_profit", "Чистая прибыль", net, f + " (по месяцам, где есть и доходы, и расходы)", fr,
            "partial" if warn else ("estimate" if method in ("purchases", "inventory") or desk or out_desk else "actual"), warnings=warn,
            parts=[{"label": m["key"], "value": float(m["profit"]), "sign": "+", "records": 0} for m in full])
        full_rev = sum((m["revenue"] for m in full), D0)
        put("margin", "Рентабельность", (net / full_rev * 100).quantize(Decimal("0.1")) if net is not None and full_rev else None,
            "чистая прибыль ÷ выручка тех же месяцев × 100%", fr, out["net_profit"].status, unit="pct")

        for key, kind, lab in (("receivable", "receivable", "Дебиторская задолженность"),
                               ("payable", "payable", "Кредиторская задолженность")):
            snap = self.latest_debts(kind)
            if snap or not (acc := self.latest_accounts(kind)):
                put(key, lab, total(snap), "Σ последних известных остатков долга по каждому контрагенту", snap)
            else:
                v = total(acc) or D0
                put(key, lab, max(v if kind == "receivable" else -v, D0), "сальдо счетов расчётов по бухгалтерии на конец периода: " + ", ".join(sorted({r.doc_number or "" for r in acc})), acc,
                    warnings=["Долги известны только общей суммой. Кто должен, видно в ведомости по этому счёту с контрагентами."])

        goods = self.latest_stock()
        priced, by_price, prices = [r for r in goods if r.amount is not None], [], self.avg_price()
        for r in goods:  # a list of quantities is valued at the average purchase price
            if r.amount is None and r.qty is not None and (p := prices.get((norm_name(r.item), base_unit(r.unit)[0]))) is not None:
                by_price.append((r, r.qty * base_unit(r.unit)[1] * p))
        if not goods and (acc := self.latest_accounts("stock")):
            goods = priced = acc
        known, unknown = len(priced) + len(by_price), len(goods) - len(priced) - len(by_price)
        v_priced, v_price = total(priced), sum((v for _, v in by_price), D0) if by_price else None
        put("stock", "Остатки товара по учёту", None if v_priced is None and v_price is None else (v_priced or D0) + (v_price or D0), "Σ стоимости остатков на последнюю известную дату" + (f" ({max(r.date for r in goods):%d.%m.%Y})" if goods else ""), goods,
            "partial" if unknown else "estimate" if by_price else "actual",
            [part(t, v, rs) for t, v, rs in (("Стоимость из источника", v_priced, priced), ("Количество × средняя закупочная цена", v_price, [r for r, _ in by_price])) if rs] if by_price else None,
            ([f"{plural(len(by_price), 'позиция оценена', 'позиции оценены', 'позиций оценены')} по средней закупочной цене: источник прислал только количество."] if by_price else [])
            + ([f"Стоимость известна у {known} из {len(goods)} позиций."] if unknown and known else [])
            + (["Источник прислал количество без стоимости, закупочных цен этих товаров тоже нет."] if goods and not known else []))

        ci, co, dep = self.of("cash_in"), self.of("cash_out"), self.of("cash_deposit")
        bi, bo = self.of("bank_in"), self.of("bank_out")
        if ci or co or bi or bo:
            v = (total(ci) or D0) - (total(co) or D0) - (total(dep) or D0) + (total(bi) or D0) - (total(bo) or D0)
            put("cash_flow", "Денежный поток", v, "касса (приход − расход − инкассация) + банк (поступления − списания)",
                ci + co + dep + bi + bo, "actual" if (ci or co) and (bi or bo) else "partial",
                parts=[part("Касса: приход", total(ci), ci), part("Касса: расход", total(co), co, "−"),
                       part("Инкассация", total(dep), dep, "−"), part("Банк: поступления", total(bi), bi),
                       part("Банк: списания", total(bo), bo, "−")],
                warnings=[] if (ci or co) and (bi or bo) else ["Есть данные только " + ("банка." if bi or bo else "кассы.")])
        elif revenue is not None and (costs or purchase):
            own = [r for r in expense if r.category in tx.NON_OPERATING]
            v = revenue - (total(costs) or D0) - (pur_sum or D0) - (total(own) or D0)
            put("cash_flow", "Денежный поток", v, "выручка − расходы − зарплата − закупки − изъятия (кассы и банка нет)",
                out["revenue"].rows + costs + purchase + own, "estimate")
        else:
            put("cash_flow", "Денежный поток", None, "нет данных кассы и банка", [])

        guests = [r for r in self.of("sale", "visits") if r.guests is not None]
        g_days = {r.date for r in guests}
        g = sum(r.guests for r in guests)
        rev_g = total([r for r in sales if r.date in g_days])
        put("guests", "Гости", Decimal(g) if guests else None, "Σ гостей", guests, unit="int")
        put("avg_check", "Средний чек на гостя", rev_g / g if g and rev_g is not None else None,
            "выручка дней с учётом гостей ÷ число гостей", guests)
        return out

    cogs_method: str = "none"

    def monthly(self, method: str | None = None) -> list[dict[str, Any]]:
        if method is None:
            self.metrics()
            method = self.cogs_method
        acc: dict[str, dict[str, Decimal | None]] = defaultdict(
            lambda: {"revenue": None, "cogs": None, "opex": None, "writeoffs": None})

        def add(k: str, f: str, v: Decimal | None) -> None:
            if v is not None:
                acc[k][f] = (acc[k][f] or D0) + v

        for r in self.primary("sale"):
            add(month_key(r.date), "revenue", r.amount)
            if method == "sales":
                add(month_key(r.date), "cogs", r.cost)
        for r in self.primary("refund"):
            add(month_key(r.date), "revenue", -r.amount)
        for r in self.primary("expense") + self.primary("payroll"):
            if r.category not in tx.NON_OPERATING:
                add(month_key(r.date), "opex", r.amount)
        if method in ("purchases", "inventory"):
            for r in self.primary("purchase"):
                add(month_key(r.date), "cogs", r.amount)
        for r in self.primary("writeoff"):
            add(month_key(r.date), "writeoffs", r.amount)
        out = []
        for k in sorted(acc):
            a = acc[k]
            complete = a["revenue"] is not None and (a["opex"] is not None or a["cogs"] is not None)
            costs = (a["cogs"] or D0) + (a["opex"] or D0) + ((a["writeoffs"] or D0) if method == "sales" else D0)
            out.append({"key": k, **a, "complete": complete, "profit": a["revenue"] - costs if complete else None})
        if method == "inventory" and out:  # the change of stock belongs to the whole period: put it into the last month
            op, cl = self.stock_value()
            last = [m for m in out if m["complete"]]
            if op and cl and last:
                last[-1]["cogs"] = (last[-1]["cogs"] or D0) + op[1] - cl[1]
                last[-1]["profit"] -= op[1] - cl[1]
        return out

    def latest_debts(self, kind: str) -> list[Row]:
        """Last known debts. Balances of a whole system replace its earlier ones completely:
        who is not there any more has paid. Other documents replace only the names they mention."""
        best: dict[str, list[Row]] = {}
        live: dict[str, list[Row]] = defaultdict(list)
        for r in self.of(kind):
            if r.date and r.amount is not None:
                k = norm_name(r.counterparty) or f"#{r.id}"
                if (last := self.snapshots.get(r.document_id)) is not None:
                    if last:
                        live[k].append(r)
                    continue
                cur = best.get(k)
                if not cur or r.date > cur[0].date:
                    best[k] = [r]
                elif r.date == cur[0].date and r.document_id == cur[0].document_id:
                    cur.append(r)
        for k, rs in live.items():
            if k not in best or best[k][0].date <= max(r.date for r in rs):
                best[k] = rs
        return [r for rs in best.values() for r in rs]

    # ---------- series and breakdowns ----------
    def series(self, step: str = "day") -> list[dict[str, Any]]:
        acc: dict[str, dict[str, Any]] = {}

        def add(d: date, f: str, v: Decimal | int | None) -> None:
            if v is not None:
                b = acc.setdefault(bucket(d, step), {"from": d, "to": d})
                b["from"], b["to"] = min(b["from"], d), max(b["to"], d)
                b[f] = b.get(f, 0) + v

        for f, rows, sign in (("revenue", self.primary("sale"), 1), ("revenue", self.primary("refund"), -1),
                              ("expenses", [r for r in self.primary("expense") if r.category not in tx.NON_OPERATING], 1),
                              ("expenses", self.primary("payroll"), 1), ("purchases", self.primary("purchase"), 1),
                              ("writeoffs", self.primary("writeoff"), 1), ("refunds", self.primary("refund"), 1),
                              ("discounts", self.primary("discount"), 1)):
            for r in rows:
                if step == "month" or not r.whole:  # the sum of a month is not the revenue of its last day
                    add(r.date, f, sign * r.amount)
        for r in self.of("sale", "visits"):
            if r.date and r.guests is not None:
                add(r.date, "guests", r.guests)
        out = []
        for k in sorted(acc):
            b = acc[k]
            vals = {f: float(b[f]) if f in b else None for f in
                    ("revenue", "expenses", "purchases", "writeoffs", "refunds", "discounts", "guests")}
            costs = [vals["expenses"], vals["purchases"]]
            vals["profit"] = vals["revenue"] - sum(c or 0 for c in costs) if vals["revenue"] is not None and any(
                c is not None for c in costs) else None
            out.append({"key": k, "from": b["from"].isoformat(), "to": b["to"].isoformat(), **vals})
        return out

    def breakdown(self, group: str, by: str, limit: int = 12) -> list[dict[str, Any]]:
        rows = self.sold_items() or self.primary(group) if (group, by) == ("sale", "item") else self.primary(group) if group != "costs" else [
            r for r in self.primary("expense") + self.primary("payroll")]
        g: dict[str, list[Row]] = defaultdict(list)
        names: dict[str, str] = {}
        for r in rows:
            v = ("salary" if r.kind == "payroll" else r.category) if by == "category" else getattr(r, by)
            k = norm_name(v) if by in ("item", "counterparty", "employee") else (v or "")
            g[k].append(r)
            names.setdefault(k, v or "не указано")
        out = []
        for k, rs in g.items():
            name = tx.EXPENSE_CATEGORIES.get(names[k]) or tx.INCOME_CATEGORIES.get(names[k]) or names[k]
            c = total(rs, "cost")
            out.append({"key": names[k] if k else "", "name": name, "value": float(total(rs) or 0), "records": len(rs),
                        "qty": float(total(rs, "qty") or 0), "cost": None if c is None else float(c)})
        out.sort(key=lambda x: -x["value"])
        if len(out) > limit:
            rest = out[limit:]
            out = out[:limit] + [{"key": None, "name": f"Остальные ({len(rest)})", "value": sum(x["value"] for x in rest),
                                  "records": sum(x["records"] for x in rest), "qty": 0, "cost": None}]
        return out

    # ---------- reconciliation of sources ----------
    def avg_price(self) -> dict[tuple[str, str | None], Decimal]:
        """Weighted purchase price per base unit."""
        acc: dict[tuple, list[Decimal]] = defaultdict(lambda: [D0, D0])
        for r in self.of("purchase"):
            if r.item and r.qty and r.qty > 0 and r.amount is not None:
                u, k = base_unit(r.unit)
                a = acc[(norm_name(r.item), u)]
                a[0] += r.amount
                a[1] += r.qty * k
        return {k: a / q for k, (a, q) in acc.items() if q}

    def daily_by_source(self, kinds: tuple[str, ...] = ("sale",)) -> dict[date, dict[str, Decimal]]:
        out: dict[date, dict[str, Decimal]] = defaultdict(dict)
        g: dict[tuple[date, str], list[Row]] = defaultdict(list)
        for r in self.of(*kinds):
            if r.date and r.amount is not None and not r.whole:
                g[(r.date, r.source)].append(r)
        for (d, s), rs in g.items():
            out[d][s] = total(self._drop_same_data(d, rs)) or D0
        return out

    def coverage(self) -> dict[str, Any]:
        """What the data covers: shown to the user and to every agent."""
        kinds = {k: {"records": len(v), "sources": sorted({r.source for r in v}),
                     "from": min((r.date for r in v if r.date), default=None),
                     "to": max((r.date for r in v if r.date), default=None),
                     "documents": len({r.document_id for r in v})} for k, v in self._kinds.items() if v}
        ds = self.days
        sale_days = {r.date for r in self.primary("sale") if not r.whole}
        cal = (ds[-1] - ds[0]).days + 1 if ds else 0
        return {"kinds": kinds, "from": ds[0] if ds else None, "to": ds[-1] if ds else None, "calendar_days": cal, "monthly_sums": sorted({month_key(r.date) for r in self.primary("sale") if r.whole}),
                "monthly_costs": sorted({month_key(r.date) for k in ("expense", "payroll", "purchase") for r in self.primary(k) if r.whole}),
                "sale_days": len(sale_days), "records": len(self.rows), "excluded_unconfirmed": self.excluded,
                "missing": [k for k in ("sale", "expense", "payroll", "purchase", "stock_fact", "recipe", "writeoff", "refund",
                                        "cash_close", "bank_in", "shift", "receivable") if k not in kinds]}


def load(scope: Scope) -> Ledger:
    cols = [getattr(Record, c) for c in _COLS]
    q = select(*cols).join(Document, Document.id == Record.document_id).where(
        Record.business_id == scope.business_id, Record.status != "rejected", Document.status != "rejected")
    if scope.date_from:
        q = q.where(or_(Record.date >= scope.date_from, Record.date.is_(None)))
    if scope.date_to:
        q = q.where(or_(Record.date <= scope.date_to, Record.date.is_(None)))
    if scope.branches:
        q = q.where(or_(Record.branch.in_(scope.branches), Record.branch.is_(None)))
    if scope.sources:
        q = q.where(Record.source.in_(scope.sources))
    if scope.category:
        q = q.where(Record.category == scope.category)
    if scope.supplier:
        q = q.where(Record.counterparty == scope.supplier)
    if scope.employee:
        q = q.where(Record.employee == scope.employee)
    with session_scope() as db:
        b = db.get(Business, scope.business_id)
        rows = [Row(*r) for r in db.execute(q.order_by(Record.id))]
        if scope.date_from:  # a monthly sum cannot be divided: it is left out when the filter cuts its month
            rows = [r for r in rows if not (r.whole and r.date and r.date.replace(day=1) < scope.date_from)]
        profile = dict(b.profile or {}) if b else {}
        snapshots = _snapshots(db, scope)
    if scope.include_unconfirmed:
        used = rows
    else:
        used = [r for r in rows if r.status == "confirmed"]
    return Ledger(used, profile, excluded=len(rows) - len(used), snapshots=snapshots)


def _snapshots(db: Any, scope: Scope) -> dict[int, bool]:
    """Balances read from 1C and iiko. One system is recognised by its address, so a connection that
    was deleted and created again does not double the debts."""
    out: dict[int, bool] = {}
    last: dict[tuple[str, str], tuple[str, int]] = {}
    for i, kind, meta, url in db.execute(select(Document.id, Document.doc_type, Document.meta, Connection.base_url).outerjoin(Connection, Connection.id == Document.connection_id)
                                         .where(Document.business_id == scope.business_id, Document.status != "rejected", Document.doc_type.in_(("stock", "debts")))):
        at = (meta or {}).get("at")
        if not at or not (meta or {}).get("snapshot"):
            continue
        out[i] = False
        if (scope.date_from and at < scope.date_from.isoformat()) or (scope.date_to and at > scope.date_to.isoformat()):
            continue
        k = (url or meta["snapshot"], kind)
        last[k] = max(last.get(k, ("", 0)), (at, i))
    for _, i in last.values():
        out[i] = True
    return out


def compare_document(business_id: int, doc_id: int, tolerance: Decimal = Decimal(1)) -> dict[str, Any]:
    """Daily revenue of one document against the other sources. Unconfirmed rows are included on
    purpose: this is a quick review of a fresh document, not an audit conclusion."""
    with session_scope() as db:
        d = db.get(Document, doc_id)
        src = d.source
        days = [x for x in db.scalars(select(Record.date).where(Record.document_id == doc_id, Record.kind == "sale",
                                                                Record.date.is_not(None)).distinct())]
    if not days:
        return {"days": 0, "sources": [], "diffs": []}
    led = load(Scope(business_id, min(days), max(days), include_unconfirmed=True))
    table = led.daily_by_source()
    diffs, matched, others = [], 0, set()
    for day in days:
        row = table.get(day, {})
        for s, v in row.items():
            if s != src and src in row:
                matched += 1
                others.add(s)
                if abs(v - row[src]) > tolerance:
                    diffs.append({"date": day.isoformat(), "source": s, "here": float(row[src]), "there": float(v),
                                  "diff": float(row[src] - v)})
    return {"days": matched, "sources": sorted(others), "diffs": diffs}


def months_between(a: date, b: date) -> Decimal:
    return max(Decimal((b - a).days + 1) / Decimal("30.44"), Decimal("0.25"))


def prior(d: date, days: int) -> date:
    return d - timedelta(days=days)
