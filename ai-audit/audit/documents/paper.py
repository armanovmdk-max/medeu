"""Deterministic checks of journals: arithmetic, dates, numbering, duplicates.

A mismatch that touches unconfirmed or doubtful rows is reported as a
possible recognition error, not as a financial violation.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from audit.engine import taxonomy as tx

SCOPE_KINDS = {"sale": ("sale", "cash_in"), "expense": ("expense", "payroll", "purchase", "cash_out"), "purchase": ("purchase",),
               "payroll": ("payroll",), "writeoff": ("writeoff",), "shifts": ("shift",)}
_PLUS, _MINUS = ("sale", "cash_in", "cash_open"), ("expense", "payroll", "purchase", "cash_out", "cash_deposit", "refund")
TOLERANCE = Decimal(2)
R = Any  # Record or anything with the same attributes


def _live(rs: list[R]) -> list[R]:
    return [r for r in rs if r.status != "rejected"]


def arithmetic(records: list[R]) -> list[dict[str, Any]]:
    """Totals written by the author against the sum of rows of the same page and date."""
    out = []
    by_page: dict[Any, list[R]] = defaultdict(list)
    for r in _live(records):
        by_page[(r.document_id, r.page_id)].append(r)
    for rows in by_page.values():
        rows.sort(key=lambda r: (r.row, r.id or 0))
        for t in (r for r in rows if r.kind == "total"):
            scope = t.total_scope or "sale"
            same = [r for r in rows if r is not t and r.kind not in ("total", "note") and "not_in_total" not in (r.flags or [])
                    and (t.date is None or r.date == t.date)]
            if t.date is None:  # a sheet with several totals: each one closes the rows above it
                prev = [r.row for r in rows if r.kind == "total" and r.row < t.row and r.total_scope == t.total_scope]
                same = [r for r in same if r.row < t.row and r.row > (max(prev) if prev else -1)] or same
            if scope == "guests":
                used = [r for r in same if r.guests is not None]
                stated = t.amount if t.amount is not None else (Decimal(t.guests) if t.guests is not None else None)
                calc = Decimal(sum(r.guests for r in used))
            elif scope == "balance":
                used = [r for r in same if r.amount is not None and r.kind in _PLUS + _MINUS]
                stated, calc = t.amount, sum((r.amount if r.kind in _PLUS else -r.amount for r in used), Decimal(0))
            else:
                used = [r for r in same if r.amount is not None and r.kind in SCOPE_KINDS.get(scope, (scope,))]
                stated, calc = t.amount, sum((r.amount for r in used), Decimal(0))
            if stated is None or not used:
                continue
            doubtful = [r.id for r in [t, *used] if r.status != "confirmed" and set(r.flags or []) - {"no_category", "date_inferred"}]
            missing = [r.id for r in same if r.amount is None and r.kind in SCOPE_KINDS.get(scope, (scope,))]
            diff = stated - calc
            out.append({"total_id": t.id, "document_id": t.document_id, "page_id": t.page_id, "date": t.date, "scope": scope,
                        "stated": stated, "computed": calc, "diff": diff, "items": len(used), "ok": abs(diff) <= TOLERANCE,
                        "record_ids": [r.id for r in used], "doubtful_ids": doubtful + missing,
                        "formula": f"итог в документе {stated} − сумма {len(used)} строк {calc} = {diff}"})
    return out


def line_math(records: list[R]) -> list[dict[str, Any]]:
    out = []
    for r in _live(records):
        if r.qty and r.price and r.amount is not None and r.kind in ("purchase", "sale", "writeoff", "receipt"):
            calc = (r.qty * r.price).quantize(Decimal("0.01"))
            disc = abs(r.amount - calc)
            if disc > max(TOLERANCE, abs(calc) * Decimal("0.01")):
                out.append({"record_id": r.id, "document_id": r.document_id, "stated": r.amount, "computed": calc,
                            "diff": r.amount - calc, "formula": f"{r.qty} × {r.price} = {calc}, в документе {r.amount}"})
    return out


def date_order(records: list[R], max_gap: int = 3) -> dict[str, list[dict[str, Any]]]:
    """Dates that go backwards on a page and calendar gaps inside a journal."""
    back, by_page = [], defaultdict(list)
    for r in _live(records):
        if r.date and r.kind not in tx.UNDATED_KINDS and r.kind != "total":
            by_page[(r.document_id, r.page_id)].append(r)
    for rows in by_page.values():
        rows.sort(key=lambda r: (r.row, r.id or 0))
        for a, b in zip(rows, rows[1:], strict=False):
            if b.date < a.date:
                back.append({"record_id": b.id, "previous_id": a.id, "document_id": b.document_id,
                             "text": f"после {a.date:%d.%m.%Y} записана дата {b.date:%d.%m.%Y}"})
    days = sorted({r.date for rows in by_page.values() for r in rows})
    gaps = [{"from": a + timedelta(days=1), "to": b - timedelta(days=1), "days": (b - a).days - 1}
            for a, b in zip(days, days[1:], strict=False) if (b - a).days - 1 >= max_gap]
    return {"back": back, "gaps": gaps}


def numbering(records: list[R]) -> dict[str, list[Any]]:
    """Missing and repeated numbers inside one numbered series."""
    series: dict[tuple, dict[int, list[R]]] = defaultdict(lambda: defaultdict(list))
    for r in _live(records):
        m = re.fullmatch(r"(\D*)(\d{1,9})", (r.doc_number or "").strip())
        if m and r.kind not in ("purchase", "receipt", "bank_in", "bank_out"):  # suppliers number their documents themselves
            series[(r.document_id if r.source != "paper" else 0, r.kind, m[1].strip().lower())][int(m[2])].append(r)
    missing, repeated = [], []
    for (_, kind, prefix), nums in series.items():
        ns = sorted(nums)
        if len(ns) < 5 or ns[-1] - ns[0] + 1 > len(ns) * 1.4:
            continue  # not a sequence
        gap = [n for n in range(ns[0], ns[-1] + 1) if n not in nums]
        if gap:
            missing.append({"kind": kind, "prefix": prefix, "numbers": gap, "range": [ns[0], ns[-1]],
                            "neighbours": [nums[n][0].id for g in gap for n in (g - 1, g + 1) if n in nums][:20]})
        for n, rs in nums.items():
            if len({(r.date, r.amount) for r in rs}) > 1 and len({r.date for r in rs}) > 1:
                repeated.append({"kind": kind, "number": f"{prefix}{n}", "record_ids": [r.id for r in rs]})
    return {"missing": missing, "repeated": repeated}


def page_similarity(records: list[R]) -> list[dict[str, Any]]:
    """Pages with mostly the same (date, amount) pairs: probably one page photographed twice."""
    sig: dict[tuple[int, int | None], set] = defaultdict(set)
    for r in _live(records):
        if r.amount is not None and r.kind not in ("total", "note"):
            sig[(r.document_id, r.page_id)].add((r.date, r.kind, r.amount, r.item))
    keys = [k for k, v in sig.items() if len(v) >= 3]
    index: dict[Any, set] = defaultdict(set)
    for k in keys:
        for s in sig[k]:
            index[s].add(k)
    seen, out = set(), []
    for k in keys:
        shared: dict[tuple, int] = defaultdict(int)
        for s in sig[k]:
            if len(index[s]) <= 20:
                for other in index[s]:
                    if other != k:
                        shared[other] += 1
        for other, n in shared.items():
            pair = tuple(sorted((k, other), key=str))
            j = n / (len(sig[k]) + len(sig[other]) - n)
            if j >= 0.6 and pair not in seen:
                seen.add(pair)
                out.append({"a": pair[0], "b": pair[1], "similarity": round(j, 2)})
    return out


def journal_checks(records: list[R]) -> dict[str, Any]:
    ar = arithmetic(records)
    st: dict[str, int] = defaultdict(int)
    for r in records:
        st[r.status] += 1
    dates = [r.date for r in _live(records) if r.date]
    return {"arithmetic": ar, "line_math": line_math(records), "dates": date_order(records), "numbering": numbering(records),
            "similar_pages": page_similarity(records), "statuses": dict(st),
            "period": [min(dates), max(dates)] if dates else [None, None]}


def period_of(records: list[dict[str, Any]]) -> tuple[date | None, date | None]:
    ds = [r["date"] for r in records if r.get("date") and "future_date" not in r.get("flags", [])]
    return (min(ds), max(ds)) if ds else (None, None)
