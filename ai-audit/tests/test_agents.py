"""Full audits on DEMO files: without Claude, with the emulator, pause, stop, repeat, restart."""

import asyncio
import json
import threading
import time

import pytest
from sqlalchemy import func, select

from audit.agents import cards
from audit.agents.orchestrator import AuditError
from audit.agents.registry import AGENTS
from audit.agents.tools import calculate, unknown_numbers
from audit.db.models import AgentTask, Audit, Business, Document, Event, Finding, Recommendation, Record, Report
from audit.db.session import session_scope
from tests.claude_emulator import Emulator, fields, prompt
from tests.conftest import settle, xlsx


def tasks(aid):
    with session_scope() as db:
        return {t.key: t for t in db.scalars(select(AgentTask).where(AgentTask.audit_id == aid))}


def status(aid):
    with session_scope() as db:
        return db.get(Audit, aid).status


async def test_audit_without_claude_finds_planted_facts(system, demo_biz):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    await settle(s)
    assert status(aid) == "done"
    ts = tasks(aid)
    assert {t.agent for t in ts.values()} == set(AGENTS) and all(t.status in ("done", "review") and t.attempts == 1 for t in ts.values())
    assert all(t.result["ai"]["status"] == "off" for t in ts.values())
    fs = {f["rule"]: f for f in cards.load(aid)}
    with session_scope() as db:
        facts = db.get(Business, demo_biz).profile["demo_facts"]
        rec = {r.rule: r for r in db.scalars(select(Recommendation))}
        report = db.scalar(select(Report)).data
        started = [e.data["key"] for e in db.scalars(select(Event).where(Event.type == "agent.started"))]
    assert sorted(started) == sorted(ts), "each task runs exactly once"
    for rule, fact in (("CSH-01", "cash_short"), ("STK-01", "shortage"), ("PUR-01", "duplicate_invoice"), ("PUR-03", "short_receipt"), ("PUR-04", "line_error"), ("HRA-01", "double_pay"),
                       ("HRA-02", "ghost_pay"), ("FRD-01", "unrecorded"), ("FRD-03", "double_expense"), ("FIN-02", "power_growth")):
        assert float(fs[rule]["amount"]) == pytest.approx(facts[fact], abs=1), rule
    assert fs["CSH-04"]["extra"]["employee"] == "Официант Третий" and fs["STK-01"]["category"] == "confirmed_loss"
    assert all(f["qc"] == "passed" for f in fs.values())
    assert fs["STK-01"]["number"] in fs["FDC-01"]["overlaps"]
    assert not any(cards.accuses(f["title"], f["problem"]) for f in fs.values())
    assert rec["PRF-02"].saving_kind == "confirmed" and rec["PRF-13"].saving_kind == "forecast"
    assert len(report["sections"]) == 19 and report["head"]["demo"] and "DEMO" in report["head"]["title"]
    assert report["evidence"][0]["records"][0]["document"]


def answer(body):
    """What a well-behaved and a badly-behaved model could send."""
    f, text = fields(body), prompt(body)
    if "focus" in f:
        return {"json": {"business": "Кафе с кухней и баром.", "focus": [{"agent": "cash", "question": "Что с возвратами?"}]}}
    if "hypotheses" in f:
        if len(body["messages"]) == 1:
            return {"tool": ("query_records", {"kind": "refund", "record_ids": [], "date_from": None, "date_to": None, "contains": None, "source": None, "order": "date", "offset": 0})}
        if "кассы" not in body["system"]:
            return {"json": {"summary": "Добавить нечего.", "notes": [], "hypotheses": [], "missing_data": []}}
        seen = json.loads(body["messages"][2]["content"][0]["content"])
        ids = [r["id"] for r in seen["записи"][:2]]
        base = {"risk": "mid", "confidence": 0.9, "alternatives": ["гость передумал"], "checks": ["чек"], "sum_records": True}
        return {"json": {"summary": "Возвраты сосредоточены у одного сотрудника. Сумма 777 777.", "missing_data": ["видео"], "notes": [{"number": "КАС-001", "explanation": "Нужна сверка.", "alternatives": [], "checks": []}],
                         "hypotheses": [{**base, "title": "Возвраты в один час", "problem": "Проверить два возврата", "record_ids": ids}, {**base, "title": "Без доказательств", "problem": "?", "record_ids": [99999999]},
                                        {**base, "title": "Сотрудник украл деньги", "problem": "кража", "record_ids": ids}]}}
    if "verdicts" in f:
        assert "Нужна сверка" not in text, "the controller must not see comments of the author"
        nums = [c["номер"] for c in json.loads(text)["карточки"]]
        return {"json": {"summary": "Проверено.", "verdicts": [{"number": n, "verdict": "reject" if n.startswith("КАС-001") else "doubt" if n.startswith("РИС") else "agree", "reason": "нужен акт"} for n in nums]}}
    if "replies" in f:
        return {"json": {"replies": [{"number": "КАС-001", "decision": "keep", "reason": "записи верны"}]}}
    if "main" in f:
        st = [{"action": "Сверить кассу", "why": "расхождение", "refs": ["КАС-001"]}, {"action": "Без основания", "why": "?", "refs": ["XXX"]}]
        return {"json": {"main": "Главное — касса.", "days_7": st, "days_30": [], "days_90": []}}
    return {"json": {"summary": "Начать с цен.", "notes": [{"rule": "PRF-01", "comment": "Проверить спрос."}]}}


