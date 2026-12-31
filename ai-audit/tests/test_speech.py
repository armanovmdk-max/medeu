"""What the agents say aloud: every one of them, nothing that is not in the data, no names."""

from decimal import Decimal

from sqlalchemy import select

from audit.agents import cards, speech
from audit.agents.registry import AGENTS
from audit.ai.anonymizer import Anonymizer
from audit.db.models import Event, Record
from audit.db.session import session_scope
from tests.conftest import settle


async def test_every_agent_reports_without_names(system, demo_biz):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    await settle(s)
    with session_scope() as db:
        events = list(db.scalars(select(Event).where(Event.audit_id == aid).order_by(Event.id)))
        names = {x for pair in db.execute(select(Record.employee, Record.counterparty).where(Record.business_id == demo_biz)) for x in pair if x}
    said = {e.agent: e.data["say"] for e in events if e.type == "agent.finished"}
    assert said.keys() == AGENTS.keys() and all(said.values()) and len(set(said.values())) == 13
    shown = {e.agent: e.message for e in events if e.type == "agent.finished"}
    assert names and any(n in x for n in names for x in shown.values()), "the names are on the screen"
    every = [e.data["say"] for e in events if e.data and "say" in e.data]
    assert not [(n, x) for n in names for x in every if n in x], "and are never said"
    assert "Сотрудник-" in said["cash"] and not any(cards.accuses(x) for x in every)

    fs = cards.load(aid)
    last = events[-1]
    assert events[0].data["say"] == speech.START and last.type == "audit.finished"
    loss = cards.totals(fs)["confirmed_loss"]["amount"]
    assert f"Карточек: {len(fs)}." in last.data["say"] and f"Подтверждённые потери: {loss:,.0f} ₸.".replace(",", " ") in last.data["say"]


def test_the_answer_to_a_person_is_careful():
    anon = Anonymizer(["Айгуль Сериковна"], ["ТОО Альфа"])

    def ask(status="done", **result):
        return speech.full("cash", status, "Анализ Claude", {"summary": "Проверено записей: 5.", **result}, 5, anon)

    assert ask() == "Докладываю по кассе. Проверено записей: 5."
    assert ask(ai_summary="Возвраты у Айгуль Сериковна, ТОО Альфа.").endswith("Возвраты у Сотрудник-1, Контрагент-1.")
    assert "777" not in ask(ai_summary="Пропало 777.", ai={"unverified": ["777"]}), "a number that is not in the data"
    assert "укра" not in ask(ai_summary="Кассир украл деньги.")
    assert ask(limits=["нет смен", "нет чеков"]).endswith("Проверено не всё. Ограничений: 2, они на экране.")
    assert ask("running") == "Я ещё работаю. Анализ Claude" and ask("pending") == speech.STATE["pending"] and ask("error") == speech.ERROR
    assert speech.short("stock", {"summary": "Проверка невозможна: нет нужных данных."}, 0, anon) == "Проверка невозможна: нет нужных данных."
    assert speech.short("profit", {"summary": "Рекомендаций: 0. Данных для расчёта экономии не хватает.", "count": 0}, 0, anon).startswith("Рекомендаций: 0")
    assert speech.short("recheck.cash", {"summary": "Перепроверено карточек: 1."}, 1, anon).startswith("Отвечаю на возражения")


def test_the_chief_never_adds_different_sums():
    totals = {k: {"amount": Decimal(x)} for k, x in (("confirmed_loss", "1000.5"), ("deviation", "0"), ("suspicious", "2000000"))}
    assert speech.outcome(totals, 3, "₸") == "Аудит завершён. Карточек: 3. Подтверждённые потери: 1 001 ₸. Операции, которые нужно проверить: 2 000 000 ₸."
    assert speech.outcome(totals, 0, "₸", 2, False).startswith("Проверка закончена, но отчёт не собран.") and speech.outcome(totals, 0, "₸", 2).endswith("Не выполнено задач: 2.")
