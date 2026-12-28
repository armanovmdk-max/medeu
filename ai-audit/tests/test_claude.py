"""Claude client against the local emulator: consent, budget, retries, tools, refusals, log."""

import asyncio
import json
from decimal import Decimal

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from audit.ai import client as cl
from audit.ai.anonymizer import Anonymizer
from audit.core.queue import TemporaryError
from audit.db.models import ApiCall, Business, Document, Record
from audit.db.session import session_scope
from tests.claude_emulator import Emulator


class Answer(BaseModel):
    text: str


class Args(BaseModel):
    x: int


def calls():
    with session_scope() as db:
        return list(db.scalars(select(ApiCall).order_by(ApiCall.id)))


async def test_no_key_and_no_consent(system, biz):
    s = system()
    assert "ключ" in s.claude.problem(biz)
    s = system(Emulator(lambda b: {"json": {"text": "ok"}}))
    assert s.claude.problem(biz) is None
    with session_scope() as db:
        db.get(Business, biz).consent = {"data": True}
    assert s.claude.problem(biz) is None and "фотограф" in s.claude.problem(biz, True)
    with session_scope() as db:
        db.get(Business, biz).consent = {}
    with pytest.raises(cl.ClaudeUnavailable, match="согласия"):
        await s.claude.ask(cl.Context("t", business_id=biz), "s", "q", Answer)


async def test_answer_usage_cost_and_cache(system, biz):
    e = Emulator(lambda b: {"json": {"text": "да"}}, usage=(1_000_000, 100_000))
    s = system(e)
    cl.save_settings(cl.ClaudeSettings(month_budget_usd=100, audit_budget_usd=100))
    a, u = await s.claude.ask(cl.Context("t", business_id=biz, agent="cash"), "s", "q", Answer)
    assert a.text == "да" and u.calls == 1 and u.cost == Decimal("6.0")  # 1M × $4 + 0.1M × $20
    a, u = await s.claude.ask(cl.Context("t", business_id=biz), "s", "q", Answer)
    assert u.cached and len(e.requests) == 1
    log = calls()
    assert [c.status for c in log] == ["ok", "cached"] and log[0].request_id == "req_test" and log[0].cost_usd == Decimal("6")
    b = e.requests[0]
    assert b["model"] == "claude-opus-5-6" and b["fallbacks"] == "default" and b["output_config"]["effort"] == "medium"
    assert "server-side-fallback-2026-07-01" in e.headers[0]["anthropic-beta"]


async def test_tool_loop_and_wrong_arguments(system, biz):
    steps = [{"tool": ("double", {"x": "нет"})}, {"tool": ("double", {"x": 21})}, {"json": {"text": "42"}}]
    e = Emulator(lambda b: steps[len(e.requests) - 1])
    s = system(e)
    tool = cl.Tool("double", "умножить", Args, lambda a: a.x * 2)
    a, _ = await s.claude.ask(cl.Context("t", business_id=biz), "s", "q", Answer, tools=[tool])
    last = e.requests[-1]["messages"]
    assert a.text == "42" and last[2]["content"][0]["is_error"] is True and last[4]["content"][0]["content"] == "42"
    assert e.requests[0]["tools"][0]["strict"] is True


async def test_errors(system, biz):
    s = system(Emulator(lambda b: {"stop": "refusal"}))
    ctx = cl.Context("t", business_id=biz)
    with pytest.raises(cl.ClaudeError, match="отказался"):
        await s.claude.ask(ctx, "s", "q", Answer)
    s = system(Emulator(lambda b: {"json": {"text": "x"}, "stop": "max_tokens"}))
    with pytest.raises(cl.ClaudeError, match="лимит"):
        await s.claude.ask(ctx, "s", "q", Answer)
    e = Emulator(lambda b: {"text": "не json"})
    with pytest.raises(cl.ClaudeError, match="схеме"):
        await system(e).claude.ask(ctx, "s", "q", Answer)
    assert len(e.requests) == 2
    with pytest.raises(cl.ClaudeUnavailable, match="ключ не принят"):
        await system(Emulator(lambda b: {"status": 401, "type": "authentication_error"})).claude.ask(ctx, "s", "q", Answer)
    with pytest.raises(TemporaryError) as err:
        await system(Emulator(lambda b: {"status": 429, "type": "rate_limit_error", "headers": {"retry-after": "0"}})).claude.ask(ctx, "s", "q", Answer)
    assert err.value.retry_after == 0
    assert all("sk-ant" not in (c.error or "") for c in calls())


async def test_budget_is_never_exceeded_by_parallel_calls(system, biz):
    cl.save_settings(cl.ClaudeSettings(month_budget_usd=0.5, audit_budget_usd=0.5, max_output_tokens=8000, max_parallel=8))
    e = Emulator(lambda b: {"json": {"text": b["messages"][0]["content"][0]["text"]}}, usage=(1000, 8000))
    s = system(e)

    async def one(i):
        try:
            await s.claude.ask(cl.Context("t", business_id=biz, audit_id=1), "s", f"q{i}", Answer)
            return 1
        except cl.BudgetExceeded:
            return 0
    ok = sum(await asyncio.gather(*(one(i) for i in range(10))))
    assert 1 <= ok <= 3 and cl.spent(1) <= Decimal("0.5")
    assert any(c.status == "blocked" for c in calls())


async def test_connection_test_and_models(system, env):
    s = system(Emulator(lambda b: {"json": {"ok": True}}))
    r = await s.claude.test()
    assert r["ok"] and r["model"] == "claude-opus-5-6"
    assert (await s.claude.models())[0]["usable"] is True


def test_anonymizer(biz):
    with session_scope() as db:
        d = Document(business_id=biz, name="x", fmt="csv", sha256="0", size=1, stored_as="x")
        db.add(d)
        db.flush()
        db.add_all([Record(business_id=biz, document_id=d.id, source="file", kind="payroll", employee="Айгуль Сериковна", counterparty="ТОО Ромашка")])
    a = Anonymizer.for_business(biz)
    src = "Выплата: айгуль сериковна, ТОО Ромашка, +7 701 123 45 67, ИИН 900101300123, KZ12ABCD123456789012, KZ34 125K ZT20 0130 0335, a@b.kz, сумма 1 200 000"
    h = a.text(src)
    for secret in ("айгуль", "Ромашка", "701 123", "900101300123", "KZ12", "KZ34", "a@b.kz"):
        assert secret not in h
    assert "1 200 000" in h and "Сотрудник-1" in h
    assert "Айгуль Сериковна" in a.restore(h) and json.dumps(a.hide({"a": [src]}))
