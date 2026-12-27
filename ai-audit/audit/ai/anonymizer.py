"""Pseudonyms for people and companies before anything is sent to Claude.

Names known from structured records are replaced by stable aliases; phone
numbers, IIN/BIN, cards, IBAN and e-mails are masked. Photos cannot be
masked, so sending them needs a separate consent of the client.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import func, select

from audit.db.models import Record
from audit.db.session import session_scope

_MASKS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"\bKZ\d{2}(?:[ ]?[A-Z0-9]){16}\b", re.I), "[счёт]"),
    (re.compile(r"(?<!\d)(?:\d{4}[ -]?){3}\d{4}(?!\d)"), "[карта]"),
    (re.compile(r"(?<!\d)\d{12}(?!\d)"), "[ИИН/БИН]"),
    (re.compile(r"(?<![\d.])(?:\+7|8)[ (-]*\d{3}[ )-]*\d{3}[ -]?\d{2}[ -]?\d{2}(?!\d)"), "[телефон]"),
]
_ALIAS = re.compile(r"(Сотрудник|Контрагент)[а-я]*-(\d+)")


class Anonymizer:
    def __init__(self, employees: Iterable[str] = (), companies: Iterable[str] = (), enabled: bool = True):
        self.enabled = enabled
        self._to: dict[str, str] = {}
        self._back: dict[str, str] = {}
        for prefix, names in (("Сотрудник", employees), ("Контрагент", companies)):
            n = 0
            for name in names:
                name = (name or "").strip()
                if len(name) < 3 or name.lower() in self._to:
                    continue
                n += 1
                alias = f"{prefix}-{n}"
                self._to[name.lower()] = alias
                self._back[alias] = name
        keys = sorted(self._to, key=len, reverse=True)
        self._rx = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, keys)) + r")(?!\w)", re.I) if keys else None

    @classmethod
    def for_business(cls, business_id: int, enabled: bool = True) -> Anonymizer:
        if not enabled:
            return cls(enabled=False)
        with session_scope() as db:
            def names(col):  # noqa: ANN001
                return [r[0] for r in db.execute(
                    select(col, func.min(Record.id)).where(Record.business_id == business_id, col.is_not(None))
                    .group_by(col).order_by(func.min(Record.id)))]
            return cls(names(Record.employee), names(Record.counterparty))

    def text(self, s: str) -> str:
        if not self.enabled or not s:
            return s
        if self._rx:
            s = self._rx.sub(lambda m: self._to[m.group(1).lower()], s)
        for rx, sub in _MASKS:
            s = rx.sub(sub, s)
        return s

    def restore(self, s: str) -> str:
        if not self.enabled:
            return s
        return _ALIAS.sub(lambda m: self._back.get(f"{m[1]}-{m[2]}", m[0]), s)

    def hide(self, obj: Any) -> Any:
        return _walk(obj, self.text)

    def show(self, obj: Any) -> Any:
        return _walk(obj, self.restore)


def _walk(obj: Any, f) -> Any:  # noqa: ANN001
    if isinstance(obj, str):
        return f(obj)
    if isinstance(obj, dict):
        return {k: _walk(v, f) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_walk(v, f) for v in obj]
    return obj