async def test_audit_with_claude_applies_safety_rules(system, demo_biz):
    with session_scope() as db:
        db.get(Business, demo_biz).consent = {"data": True}
        n_records = db.scalar(select(func.count()).select_from(Record))
    e = Emulator(answer)
    s = system(e, workers=1)
    aid = s.orch.create(demo_biz, "me")
    await settle(s)
    ts = tasks(aid)
    assert status(aid) == "done" and "recheck.cash" in ts and ts["cash"].inputs == {} or ts["cash"].status in ("done", "review")
    assert ts["cash"].result["hypotheses"] == {"accepted": 1, "rejected": 2}
    assert ts["cash"].result["ai"]["unverified"] == ["777777"]
    fs = {f["number"]: f for f in cards.load(aid)}
    ai = [f for f in fs.values() if f["origin"] == "claude"]
    assert len(ai) == 1 and ai[0]["category"] == "suspicious" and ai[0]["confidence"] <= 0.6
    with session_scope() as db:
        evid = [db.get(Record, i).amount for i in ai[0]["records"]]
        assert ai[0]["amount"] == sum(evid), "the engine computes the sum, not the model"
        assert db.scalar(select(func.count()).select_from(Record)) == n_records, "an audit never changes the data"
        data = db.scalar(select(Report)).data
    assert fs["КАС-001"]["qc"] == "needs_human" and "Ответ специалиста" in fs["КАС-001"]["qc_note"]
    assert data["summary"] == "Главное — касса." and data["summary_by"] == "claude"
    assert [x["action"] for x in data["plan"]["days_7"]] == ["Сверить кассу"] and len(data["plan"]["days_30"]) > 0
    sent = json.dumps(e.requests, ensure_ascii=False)
    assert "Официант Третий" not in sent and "Мясной двор" not in sent and "Сотрудник-" in sent
    assert "Официант Третий" in fs["КАС-002"]["title"] + fs["КАС-003"]["title"] + fs["КАС-004"]["title"]
    assert "Что с возвратами?" in sent


async def test_photos_need_separate_consent(system, demo_biz):
    with session_scope() as db:
        db.get(Business, demo_biz).consent = {"data": True}
    e = Emulator(answer)
    s = system(e, workers=2)
    s.orch.create(demo_biz, "me")
    await settle(s)
    assert '"type": "image"' not in json.dumps(e.requests)
    with session_scope() as db:
        assert db.scalar(select(func.count()).where(Document.status == "waiting_ai")) == 3


async def test_pause_resume_stop_retry(system, demo_biz):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    s.orch.pause(aid)
    await settle(s)
    assert status(aid) == "paused" and all(t.status == "paused" for t in tasks(aid).values())
    with pytest.raises(AuditError):
        s.orch.create(demo_biz, "me")
    s.orch.resume(aid)
    await settle(s)
    assert status(aid) == "done"
    # a person dismissed a card, then the check is repeated: the decision stays
    with session_scope() as db:
        f = db.scalar(select(Finding).where(Finding.rule == "CSH-01"))
        f.decision, f.decision_note, f.decided_by = "dismissed", "расход найден", "me"
    tid = tasks(aid)["cash"].id
    s.orch.retry(aid, tid)
    before = tasks(aid)
    assert before["cash"].status == "queued" and before["report"].status == "pending" and before["stock"].status in ("done", "review")
    await settle(s)
    f = next(x for x in cards.load(aid) if x["rule"] == "CSH-01")
    assert status(aid) == "done" and f["decision"] == "dismissed" and f["decided_by"] == "me"
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(Report)) == 2
    s.orch.retry(aid)
    s.orch.stop(aid)
    assert status(aid) == "stopped" and all(t.status == "stopped" for t in tasks(aid).values())


async def test_stopped_task_does_not_block_the_audit(system, demo_biz):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    s.orch.stop_task(tasks(aid)["sales"].id)
    await settle(s)
    with session_scope() as db:
        data = db.scalar(select(Report)).data
    assert status(aid) == "done" and any("Не выполнено" in x for x in data["limits"])


