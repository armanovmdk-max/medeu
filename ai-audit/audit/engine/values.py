"""Parsing of numbers and dates as people write them in KZ/RU documents.

Nothing is guessed: what cannot be read unambiguously returns None.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

_SPACES = re.compile(r"[\s\u00a0\u202f'’`]")
_L = "a-zа-яәіңғүұқөһ"
_MONTHS = {k: n for n, names in enumerate((
    "янв қаң jan", "фев ақп feb", "мар нау mar", "апр сәу apr", "май мая мам may", "июн мау jun", "июл шіл jul", "авг там aug",
    "сен қыр sep", "окт қаз oct", "ноя қар nov", "дек жел dec"), 1) for k in names.split()}
# a whole word that can only be a month: "март", but not "маргарин"
_MONTH_WORD = re.compile(r"(?i)^(январ[ьяе]|янв|феврал[ьяе]|фев|март[ае]?|мар|апрел[ьяе]|апр|ма[йяе]|июн[ьяе]?|июл[ьяе]?|август[ае]?|авг|сентябр[ьяе]|сент?"
                         r"|октябр[ьяе]|окт|ноябр[ьяе]|нояб?|декабр[ьяе]|дек|қаңтар|ақпан|наурыз|сәуір|мамыр|маусым|шілде|тамыз|қыркүйек|қазан|қараша|желтоқсан"
                         r"|january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|apr|jun|jul|aug|sept?|oct|nov|dec)$")
_NOTHING = {"", "-", "–", "—", "−", "--", "---", "нет", "н/д", "n/a", "x", "х", "null", "none"}


def is_blank(v: object) -> bool:
    """Empty cell or a mark that means "nothing here"."""
    return v is None or str(v).strip().lower() in _NOTHING


def parse_number(v: object, role: str = "money") -> Decimal | None:
    """role="money": "12,500" and "12.500" are twelve thousand five hundred, money has two decimals at most.
    role="qty": weights are written with three decimals, "1.250" is one kilogram and a quarter."""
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
    s = re.sub(r"(?i)(тенге|теңге|тнг|тг|kzt|руб|rub|usd|eur|сом|₸|₽|\$|€|шт|кг|%)\.?", "", s).strip("()-−–+=")
    if not s or re.search(r"[^\d.,]", s):
        return None
    if "," in s and "." in s:  # the last separator is the decimal one
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif s.count(",") > 1 or s.count(".") > 1:
        sep = "," if "," in s else "."
        if not all(len(p) == 3 for p in s.split(sep)[1:]):
            return None
        s = s.replace(sep, "")
    elif role == "money" and three_digits(s):
        s = re.sub(r"[.,]", "", s)
    else:
        s = s.replace(",", ".")
    try:
        n = Decimal(s)
    except InvalidOperation:
        return None
    return -n if neg else n


def three_digits(v: object) -> bool:
    """"1.250" and "12,500": the separator may be a decimal one or a thousands one."""
    return bool(re.fullmatch(r"[1-9]\d{0,2}[.,]\d{3}", _SPACES.sub("", str(v))))


def _mk(y: int, m: int, d: int) -> date | None:
    if y < 100:
        y += 2000
    try:
        r = date(y, m, d)
    except ValueError:
        return None
    return r if 1990 <= r.year <= 2100 else None


def parse_date(v: object, year_hint: int | None = None, *, month_first: bool = False) -> date | None:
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
    if m := re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", s):
        return _mk(int(m[1]), int(m[2]), int(m[3]))
    if m := re.match(r"(\d{4})(\d{2})(\d{2})(?:\D|$)", s):
        return _mk(int(m[1]), int(m[2]), int(m[3]))
    if m := re.search(r"(?<!\d)(\d{1,2})[./\-](\d{1,2})[./\-](\d{4}|\d{2})(?!\d)", s):
        a, b = (int(m[1]), int(m[2])) if month_first else (int(m[2]), int(m[1]))
        return _mk(int(m[3]), a, b)
    if m := re.search(rf"(\d{{4}})\s*(?:г|ж)?\.?\s*(\d{{1,2}})\s+([{_L}]{{3}})", s):
        return _mk(int(m[1]), mon, int(m[2])) if (mon := _MONTHS.get(m[3])) else None
    if m := re.search(rf"(?<!\d)(\d{{1,2}})[\s\-.]*([{_L}]{{3}})[{_L}]*(?:[\s.,\-]*(\d{{4}})|[.\-](\d{{2}})(?!\d))?", s):
        mon, y = _MONTHS.get(m[2]), int(m[3] or m[4]) if m[3] or m[4] else year_hint
        return _mk(y, mon, int(m[1])) if mon and y else None
    if m := re.match(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})", s):
        return _mk(int(m[3]), mon, int(m[2])) if (mon := _MONTHS.get(m[1])) else None
    if year_hint and (m := re.fullmatch(r"(\d{1,2})[./\-](\d{1,2})\.?", s)):
        return _mk(year_hint, int(m[2]), int(m[1]))
    return None


def parse_month(v: object, year_hint: int | None = None) -> tuple[int, int] | None:
    """A cell that names a month and nothing else: "Январь", "янв.25", "Март 2025 г.", "03.2025"."""
    if isinstance(v, (date, datetime)) or v is None or isinstance(v, (int, float)):
        return None
    s = re.sub(r"(?<=\d)\s*(г|год|ж|жыл)\.?$", "", str(v).strip().lower())
    if m := re.fullmatch(r"(0?[1-9]|1[0-2])[./\-](20\d{2})", s):
        return int(m[2]), int(m[1])
    if m := re.fullmatch(r"(20\d{2})[./\-](0?[1-9]|1[0-2])", s):
        return int(m[1]), int(m[2])
    words = [w for w in re.split(r"[\s.,'’\-]+", s) if w]
    if not 1 <= len(words) <= 2:
        return None
    if len(words) == 2 and words[0].isdigit():
        words.reverse()
    if not _MONTH_WORD.match(words[0]):
        return None
    if len(words) == 2 and not re.fullmatch(r"20\d{2}|\d{2}", words[1]):
        return None
    y = int(words[1]) if len(words) == 2 else year_hint
    return (y + 2000 if y < 100 else y, _MONTHS[words[0][:3]]) if y else None


def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def parse_period(text: str, year_hint: int | None = None) -> tuple[date, date] | None:
    """Period named in a caption: "с 01.03.2025 по 31.03.2025", "за январь 2025 – март 2025", "1 квартал 2025", "за 2025 год"."""
    t = text.lower()
    found = [d for x in re.findall(r"(?<!\d)\d{1,2}[./\-]\d{1,2}[./\-](?:\d{4}|\d{2})(?!\d)|\d{4}-\d{2}-\d{2}", t) if (d := parse_date(x))]
    if found:
        return min(found[-2:]), max(found[-2:])
    found = [d for x in re.findall(rf"(?<!\d)\d{{1,2}}\s+[{_L}]+\s+\d{{4}}", t) if (d := parse_date(x))]
    if found:
        return min(found[-2:]), max(found[-2:])
    ms = [x for w, y in re.findall(rf"([{_L}]+)\.?\s*(20\d{{2}})?", t) if (x := parse_month(f"{w} {y}".strip(), 9999))]
    years = [y for y, _ in ms if y != 9999] or [int(y) for y in re.findall(r"(?<!\d)(20\d{2})(?!\d)", t)] or ([year_hint] if year_hint else [])
    if ms and years:
        ms = [(y if y != 9999 else years[-1], m) for y, m in ms][-2:]
        a, b = min(ms), max(ms)
        return date(*a, 1), month_end(*b)
    if m := re.search(r"([1-4]|iv|iii|ii|i)[\s\-]*(?:й|ый|ой)?\s*кв", t):
        q = {"i": 1, "ii": 2, "iii": 3, "iv": 4}.get(m[1]) or int(m[1])
        return (date(years[-1], q * 3 - 2, 1), month_end(years[-1], q * 3)) if years else None
    if m := re.search(r"(?<!\d)(20\d{2})\s*(г\.?|год|жыл)", t):
        return date(int(m[1]), 1, 1), date(int(m[1]), 12, 31)
    return None


def parse_period_end(text: str) -> date | None:
    """The last date in a caption, or the last day of "январь 2025"."""
    p = parse_period(text)
    return p[1] if p else None


def parse_time(v: object) -> str | None:
    if isinstance(v, datetime):
        return v.strftime("%H:%M") if (v.hour or v.minute) else None
    if m := re.search(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)", str(v or "")):
        return f"{int(m[1]):02d}:{m[2]}"
    return None


def norm_name(s: str | None) -> str:
    """Key for comparing goods, suppliers and employees written differently."""
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"(?<=\d)[.,](?=\d)", "·", s)  # 3,2% and 3.2 % are one product
    s = re.sub(r"[«»\"'`.,;:()\[\]№*]", " ", s)
    s = re.sub(r"\b(тоо|ип|ооо|ао|зао|жшс|жк)\b", " ", s)
    s = re.sub(r"(?<=\d)\s+(?=(?:л|мл|кг|г|гр|шт|%)(?:\W|$))", "", s)  # 1 л and 1л
    return re.sub(r"\s+", " ", s).strip()


def plural(n: int, one: str, few: str, many: str) -> str:
    """5 -> "5 строк": Russian plural forms."""
    a, b = abs(n) % 100, abs(n) % 10
    return f"{n} {many if 10 < a < 20 or b == 0 or b > 4 else one if b == 1 else few}"


def norm_doc(s: str | None) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", (s or "").lower()).lstrip("0")


UNITS = {u: (base, k) for base, k, names in (
    ("кг", 1, "кг kg килограмм килограммы"), ("кг", "0.001", "г гр g gr грамм граммы"), ("кг", 1000, "т тн тонна тонны"), ("кг", 100, "ц центнер"),
    ("л", 1, "л l литр литры литров"), ("л", "0.001", "мл ml"), ("л", 10, "дал"), ("шт", 1, "шт штук штука штуки дана pcs порц порция порции порций бут бутылка бутылки"),
    ("упак", 1, "упак уп упаковка упаковки"), ("пач", 1, "пач пачка пачки"),
    ("ящ", 1, "ящ ящик ящики"), ("кор", 1, "кор короб коробка коробки"), ("бан", 1, "бан банка банки"), ("м", 1, "м метр метры m"),
    ("ч", 1, "ч час часы часов")) for u in names.split()}


def base_unit(unit: str | None) -> tuple[str | None, Decimal]:
    """kg/g and l/ml are comparable; other units are compared only with themselves."""
    u = (unit or "").strip().lower().rstrip(".")
    if not u:
        return None, Decimal(1)
    name, k = UNITS.get(u, (u, 1))
    return name, Decimal(str(k))
