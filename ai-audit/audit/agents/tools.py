"""Read-only tools of the agents. There is no tool that writes, sends or deletes anything."""

from __future__ import annotations

import ast
import operator
import re
from datetime import date
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, Field

from audit.ai.anonymizer import Anonymizer
from audit.ai.client import Tool
from audit.db.models import Document, Page
from audit.db.session import session_scope
from audit.engine import taxonomy as tx
from audit.engine.ledger import Ledger, Row, month_key, total, week_key
from audit.engine.values import norm_name

Kind = Literal["sale", "refund", "void", "discount", "purchase", "receipt", "writeoff", "transfer", "stock_book", "stock_fact", "expense", "payroll", "shift",
               "cash_open", "cash_close", "cash_in", "cash_out", "cash_deposit", "bank_in", "bank_out", "receivable", "payable",
               "stock_diff", "acc_debit", "acc_credit", "acc_end", "action", "recipe", "visits", "total", "note"]


class QueryArgs(BaseModel):
    kind: Kind | None = Field(description="вид записи; null — любой")
    record_ids: list[int] = Field(description="конкретные записи; пустой список — без ограничения")
    date_from: str | None = Field(description="YYYY-MM-DD")
    date_to: str | None = Field(description="YYYY-MM-DD")
    contains: str | None = Field(description="часть названия товара, контрагента, сотрудника, номера или текста")
    source: Literal["iiko", "pos", "1c", "bank", "file", "paper"] | None
    order: Literal["date", "amount_desc"]
    offset: int = Field(description="сколько строк пропустить, обычно 0")


class AggregateArgs(BaseModel):
    kind: Kind
    by: Literal["day", "week", "month", "weekday", "hour", "item", "category", "counterparty", "employee", "branch", "source", "payment"]
    contains: str | None = Field(description="фильтр по названию, контрагенту или сотруднику")


class SourceArgs(BaseModel):
    record_id: int


class CalcArgs(BaseModel):
    expression: str = Field(description="арифметическое выражение из чисел, + − * / и скобок, например (1200 + 300) / 2")


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def calculate(expr: str) -> Decimal:
    """Arithmetic only: no names, calls or powers."""
    def ev(n: ast.AST) -> Decimal:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return Decimal(str(n.value))
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        raise ValueError("допустимы только числа и действия + - * /")
    if len(expr) > 400:
        raise ValueError("слишком длинное выражение")
    try:
        return ev(ast.parse(expr.replace("−", "-").replace(",", ".").replace(" ", " "), mode="eval").body)
    except (SyntaxError, DivisionByZero, InvalidOperation, RecursionError) as e:
        raise ValueError(f"не удалось вычислить: {type(e).__name__}") from e


def brief(r: Row) -> dict[str, Any]:
    """Compact view of a record for a prompt; empty fields are left out."""
    d = {"id": r.id, "вид": r.kind, "дата": r.date.isoformat() if r.date else None, "время": r.time, "сумма": _n(r.amount), "кол": _n(r.qty), "ед": r.unit, "цена": _n(r.price),
         "себест": _n(r.cost), "товар": r.item, "блюдо": r.parent_item, "статья": r.category, "контрагент": r.counterparty, "сотрудник": r.employee, "номер": r.doc_number,
         "оплата": r.payment, "источник": r.source, "док": r.document_id, "флаги": r.flags or None, "статус": None if r.status == "confirmed" else r.status}
    return {k: v for k, v in d.items() if v is not None}


def _n(v: Decimal | None) -> float | int | None:
    return None if v is None else int(v) if v == v.to_integral_value() else float(v)