async def test_restart_continues_the_audit(system, demo_biz):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    await s.queue.start()
    while tasks(aid)["cash"].status in ("pending", "queued"):
        await asyncio.sleep(0.01)
    await s.queue.stop()  # the server goes down in the middle
    assert status(aid) == "running"
    s2 = system()
    s2.orch.recover()
    await settle(s2)
    assert status(aid) == "done"
    rules = [f["rule"] for f in cards.load(aid)]
    assert rules.count("CSH-01") == 1 and rules.count("STK-01") == 1


async def test_claude_failure_keeps_calculations(system, demo_biz):
    with session_scope() as db:
        db.get(Business, demo_biz).consent = {"data": True}
    s = system(Emulator(lambda b: {"status": 400, "type": "invalid_request_error", "message": "bad"}))
    aid = s.orch.create(demo_biz, "me")
    await settle(s)
    ts = tasks(aid)
    assert status(aid) == "done" and ts["cash"].findings_count == 4 and ts["cash"].result["ai"]["status"] == "error" and ts["cash"].status == "review"


async def test_unconfirmed_evidence_is_never_a_confirmed_loss(system, biz):
    import io

    from audit.documents.service import register
    s = system()
    did = register(biz, io.BytesIO("Инвентаризация 31.01.2025;;;;\nНоменклатура;Ед. изм.;Остаток учётный;Остаток фактический;Цена\nРис;кг;10;8;700\n".encode()), "инвентаризация.csv")
    s.docs.submit(did)
    await settle(s)
    with session_scope() as db:
        for r in db.scalars(select(Record)):
            r.status = "review"
    aid = s.orch.create(biz, "me", include_unconfirmed=True)
    await settle(s)
    f = next(x for x in cards.load(aid) if x["rule"] == "STK-01")
    assert f["category"] == "suspicious" and f["qc"] == "needs_human" and f["amount"] == 1400 and "распознавания" in f["alternatives"][0]


async def test_control_catches_a_changed_amount(system, demo_biz):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    await settle(s)
    with session_scope() as db:
        f = db.scalar(select(Finding).where(Finding.rule == "PUR-01"))
        f.amount = f.amount + 1000
    bad = next(x for x in cards.load(aid) if x["rule"] == "PUR-01")
    assert cards.control(bad, demo_biz)[0] == "failed"


def test_calculator_and_number_guard():
    assert calculate("(1200 + 300) / 2") == 750
    for bad in ("__import__('os')", "2**9999", "a+1", "1/0", "(" * 300):
        with pytest.raises(ValueError):
            calculate(bad)
    assert unknown_numbers("Выручка 1 200 500, а потеря 999 777 за 2026 год, 12%", "сумма 1200500") == ["999777"]


async def test_empty_business_is_refused(system, biz):
    with pytest.raises(AuditError, match="документ"):
        system().orch.create(biz, "me")
    assert xlsx([1])


@pytest.fixture
def slow_first_save(monkeypatch):
    """The first save of the cash auditor lasts long enough to be overtaken by a new attempt."""
    real, entered, calls = cards.save, threading.Event(), []

    def save(audit_id, task_key, *a, **kw):
        if task_key == "cash":
            calls.append(1)
            if len(calls) == 1:
                entered.set()
                time.sleep(1.2)
        return real(audit_id, task_key, *a, **kw)
    monkeypatch.setattr(cards, "save", save)
    return entered


def cash_rules(aid):
    return sorted(f["rule"] for f in cards.load(aid, "cash") if f["origin"] == "engine")


async def test_restart_never_doubles_the_cards(system, demo_biz, slow_first_save):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    await s.queue.start()
    assert await asyncio.to_thread(slow_first_save.wait, 20)
    await s.queue.stop()  # a thread cannot be interrupted: it is still saving
    s2 = system()
    s2.orch.recover()
    await settle(s2)
    await asyncio.sleep(1.3)
    got = cash_rules(aid)
    assert status(aid) == "done" and got.count("CSH-01") == 1, got


async def test_stop_and_repeat_never_doubles_the_cards(system, demo_biz, slow_first_save):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    await s.queue.start()
    assert await asyncio.to_thread(slow_first_save.wait, 20)
    tid = tasks(aid)["cash"].id
    s.orch.stop_task(tid)
    s.orch.retry(aid, tid)
    await s.queue.idle(60)
    await asyncio.sleep(1.3)
    await settle(s)
    got = cash_rules(aid)
    assert status(aid) == "done" and got.count("CSH-01") == 1, got


async def test_stopped_task_leaves_no_cards(system, demo_biz, slow_first_save):
    s = system()
    aid = s.orch.create(demo_biz, "me")
    await s.queue.start()
    assert await asyncio.to_thread(slow_first_save.wait, 20)
    s.orch.stop_task(tasks(aid)["cash"].id)
    await settle(s)
    await asyncio.sleep(1.3)
    assert cash_rules(aid) == []
