"""Finding cards: saving, reading, independent recalculation."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update

from audit.agents.registry import AGENTS
from audit.db.models import AgentTask, Document, Finding, Page, Record
from audit.db.session import session_scope
from audit.engine.detectors import Draft
from audit.engine.ledger import Ledger
from audit.engine.values import plural

CATEGORIES = {"confirmed_loss": "Подтверждённая потеря", "deviation": "Расчётное отклонение", "suspicious": "Операция, требующая проверки"}
RISKS = {"high": "Высокий", "mid": "Средний", "low": "Низкий"}
QC = {"pending": "Ожидает контроля", "passed": "Контроль пройден", "failed": "Не подтвердилось", "needs_human": "Решает человек"}
_ACCUSE = re.compile(r"укра[лд]|воров|вору|хищен|краж|мошенни|присво(ил|ен)|похи(ти|щ)", re.I)


class Interrupted(Exception):
    """The audit was paused or stopped."""


def accuses(*texts: str) -> bool:
    return any(_ACCUSE.search(t or "") for t in texts)


def fingerprint(rule: str, records: list[int], extra: str = "") -> str:
    return hashlib.sha256(f"{rule}|{extra}|{sorted(records)[:300]}".encode()).hexdigest()[:20]


def save(audit_id: int, task_key: str, agent: str, drafts: list[Draft], led: Ledger, *, origin: str = "engine", decisions: dict[str, list] | None = None) -> list[int]:
    """A decision that a person made on the same card earlier is kept when the check is repeated."""
    out = []
    with session_scope() as db:
        # an UPDATE takes the write lock first: a stop cannot slip in between the check and the cards
        if not db.execute(update(AgentTask).where(AgentTask.audit_id == audit_id, AgentTask.key == task_key, AgentTask.status == "running").values(key=task_key)).rowcount:
            raise Interrupted
        n = max((int(x.rsplit("-", 1)[1]) for x in db.scalars(select(Finding.number).where(Finding.audit_id == audit_id, Finding.agent == agent))), default=0)
        for d in drafts:
            n += 1
            rows = [led.by_id[i] for i in d.records if i in led.by_id]
            category, conf, alt = d.category, d.confidence, list(d.alternatives)
            unsure = [r for r in rows if r.status != "confirmed"]
            if unsure:  # an unconfirmed record cannot prove a loss
                category = "suspicious"
                conf = round(conf * 0.7, 2)
                alt.insert(0, f"возможна ошибка распознавания: не подтверждено {plural(len(unsure), 'запись', 'записи', 'записей')}")
            fp = fingerprint(d.rule, d.records, d.title if not d.records else "")
            f = Finding(audit_id=audit_id, task_key=task_key, agent=agent, number=f"{AGENTS[agent].prefix}-{n:03d}", rule=d.rule, origin=origin, category=category, title=d.title[:400],
                        problem=d.problem, date=d.date, amount=d.amount, formula=d.formula, calc={"terms": d.terms, "extra": d.extra, "details": d.details, "fp": fp}, records=d.records,
                        documents=list(dict.fromkeys(r.document_id for r in rows)), risk=d.risk, confidence=conf, alternatives=alt, checks=d.checks)
            if decisions and (old := decisions.get(fp)):
                f.decision, f.decision_note, f.decided_by = old
            db.add(f)
            db.flush()
            out.append(f.id)
    return out


def as_dict(f: Finding) -> dict[str, Any]:
    c = f.calc or {}
    return {"id": f.id, "audit_id": f.audit_id, "agent": f.agent, "number": f.number, "rule": f.rule, "origin": f.origin, "category": f.category, "title": f.title, "problem": f.problem,
            "date": f.date, "amount": f.amount, "formula": f.formula, "terms": [{**t, "count": len(t["records"])} for t in c.get("terms", [])], "extra": c.get("extra") or {},
            "details": c.get("details") or [], "overlaps": c.get("overlaps") or [], "records": f.records, "record_count": len({i for t in c.get("terms", []) for i in t["records"]} | set(f.records or [])), "documents": f.documents, "risk": f.risk, "confidence": f.confidence,
            "alternatives": f.alternatives, "checks": f.checks, "ai_comment": f.ai_comment, "qc": f.qc, "qc_note": f.qc_note, "decision": f.decision, "decision_note": f.decision_note,
            "decided_by": f.decided_by}


def load(audit_id: int, *agents: str) -> list[dict[str, Any]]:
    with session_scope() as db:
        q = select(Finding).where(Finding.audit_id == audit_id).order_by(Finding.id)
        if agents:
            q = q.where(Finding.agent.in_(agents))
        return [as_dict(f) for f in db.scalars(q)]


def evidence(record_ids: list[int], limit: int = 200) -> list[dict[str, Any]]:
    """Where each record comes from: document, page, row."""
    with session_scope() as db:
        rows = db.execute(select(Record, Document.name, Page.label, Page.number).join(Document, Document.id == Record.document_id)
                          .outerjoin(Page, Page.id == Record.page_id).where(Record.id.in_(record_ids[:limit]))).all()
        order = {i: n for n, i in enumerate(record_ids)}
        rows.sort(key=lambda x: order.get(x[0].id, 0))
        return [{"id": r.id, "document_id": r.document_id, "document": name, "page_id": r.page_id, "page": label or (f"стр. {num}" if num else ""), "row": r.row, "kind": r.kind, "source": r.source,
                 "date": r.date, "amount": r.amount, "qty": r.qty, "unit": r.unit, "price": r.price, "item": r.item, "counterparty": r.counterparty, "employee": r.employee,
                 "doc_number": r.doc_number, "text": r.text, "status": r.status, "flags": r.flags, "manual": r.manual} for r, name, label, num in rows]


# ---------- independent control ----------
def recompute(terms: list[dict[str, Any]]) -> tuple[Decimal | None, str]:
    """Repeat the formula from the database, without the engine that produced it."""
    need = {i for t in terms for i in t["records"]}
    with session_scope() as db:
        have = {r.id: r for r in db.scalars(select(Record).where(Record.id.in_(need)))} if need else {}
        if gone := need - have.keys():
            return None, f"не найдены записи: {len(gone)}"
        if any(r.status == "rejected" for r in have.values()):
            return None, "часть записей отклонена после расчёта"
        s = Decimal(0)
        for t in terms:
            part = sum((v for i in t["records"] if (v := getattr(have[i], t["field"])) is not None), Decimal(0))
            s += part * Decimal(t["factor"]) * t["sign"]
    return s, ""


def control(f: dict[str, Any], business_id: int) -> tuple[str, str]:
    """(verdict, note) of the deterministic control of one card."""
    with session_scope() as db:
        rows = list(db.scalars(select(Record).where(Record.id.in_(f["records"])))) if f["records"] else []
        if any(r.business_id != business_id for r in rows):
            return "failed", "В доказательствах есть записи другого предприятия."
        if len(rows) != len(set(f["records"])):
            return "failed", "Часть записей-доказательств удалена. Повторите проверку."
        unconfirmed = sum(1 for r in rows if r.status != "confirmed")
    if accuses(f["title"], f["problem"]):
        return "failed", "Формулировка обвиняет человека без доказательств."
    if f["amount"] is not None:
        if not f["terms"]:
            return "needs_human", "Записи на месте, но сумма не пересчитана автоматически."
        with session_scope() as db:
            terms = db.get(Finding, f["id"]).calc["terms"]
        v, why = recompute(terms)
        if v is None:
            return "failed", f"Сумму нельзя пересчитать: {why}."
        if abs(abs(v) - f["amount"]) > max(Decimal(1), f["amount"] * Decimal("0.001")):
            return "failed", f"Пересчёт дал {abs(v):.2f}, в карточке {f['amount']:.2f}."
        note = f"Сумма пересчитана по {plural(len({i for t in terms for i in t['records']}), 'записи', 'записям', 'записям')} базы и совпала."
    else:
        note = "Доказательства на месте." if rows else "Вывод построен на отсутствии записей."
    if unconfirmed:
        return "needs_human", note + f" Не подтверждено человеком записей: {unconfirmed}."
    return "passed", note


_PAIRS = {frozenset(p) for p in (("STK-01", "FDC-01"), ("STK-01", "STK-02"), ("CSH-01", "CSH-02"), ("PUR-03", "PUR-01"), ("CSH-03", "CSH-04"), ("CSH-03", "CSH-05"),
                                 ("CSH-08", "CSH-09"), ("CSH-04", "CSH-05"), ("CSH-06", "CSH-07"), ("PUR-02", "PUR-04"), ("STK-03", "STK-04"))}


def overlaps(cards: list[dict[str, Any]]) -> dict[int, list[str]]:
    """Cards that describe the same money: their sums must not be added."""
    out: dict[int, list[str]] = defaultdict(list)
    sets = {c["id"]: set(c["records"]) for c in cards if c["amount"] and c["records"]}
    live = [c for c in cards if c["id"] in sets]
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            common = len(sets[a["id"]] & sets[b["id"]])
            if common and (frozenset((a["rule"], b["rule"])) in _PAIRS or common >= 0.5 * min(len(sets[a["id"]]), len(sets[b["id"]]))):
                out[a["id"]].append(b["number"])
                out[b["id"]].append(a["number"])
    return out


def totals(cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Sums by category without counting overlapping cards twice."""
    live = [c for c in cards if c["qc"] != "failed" and c["decision"] != "dismissed"]
    rank = {"confirmed_loss": 0, "deviation": 1, "suspicious": 2}
    res: dict[str, dict[str, Any]] = {k: {"count": 0, "amount": Decimal(0), "skipped": 0} for k in rank}
    taken: set[str] = set()
    for c in sorted(live, key=lambda c: (rank[c["category"]], -(c["amount"] or 0))):
        r = res[c["category"]]
        r["count"] += 1
        if c["amount"] and not c["extra"].get("loss"):
            if taken & set(c["overlaps"]):
                r["skipped"] += 1
            else:
                r["amount"] += c["amount"]
                taken.add(c["number"])
    return {**res, "dismissed": len(cards) - len(live)}
