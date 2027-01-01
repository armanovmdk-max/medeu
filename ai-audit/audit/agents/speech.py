"""What the agents say aloud. Only what is also on the screen, short, and without names: a room has other ears.

The words may also go to the voice of Claude (the page edition), so people and companies are hidden here
the same way as in requests, whatever the setting says.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from audit.agents.cards import accuses
from audit.ai.anonymizer import Anonymizer
from audit.engine.detectors import m

START = "Начинаю аудит. Раздаю задачи команде."
ERROR = "У меня ошибка. Причина на экране."
WAIT = "Жду и повторю сам. Причина на экране."
OPENING = {
    "plan": "План готов.", "documents": "Документы разобраны.", "cash": "Докладываю по кассе.", "stock": "По складу итог такой.", "foodcost": "Себестоимость посчитана.", "purchase": "Докладываю по закупкам.",
    "hr": "По выплатам и сменам готово.", "sales": "По продажам итог такой.", "accounting": "Учёт сверен.", "finance": "Прибыль посчитана.", "fraud": "Сигналы сопоставлены.",
    "qc": "Независимая проверка закончена.", "profit": "Знаю, где бизнес может заработать больше.",
}
STATE = {"pending": "Моя очередь ещё не подошла.", "queued": "Моя очередь ещё не подошла.", "paused": "Аудит приостановлен, я жду.", "stopped": "Мою задачу остановили.", "error": ERROR}
SUMS = {"confirmed_loss": "Подтверждённые потери", "deviation": "Расчётные отклонения", "suspicious": "Операции, которые нужно проверить"}


def short(key: str, result: dict[str, Any], records: int, anon: Anonymizer) -> str:
    """One phrase when a task is finished."""
    if key.startswith("recheck."):
        opening = "Отвечаю на возражения контролёра."
    elif key == "profit":
        opening = OPENING[key] if result.get("count") else ""
    else:
        opening = OPENING.get(key, "") if records or key in ("plan", "documents", "qc") else ""  # nothing was checked: no boasting
    return anon.text(f"{opening} {result.get('summary') or ''}".strip())


def full(key: str, status: str, step: str, result: dict[str, Any], records: int, anon: Anonymizer) -> str:
    """The answer to a person who has asked the agent itself."""
    if status == "running":
        return anon.text(f"Я ещё работаю. {step}".strip())
    if status in STATE:
        return STATE[status]
    said = [short(key, result, records, anon)]
    note = result.get("ai_summary") or ""
    if note and not (result.get("ai") or {}).get("unverified") and not accuses(note):  # a number that is not in the data is never read out
        said.append(anon.text(note))
    if records and (n := len(result.get("limits") or [])):
        said.append(f"Проверено не всё. Ограничений: {n}, они на экране.")
    return " ".join(x for x in said if x)


def outcome(totals: dict[str, Any], count: int, currency: str, failed: int = 0, ready: bool = True) -> str:
    """The last word of the chief. Sums of different kinds are never added together."""
    said = ["Аудит завершён." if ready else "Проверка закончена, но отчёт не собран.", f"Карточек: {count}."] + [f"{name}: {m(totals[k]['amount'].quantize(Decimal(1), ROUND_HALF_UP))} {currency}." for k, name in SUMS.items() if totals[k]["amount"]]
    return " ".join(said + ([f"Не выполнено задач: {failed}."] if failed else []))
