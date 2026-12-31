"""Totals of what was loaded, month by month, to compare with the reports of the client's own system.

This is how a new connection is accepted: the same number must stand in both programs.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from audit.db.models import Connection, Document, Plan, Record
from audit.engine import taxonomy as tx

SKIP = {"acc_debit", "acc_credit", "acc_end", "total"}
WHERE = {
    "iiko": {
        "sale": "OLAP-отчёт по продажам, «Сумма со скидкой»", "refund": "OLAP-отчёт по продажам, сумма возвратов", "void": "OLAP-отчёт по продажам, удалённые блюда", "discount": "OLAP-отчёт по продажам, «Сумма скидки»",
        "purchase": "Приходные накладные, проведённые, итог за месяц", "writeoff": "Акты списания, проведённые, итог за месяц", "transfer": "Внутренние перемещения, итог за месяц",
        "cash_in": "Кассовые смены: наличные продажи и внесения", "cash_out": "Кассовые смены: изъятия", "cash_deposit": "Кассовые смены: инкассация", "cash_close": "Кассовые смены: остаток в кассе, сумма по сменам",
        "stock_book": "Остатки на складах на последний день, сумма", "stock_diff": "Инвентаризации, сумма отклонений",
    },
    "1c": {
        "sale": "Итог списка реализаций за месяц", "refund": "Итог списка возвратов от покупателей", "purchase": "Итог списка поступлений товаров за вычетом возвратов поставщикам", "expense": "Поступления услуг и авансовые отчёты, итог за месяц",
        "payroll": "Начисление зарплаты, итог «Начислено»", "writeoff": "Итог списка списаний", "transfer": "Итог списка перемещений", "cash_in": "Кассовая книга, приход", "cash_out": "Кассовая книга, расход",
        "bank_in": "Банковские выписки, поступило", "bank_out": "Банковские выписки, списано", "stock_book": "Оборотно-сальдовая ведомость по счетам товаров, сальдо на последний день", "stock_fact": "Инвентаризации, фактическая сумма",
        "receivable": "Оборотно-сальдовая ведомость по расчётам, долги вам", "payable": "Оборотно-сальдовая ведомость по расчётам, ваши долги",
    },
}


def _state(got: Decimal, said: Decimal) -> str:
    """The same up to one unit of money or one ten-thousandth: systems round lines differently."""
    return "same" if abs(got - said) <= max(Decimal(1), abs(said) / 10000) else "differs"


def totals(db: Any, c: Connection) -> dict[str, Any]:
    q = (select(Record.date, Record.kind, func.count(), func.sum(Record.amount), func.count(func.distinct(Record.doc_number)))
         .join(Document, Document.id == Record.document_id)
         .where(Document.connection_id == c.id, Document.status != "rejected", Record.status != "rejected", Record.date.is_not(None), Record.amount.is_not(None))
         .group_by(Record.date, Record.kind))
    acc: dict[tuple[str, str], list[Any]] = {}
    for day, kind, rows, amount, docs in db.execute(q):
        if kind in SKIP:
            continue
        a = acc.setdefault((f"{day:%Y-%m}", kind), [0, Decimal(0), 0])
        a[0] += rows
        a[1] += amount
        a[2] += docs
    p = db.get(Plan, c.id)
    said, order, out = (p.control if p else None) or {}, list(tx.KINDS), []
    for (month, kind), (rows, amount, docs) in sorted(acc.items(), key=lambda x: (x[0][0], -order.index(x[0][1])), reverse=True):
        s = said.get(f"{month}|{kind}")
        v = Decimal(s["value"]) if s else None
        out.append({"month": month, "kind": kind, "label": tx.label(kind), "rows": rows, "documents": docs, "amount": amount, "where": WHERE.get(c.system, {}).get(kind, ""), "expected": v, "by": s and s["by"], "at": s and s["at"],
                    "difference": None if v is None else amount - v, "state": None if v is None else _state(amount, v)})
    done = [x for x in out if x["state"]]
    return {"rows": out, "checked": len(done), "same": sum(1 for x in done if x["state"] == "same")}
