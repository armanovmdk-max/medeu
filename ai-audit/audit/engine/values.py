"""Parsing of numbers and dates as people write them in KZ/RU documents.

Nothing is guessed: what cannot be read unambiguously returns None.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

_SPACES = re.compile(r"[\s\u00a0\u202f'’`]")
_MONTHS = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5, "июн": 6, "июл": 7, "авг": 8, "сен": 9, "окт": 10,
           "ноя": 11, "дек": 12}


def parse_number(v: object) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        return None if v != v or v in (float("inf"), float("-inf")) else Decimal(str(round(v, 6)))
    s = _SPACES.sub("", str(v))
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith(("-", "−", "–"))
    s = re.sub(r"(?i)(тенге|тг|kzt|руб|rub|usd|сом|₸|₽|\$|€|шт|кг|%)\.?", "", s).strip("()-−–+=")
    if not s or re.search(r"[^\d.,]", s):
        return None
    if "," in s and "." in s:  # the last separator is the decimal one
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif s.count(",") > 1 or s.count(".") > 1:
        sep = "," if "," in s else "."
        if not all(len(p) == 3 for p in s.split(sep)[1:]):
            return None
        s = s.replace(sep, "")
    elif re.fullmatch(r"\d{1,3}\.\d{3}", s) and not s.startswith("0"):
        s = s.replace(".", "")  # 12.500 is twelve thousand five hundred in handwritten money
    else:
        s = s.replace(",", ".")
    try:
        n = Decimal(s)
    except InvalidOperation:
        return None
    return -n if neg else n


def _mk(y: int, m: int, d: int) -> date | None:
    if y < 100:
        y += 2000
    try:
        r = date(y, m, d)
    except ValueError:
        return None
    return r if 1990 <= r.year <= 2100 else None


def parse_date(v: object, year_hint: int | None = None) -> date | None:
    """Without a year in the text the date is returned only when a hint exists."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(v)) if 32874 <= v <= 73050 else None  # Excel serial
    s = str(v).strip().lower()
    if m := re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s):
        return _mk(int(m[1]), int(m[2]), int(m[3]))
    if m := re.match(r"(\d{4})(\d{2})(\d{2})(?:\D|$)", s):
        return _mk(int(m[1]), int(m[2]), int(m[3]))
    if m := re.search(r"(?<!\d)(\d{1,2})[./\-](\d{1,2})[./\-](\d{4}|\d{2})(?!\d)", s):
        return _mk(int(m[3]), int(m[2]), int(m[1]))
    if m := re.search(r"(?<!\d)(\d{1,2})\s*([а-я]{3})[а-я]*\.?\s*(\d{4})?", s):
        mon, y = _MONTHS.get(m[2]), int(m[3]) if m[3] else year_hint
        return _mk(y, mon, int(m[1])) if mon and y else None
    if year_hint and (m := re.fullmatch(r"(\d{1,2})[./\-](\d{1,2})\.?", s)):
        return _mk(year_hint, int(m[2]), int(m[1]))
    return None


def parse_period_end(text: str) -> date | None:
    """The last date in a caption, or the last day of "январь 2025"."""
    found = re.findall(r"(?<!\d)\d{1,2}[./\-]\d{1,2}[./\-](?:\d{4}|\d{2})(?!\d)|\d{4}-\d{2}-\d{2}", text)
    if found:
        return parse_date(found[-1])
    m = re.findall(r"([а-я]{3})[а-я]*\.?\s+(\d{4})", text.lower())
    if m and m[-1][0] in _MONTHS:
        y, mon = int(m[-1][1]), _MONTHS[m[-1][0]]
        return _mk(y, mon, calendar.monthrange(y, mon)[1]) if 1990 <= y <= 2100 else None
    return None


def parse_time(v: object) -> str | None:
    if isinstance(v, datetime):
        return v.strftime("%H:%M") if (v.hour or v.minute) else None
    if m := re.search(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)", str(v or "")):
        return f"{int(m[1]):02d}:{m[2]}"
    return None


def norm_name(s: str | None) -> str:
    """Key for comparing goods, suppliers and employees written differently."""
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"[«»\"'`.,;:()\[\]№*]", " ", s)
    s = re.sub(r"\b(тоо|ип|ооо|ао|зао|жшс|жк)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def plural(n: int, one: str, few: str, many: str) -> str:
    """5 -> "5 строк": Russian plural forms."""
    a, b = abs(n) % 100, abs(n) % 10
    return f"{n} {many if 10 < a < 20 or b == 0 or b > 4 else one if b == 1 else few}"


def norm_doc(s: str | None) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", (s or "").lower()).lstrip("0")


UNITS = {"кг": ("кг", 1), "kg": ("кг", 1), "г": ("кг", "0.001"), "гр": ("кг", "0.001"), "грамм": ("кг", "0.001"),
         "л": ("л", 1), "литр": ("л", 1), "мл": ("л", "0.001"), "шт": ("шт", 1), "порц": ("шт", 1), "порция": ("шт", 1),
         "упак": ("упак", 1), "уп": ("упак", 1), "бут": ("шт", 1), "пач": ("пач", 1), "ч": ("ч", 1)}


def base_unit(unit: str | None) -> tuple[str | None, Decimal]:
    """kg/g and l/ml are comparable; other units are compared only with themselves."""
    u = (unit or "").strip().lower().rstrip(".")
    if not u:
        return None, Decimal(1)
    name, k = UNITS.get(u, (u, 1))
    return name, Decimal(str(k))