def make_tools(led: Ledger, anon: Anonymizer, used: list[str]) -> list[Tool]:
    """`used` collects every answer: numbers in the final text are compared with it."""

    def match(r: Row, text: str) -> bool:
        return any(text in norm_name(x) for x in (r.item, r.parent_item, r.counterparty, r.employee, r.doc_number, r.text, r.category) if x)

    def out(x: Any) -> Any:
        x = anon.hide(x)
        used.append(str(x))
        return x

    def query(a: QueryArgs) -> Any:
        rows = [led.by_id[i] for i in a.record_ids if i in led.by_id] if a.record_ids else (led.of(a.kind) if a.kind else led.rows)
        if a.kind:
            rows = [r for r in rows if r.kind == a.kind]
        d1, d2 = (date.fromisoformat(x) if x else None for x in (a.date_from, a.date_to))
        rows = [r for r in rows if (not d1 or (r.date and r.date >= d1)) and (not d2 or (r.date and r.date <= d2)) and (not a.source or r.source == a.source)]
        if a.contains:
            t = norm_name(anon.restore(a.contains))
            rows = [r for r in rows if match(r, t)]
        rows.sort(key=(lambda r: -(r.amount or 0)) if a.order == "amount_desc" else (lambda r: (r.date or date.min, r.id)))
        page = rows[max(0, a.offset):max(0, a.offset) + 40]
        return out({"найдено": len(rows), "сумма_всех": _n(total(rows)), "показано_с": a.offset, "записи": [brief(r) for r in page]})

    def aggregate(a: AggregateArgs) -> Any:
        rows = led.primary(a.kind) if a.kind in ("sale", "refund", "void", "discount", "expense", "payroll", "purchase", "writeoff") else led.of(a.kind)
        if a.contains:
            t = norm_name(anon.restore(a.contains))
            rows = [r for r in rows if match(r, t)]
        wd = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
        keys = {"day": lambda r: r.date and r.date.isoformat(), "week": lambda r: r.date and week_key(r.date), "month": lambda r: r.date and month_key(r.date),
                "weekday": lambda r: r.date and wd[r.date.weekday()], "hour": lambda r: r.time and r.time[:2]}
        f = keys.get(a.by, lambda r: getattr(r, a.by))
        g: dict[Any, list[Row]] = {}
        for r in rows:
            g.setdefault(f(r) or "не указано", []).append(r)
        table = [{"группа": k, "записей": len(v), "сумма": _n(total(v)), "количество": _n(total(v, "qty")), "дней": len({r.date for r in v if r.date})} for k, v in g.items()]
        table.sort(key=(lambda x: str(x["группа"])) if a.by in keys else (lambda x: -(x["сумма"] or 0)))
        return out({"вид": tx.label(a.kind), "всего": _n(total(rows)), "групп": len(table), "строки": table[:100]})

    def source(a: SourceArgs) -> Any:
        r = led.by_id.get(a.record_id)
        if not r:
            raise ValueError("такой записи нет в этом аудите")
        with session_scope() as db:
            d = db.get(Document, r.document_id)
            p = db.get(Page, r.page_id) if r.page_id else None
            info = {"документ": d.name, "тип": tx.DOC_TYPES.get(d.doc_type, d.doc_type), "лист_или_страница": p.label or p.number if p else None, "строка": r.row,
                    "исходный_текст": r.text[:1000], "расшифровка_страницы": (p.transcription[:3000] if p and p.transcription else None)}
        return out({**brief(r), **{k: v for k, v in info.items() if v}})

    def calc(a: CalcArgs) -> Any:
        v = calculate(a.expression)
        used.append(f"{v:f} {v:.2f} {v:.0f} {v:.1f}")
        return {"результат": _n(v.quantize(Decimal("0.0001")))}

    return [
        Tool("query_records", "Найти записи аудита (до 40 строк за раз) по виду, датам, тексту и источнику.", QueryArgs, query),
        Tool("aggregate", "Сумма, количество и число записей по дням, неделям, месяцам, дням недели, часам, товарам, статьям, контрагентам, сотрудникам. Без двойного счёта источников.", AggregateArgs, aggregate),
        Tool("source_text", "Исходный текст строки документа и расшифровка страницы бумажного журнала.", SourceArgs, source),
        Tool("calculate", "Точный калькулятор.", CalcArgs, calc),
    ]


_NUM = re.compile(r"(?<![\w.,-])\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|(?<![\w.,-])\d+(?:[.,]\d+)?")


def _numbers(text: str) -> set[Decimal]:
    out = set()
    for m in _NUM.findall(text):
        try:
            out.add(Decimal(re.sub(r"[   ]", "", m).replace(",", ".")))
        except InvalidOperation:
            continue
    return out


def unknown_numbers(text: str, known: str) -> list[str]:
    """Numbers of an answer that were not in the data given to the model. Rounding to thousands is allowed."""
    have = _numbers(known)
    big = sorted(have)
    res = []
    for n in _numbers(text):
        if n < 100 or 1990 <= n <= 2100 or n in have:
            continue
        if any(abs(n - h) <= max(Decimal(1), h * Decimal("0.005")) for h in big):
            continue
        res.append(f"{n:f}")
    return sorted(res)
