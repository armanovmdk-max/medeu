"""What each agent does: deterministic checks first, then Claude with its own instructions."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from audit.agents import cards
from audit.agents.registry import AGENTS, SPECIALISTS, system_prompt
from audit.agents.tools import brief, make_tools, unknown_numbers
from audit.ai.anonymizer import Anonymizer
from audit.ai.client import ClaudeClient, ClaudeError, ClaudeUnavailable, Context, Usage, load_settings
from audit.core.queue import MAX_ATTEMPTS, TemporaryError
from audit.db.models import Audit, Business, Document, Finding, Recommendation, Record, Report
from audit.db.session import session_scope
from audit.engine import taxonomy as tx
from audit.engine.detectors import Detectors, Draft, m, term
from audit.engine.ledger import Ledger
from audit.engine.recommend import Recommender
from audit.engine.values import plural

T = TypeVar("T", bound=BaseModel)
Risk = Literal["high", "mid", "low"]
AgentId = Literal["finance", "cash", "stock", "foodcost", "purchase", "hr", "sales", "fraud", "ocr", "accounting", "profit"]


# ---------- answers of Claude ----------
class Note(BaseModel):
    number: str = Field(description="номер карточки")
    explanation: str = Field(description="что это значит для бизнеса, 1–3 предложения")
    alternatives: list[str] = Field(description="законные объяснения, которых ещё нет в карточке")
    checks: list[str] = Field(description="что проверить человеку, чего ещё нет в карточке")


class Hypothesis(BaseModel):
    title: str
    problem: str
    record_ids: list[int] = Field(description="номера записей-доказательств")
    sum_records: bool = Field(description="true, если сумма отклонения равна сумме этих записей; иначе false")
    risk: Risk
    confidence: float = Field(description="от 0 до 1")
    alternatives: list[str]
    checks: list[str]


class Analysis(BaseModel):
    summary: str
    notes: list[Note]
    hypotheses: list[Hypothesis]
    missing_data: list[str] = Field(description="каких документов не хватает для вывода")


class Focus(BaseModel):
    agent: AgentId
    question: str


class Plan(BaseModel):
    business: str = Field(description="характеристика бизнеса по данным: что продаёт, как устроен учёт, 2–4 предложения")
    focus: list[Focus] = Field(description="вопросы специалистам, не больше двух каждому")


class Verdict(BaseModel):
    number: str
    verdict: Literal["agree", "doubt", "reject"]
    reason: str


class Control(BaseModel):
    summary: str
    verdicts: list[Verdict]


class Reply(BaseModel):
    number: str
    decision: Literal["keep", "withdraw"]
    reason: str


class Recheck(BaseModel):
    replies: list[Reply]


class RecNote(BaseModel):
    rule: str
    comment: str = Field(description="условия, риски и первый шаг, 1–3 предложения")


class Advice(BaseModel):
    summary: str
    notes: list[RecNote]


class Step(BaseModel):
    action: str
    why: str
    refs: list[str] = Field(description="номера карточек или коды рекомендаций")


class Summary(BaseModel):
    main: str = Field(description="главные выводы для собственника, 4–8 предложений")
    days_7: list[Step]
    days_30: list[Step]
    days_90: list[Step]


# ---------- task context ----------
class Interrupted(Exception):
    """The audit was paused or stopped."""


@dataclass
class Task:
    id: int
    audit_id: int
    business_id: int
    key: str
    agent: str
    attempt: int
    inputs: dict[str, Any]
    use_ai: bool
    ledger: Callable[..., Ledger]
    step: Callable[..., None]  # step(text, records=None): saves progress, raises Interrupted
    result: dict[str, Any] = field(default_factory=dict)
    findings: int = 0
    records: int = 0
    documents: set[int] = field(default_factory=set)
    review: bool = False

    async def checkpoint(self) -> None:
        await asyncio.to_thread(self.step, None)


class Work:
    def __init__(self, claude: ClaudeClient, submit_document: Callable[[int], None]):
        self.claude, self.submit_document = claude, submit_document

    async def run(self, t: Task) -> None:
        handlers: dict[str, Callable[[Task], Awaitable[None]]] = {"plan": self.plan, "documents": self.documents, "qc": self.qc, "profit": self.profit, "report": self.report}
        if t.key.startswith("recheck."):
            await self.recheck(t)
        else:
            await handlers.get(t.key, self.specialist)(t)

    # ---------- shared ----------
    async def ask(self, t: Task, extra: str, data: Any, schema: type[T], *, tools: bool = False, system: str | None = None) -> T | None:
        """Claude call with all safety rules. None when Claude is not available: the audit goes on."""
        ai: dict[str, Any] = t.result.setdefault("ai", {"status": "off", "calls": 0, "cost_usd": 0.0, "tokens_in": 0, "tokens_out": 0})
        if not t.use_ai:
            ai["reason"] = "Аудит запущен без Claude."
            return None
        why = await asyncio.to_thread(self.claude.problem, t.business_id, False)
        if why:
            ai.update(status="off", reason=why)
            return None
        s = await asyncio.to_thread(load_settings)
        anon = await asyncio.to_thread(Anonymizer.for_business, t.business_id, s.anonymize)
        text = json.dumps(anon.hide(data), ensure_ascii=False, default=_plain)
        used = [text]
        kit = make_tools(t.ledger(), anon, used) if tools else None

        async def on_step(x: str) -> None:
            await asyncio.to_thread(t.step, f"Claude запрашивает данные — {x}"[:290])

        ctx = Context(f"agent:{t.key}", business_id=t.business_id, audit_id=t.audit_id, agent=t.agent, on_step=on_step, checkpoint=t.checkpoint)
        await asyncio.to_thread(t.step, "Анализ Claude")
        usage = Usage()
        try:
            ans, usage = await self.claude.ask(ctx, system or system_prompt(t.agent, extra), text, schema, tools=kit)
        except ClaudeUnavailable as e:
            ai.update(status="off", reason=str(e))
            return None
        except ClaudeError as e:
            ai.update(status="error", reason=str(e))
            t.review = True
            return None
        except TemporaryError as e:
            if t.attempt < MAX_ATTEMPTS:
                raise
            ai.update(status="error", reason=f"{e}. Повторы не помогли.")
            t.review = True
            return None
        ai.update(status="ok", reason="", cached=usage.cached, calls=ai["calls"] + usage.calls, cost_usd=round(ai["cost_usd"] + float(usage.cost), 4), tokens_in=ai["tokens_in"] + usage.tokens_in,
                  tokens_out=ai["tokens_out"] + usage.tokens_out)
        plain = " ".join(_texts(ans.model_dump()))
        if bad := unknown_numbers(plain, " ".join(used)):
            ai["unverified"] = sorted(set(ai.get("unverified", []) + bad))[:20]
        return schema.model_validate(anon.show(ans.model_dump()))

    def _facts(self, t: Task, agent: str) -> dict[str, Any]:
        led = t.ledger()
        with session_scope() as db:
            b, a = db.get(Business, t.business_id), db.get(Audit, t.audit_id)
            info = {"вид_бизнеса": tx.BUSINESS_KINDS.get(b.kind, b.kind), "описание": (b.profile or {}).get("about", ""), "валюта": b.currency, "данные_DEMO": b.demo,
                    "период": [a.period_from, a.period_to], "учтены_неподтверждённые_записи": a.include_unconfirmed}
        mt = led.metrics()
        return {**info, "покрытие": led.coverage(), "показатели": [
            {"название": x.label, "значение": x.value, "точность": x.status, "формула": x.formula, "замечания": x.warnings} for k in AGENTS[agent].metrics if (x := mt.get(k)) and x.value is not None]}

    def _cards(self, t: Task, fs: list[dict[str, Any]], rows: int = 10, limit: int = 25) -> list[dict[str, Any]]:
        led = t.ledger()
        fs = sorted(fs, key=lambda f: -(f["amount"] or 0))[:limit]
        return [{"номер": f["number"], "категория": cards.CATEGORIES[f["category"]], "название": f["title"], "проблема": f["problem"], "сумма": f["amount"], "формула": f["formula"], "риск": f["risk"],
                 "уверенность": f["confidence"], "объяснения": f["alternatives"], "проверить": f["checks"], "всего_записей": len(f["records"]),
                 "записи": [brief(led.by_id[i]) for i in f["records"][:rows] if i in led.by_id]} for f in fs]

    # ---------- phase 1 ----------
    async def plan(self, t: Task) -> None:
        def survey() -> dict[str, Any]:
            t.step("Проверка подключённых источников")
            led = t.ledger()
            with session_scope() as db:
                st = dict(db.execute(select(Document.status, func.count()).where(Document.business_id == t.business_id).group_by(Document.status)).all())
                src = dict(db.execute(select(Document.source, func.count()).where(Document.business_id == t.business_id, Document.status != "rejected").group_by(Document.source)).all())
                t.documents = set(db.scalars(select(Document.id).where(Document.business_id == t.business_id, Document.status != "rejected")))
            cov = led.coverage()
            t.step("Составление плана проверки", len(led.rows))
            have = set(cov["kinds"])
            plan = [{"agent": a, "possible": bool(set(AGENTS[a].kinds) & have), "data": [tx.KINDS[k] for k in AGENTS[a].kinds if k in have], "missing": [tx.KINDS[k] for k in AGENTS[a].kinds if k not in have]}
                    for a in (*SPECIALISTS, "finance", "fraud")]
            return {"coverage": cov, "documents": st, "sources": src, "plan": plan}

        t.result.update(await asyncio.to_thread(survey))
        cov = t.result["coverage"]
        t.records = cov["records"]
        n = sum(t.result["documents"].values())
        t.result["summary"] = (f"Источников: {len(t.result['sources'])}, документов: {n}, записей в расчёте: {cov['records']}."
                               + (f" Не учтены неподтверждённые записи: {cov['excluded_unconfirmed']}." if cov["excluded_unconfirmed"] else "")
                               + (" Не хватает данных: " + ", ".join(tx.KINDS[k].lower() for k in cov["missing"]) + "." if cov["missing"] else ""))
        ans = await self.ask(t, "Опиши бизнес по данным и задай специалистам конкретные вопросы, на которые можно ответить этими записями.", {**self._facts(t, "chief"), "план": t.result["plan"]}, Plan)
        if ans:
            t.result["business"] = ans.business
            t.result["focus"] = [f.model_dump() for f in ans.focus][:16]

    # ---------- phase 2 ----------
    async def documents(self, t: Task) -> None:
        def pending() -> list[int]:
            with session_scope() as db:
                return list(db.scalars(select(Document.id).where(Document.business_id == t.business_id, Document.status.in_(("uploaded", "queued", "processing")))))

        def waiting_ai() -> list[int]:
            with session_scope() as db:
                return list(db.scalars(select(Document.id).where(Document.business_id == t.business_id, Document.status == "waiting_ai")))

        if t.use_ai and not await asyncio.to_thread(self.claude.problem, t.business_id, True):
            for d in await asyncio.to_thread(waiting_ai):
                await asyncio.to_thread(self.submit_document, d)
        while ids := await asyncio.to_thread(pending):
            await asyncio.to_thread(t.step, f"Ожидаю обработку: {plural(len(ids), 'документ', 'документа', 'документов')}")
            await asyncio.sleep(1)
        await asyncio.to_thread(t.ledger, True)  # new documents have arrived: read the data again

        def quality() -> dict[str, Any]:
            with session_scope() as db:
                docs = [d for d in db.scalars(select(Document).where(Document.business_id == t.business_id, Document.status != "rejected"))]
                left = dict(db.execute(select(Record.document_id, func.count()).where(Record.business_id == t.business_id, Record.status.in_(("review", "recognized"))).group_by(Record.document_id)).all())
                t.documents = {d.id for d in docs}
                return {"unread": [{"id": d.id, "name": d.name, "status": d.status, "why": d.error or "; ".join(d.problems[:2])} for d in docs if d.status in ("error", "waiting_ai")],
                        "unconfirmed": [{"id": i, "name": next((d.name for d in docs if d.id == i), ""), "rows": n} for i, n in sorted(left.items(), key=lambda x: -x[1])]}

        q = await asyncio.to_thread(quality)
        t.result.update(q)
        rows = sum(x["rows"] for x in q["unconfirmed"])
        await self._detect(t)
        if q["unread"] or rows:
            t.review = True
        t.result["summary"] = (f"Проверено документов: {len(t.documents)}. Не прочитано: {len(q['unread'])}. Записей ждут подтверждения человеком: {rows}. "
                               f"Отклонений: {t.findings}.")
        if t.findings or q["unread"]:
            await self._analyse(t, {"не_прочитаны": [{k: x[k] for k in ("status", "why")} for x in q["unread"][:20]], "ждут_подтверждения_строк": rows})

    # ---------- phases 3 and 4 ----------
    async def _detect(self, t: Task) -> Detectors:
        det = Detectors(t.ledger(), on_progress=lambda text, n: t.step(text, n))

        def go() -> None:
            step = AGENTS[t.agent].step
            drafts = det.fraud(cards.load(t.audit_id)) if step == "fraud" else getattr(det, step)()
            ids = cards.save(t.audit_id, t.key, t.agent, drafts, det.led, decisions=t.inputs.get("decisions"))
            t.findings, t.records = len(ids), len(det.seen)
            t.documents |= {det.led.by_id[i].document_id for i in det.seen}
            t.result["limits"] = det.limits

        await asyncio.to_thread(go)
        return det

    async def specialist(self, t: Task) -> None:
        det = await self._detect(t)
        fs = await asyncio.to_thread(cards.load, t.audit_id, t.agent)
        t.result["summary"] = _auto_summary(t, fs, det)
        if t.records:
            await self._analyse(t, {"что_не_удалось_проверить": det.limits})

    async def _analyse(self, t: Task, extra: dict[str, Any]) -> None:
        fs = await asyncio.to_thread(cards.load, t.audit_id, t.agent)
        other = await asyncio.to_thread(cards.load, t.audit_id) if t.agent in ("fraud", "finance") else []
        data = await asyncio.to_thread(lambda: {
            **self._facts(t, t.agent), **extra, "вопросы_руководителя": t.inputs.get("focus", []), "готовые_карточки": self._cards(t, fs),
            "карточки_коллег": [{"номер": f["number"], "название": f["title"], "сумма": f["amount"]} for f in other if f["agent"] != t.agent][:40]})
        ans = await self.ask(t, "Объясни готовые карточки. Проверь по записям вопросы руководителя. Новую гипотезу предлагай, только если нашёл записи-доказательства.", data, Analysis, tools=True)
        if ans is None:
            return
        await asyncio.to_thread(self._apply, t, ans)

    def _apply(self, t: Task, ans: Analysis) -> None:
        led, rejected = t.ledger(), 0
        with session_scope() as db:
            mine = {f.number: f for f in db.scalars(select(Finding).where(Finding.audit_id == t.audit_id, Finding.agent == t.agent))}
            for n in ans.notes:
                f = mine.get(n.number)
                if not f or cards.accuses(n.explanation, *n.alternatives, *n.checks):
                    rejected += 1
                    continue
                f.ai_comment = n.explanation
                f.alternatives = list(dict.fromkeys([*f.alternatives, *n.alternatives]))[:8]
                f.checks = list(dict.fromkeys([*f.checks, *n.checks]))[:8]
        drafts = []
        for h in ans.hypotheses[:10]:
            rows = [led.by_id[i] for i in dict.fromkeys(h.record_ids) if i in led.by_id]
            if not rows or cards.accuses(h.title, h.problem):  # no evidence or an accusation: not accepted
                rejected += 1
                continue
            known = [r for r in rows if r.amount is not None]
            s = sum((r.amount for r in known), Decimal(0)) if h.sum_records and known else None
            drafts.append(Draft("AI", "suspicious", h.title, h.problem, f"Σ сумм указанных записей ({len(known)}) = {m(s)}" if s is not None else "Гипотеза Claude: сумма не рассчитывается", s,
                                max((r.date for r in rows if r.date), default=None), [term("записи", known)] if s is not None else [], [r.id for r in rows], h.risk,
                                min(0.6, max(0.1, h.confidence)), h.alternatives, h.checks))
        ids = cards.save(t.audit_id, t.key, t.agent, drafts, led, origin="claude", decisions=t.inputs.get("decisions"))
        t.findings += len(ids)
        if not cards.accuses(ans.summary):
            t.result["ai_summary"] = ans.summary
        t.result["missing_data"] = ans.missing_data[:10]
        t.result["hypotheses"] = {"accepted": len(ids), "rejected": rejected}

    # ---------- independent control ----------
    async def qc(self, t: Task) -> None:
        def control() -> tuple[list[dict[str, Any]], dict[str, int]]:
            fs = cards.load(t.audit_id)
            seen: set[int] = set()
            count = {"passed": 0, "failed": 0, "needs_human": 0}
            verdicts = {}
            for f in fs:
                verdicts[f["id"]] = v = cards.control(f, t.business_id)
                count[v[0]] += 1
                seen.update(f["records"])
                t.step(f"Пересчёт карточки {f['number']}", len(seen))
            same = cards.overlaps([f for f in fs if verdicts[f["id"]][0] != "failed"])
            with session_scope() as db:
                for f in db.scalars(select(Finding).where(Finding.audit_id == t.audit_id)):
                    f.qc, f.qc_note = verdicts[f.id]
                    f.calc = {**f.calc, "overlaps": same.get(f.id, [])}
            t.records = len(seen)
            t.documents = {d for f in fs for d in f["documents"]}
            return cards.load(t.audit_id), count

        fs, count = await asyncio.to_thread(control)
        t.result.update(count=count, disputed={})
        t.result["summary"] = (f"Пересчитано карточек: {len(fs)}. Подтвердились: {count['passed']}, нужно решение человека: {count['needs_human']}, не подтвердились: {count['failed']}.")
        live = [f for f in fs if f["qc"] != "failed"]
        if not live:
            return
        data = await asyncio.to_thread(lambda: {"карточки": [{k: v for k, v in c.items() if k != "уверенность"} for c in self._cards(t, live, rows=14, limit=40)]})
        ans = await self.ask(t, "Проверь каждую карточку независимо. agree — вывод следует из записей; doubt — нужны ещё документы; reject — вывод не следует из записей или есть "
                                "очевидное обычное объяснение. В reason назови конкретную причину.", data, Control)
        if ans is None:
            return
        by_no = {f["number"]: f for f in live}
        disputed: dict[str, list[dict[str, str]]] = {}
        with session_scope() as db:
            for v in ans.verdicts:
                f = by_no.get(v.number)
                if not f:
                    continue
                row = db.get(Finding, f["id"])
                if v.verdict == "agree":
                    row.qc_note += f" Контролёр согласен: {v.reason}"
                else:
                    row.qc = "needs_human"
                    row.qc_note += f" Контролёр {'сомневается' if v.verdict == 'doubt' else 'не согласен'}: {v.reason}"
                    if v.verdict == "reject":
                        disputed.setdefault(f["agent"], []).append({"number": v.number, "reason": v.reason})
        t.result["ai_summary"] = ans.summary
        t.result["disputed"] = disputed  # the orchestrator returns these cards to their authors

    async def recheck(self, t: Task) -> None:
        """The author answers the objections of the controller."""
        why = {d["number"]: d["reason"] for d in t.inputs.get("disputed", [])}
        fs = [f for f in await asyncio.to_thread(cards.load, t.audit_id, t.agent) if f["number"] in why]
        t.records = len({i for f in fs for i in f["records"]})
        t.documents = {d for f in fs for d in f["documents"]}
        data = await asyncio.to_thread(lambda: {"возражения": why, "карточки": self._cards(t, fs, rows=20)})
        ans = await self.ask(t, "Независимый контролёр не согласен с твоими карточками. Перепроверь записи инструментами. keep — вывод верен, приведи довод; withdraw — контролёр прав.", data, Recheck, tools=True)
        kept = gone = 0
        with session_scope() as db:
            for r in ans.replies if ans else []:
                f = next((x for x in fs if x["number"] == r.number), None)
                if not f:
                    continue
                row = db.get(Finding, f["id"])
                row.qc_note += f" Ответ специалиста: {r.reason}"
                if r.decision == "withdraw":
                    row.qc = "failed"
                    gone += 1
                else:
                    kept += 1
        t.review = bool(kept) or ans is None
        t.result["summary"] = f"Перепроверено карточек: {len(fs)}. Отозвано: {gone}, оставлено на решение человека: {len(fs) - gone}."

    # ---------- phase 5 ----------
    async def profit(self, t: Task) -> None:
        def calc() -> list[dict[str, Any]]:
            led = t.ledger()
            t.step("Расчёт возможной экономии", len(led.rows))
            items = Recommender(Detectors(led), cards.load(t.audit_id)).run()
            with session_scope() as db:
                for r in items:
                    db.add(Recommendation(audit_id=t.audit_id, rule=r.rule, title=r.title[:300], problem=r.problem, cause=r.cause, solution=r.solution, saving_kind=r.saving_kind,
                                          saving_month=r.saving_month, profit_month=r.profit_month, once=r.once, formula=r.formula, days=r.days, cost=r.cost, priority=r.priority,
                                          records=list(dict.fromkeys(r.records)), documents=list(dict.fromkeys(led.by_id[i].document_id for i in r.records if i in led.by_id)),
                                          finding_ids=r.finding_ids, details=r.details))
                    t.documents |= {led.by_id[i].document_id for i in r.records if i in led.by_id}
            t.records = len({i for r in items for i in r.records})
            return [{"rule": r.rule, "название": r.title, "проблема": r.problem, "причина": r.cause, "решение": r.solution, "экономия_в_месяц": r.saving_month, "прибыль_в_месяц": r.profit_month,
                     "разовый_эффект": r.once, "вид": r.saving_kind, "расчёт": r.formula} for r in items]

        items = await asyncio.to_thread(calc)
        t.result["count"] = len(items)
        t.result["summary"] = f"Рекомендаций: {len(items)}." + ("" if items else " Данных для расчёта экономии не хватает.")
        if not items:
            return
        ans = await self.ask(t, "Для каждой рекомендации напиши условия, риски и первый шаг. Новых сумм не называй.", {**await asyncio.to_thread(self._facts, t, "profit"), "рекомендации": items}, Advice)
        if ans:
            t.result["ai_summary"] = ans.summary
            notes = {n.rule: n.comment for n in ans.notes if not cards.accuses(n.comment)}
            with session_scope() as db:
                for r in db.scalars(select(Recommendation).where(Recommendation.audit_id == t.audit_id)):
                    r.ai_comment = notes.get(r.rule, "")

    async def report(self, t: Task) -> None:
        from audit.reports import build

        await asyncio.to_thread(t.step, "Сборка отчёта", len(t.ledger().rows))
        data = await asyncio.to_thread(build.build, t.audit_id, t.ledger())
        fs = [f for f in await asyncio.to_thread(cards.load, t.audit_id) if f["qc"] != "failed" and f["decision"] != "dismissed"]
        t.records, t.documents = len(t.ledger().rows), {r.document_id for r in t.ledger().rows}
        ans = await self.ask(t, "Напиши главный вывод и план действий. Каждый шаг опирай на номера карточек или коды рекомендаций. Сначала то, что останавливает потери.", {
            **await asyncio.to_thread(self._facts, t, "finance"), "итоги": data["totals"],
            "карточки": [{"номер": f["number"], "название": f["title"], "сумма": f["amount"], "категория": cards.CATEGORIES[f["category"]], "контроль": cards.QC[f["qc"]]} for f in fs][:60],
            "рекомендации": [{k: r[k] for k in ("rule", "title", "saving_month", "profit_month", "once", "days", "priority")} for r in data["recommendations"]],
            "не_проверено": data["limits"][:20]}, Summary)
        if ans and not cards.accuses(ans.main):
            build.apply_ai(data, ans.model_dump())
        data["ai"] = await asyncio.to_thread(build.ai_usage, t.audit_id)
        with session_scope() as db:
            db.add(Report(audit_id=t.audit_id, data=data))
        t.result["summary"] = f"Отчёт готов: разделов {len(data['sections'])}, карточек {len(fs)}, рекомендаций {len(data['recommendations'])}."


def _auto_summary(t: Task, fs: list[dict[str, Any]], det: Detectors) -> str:
    if not t.records:
        return "Проверка невозможна: нет нужных данных. " + " ".join(det.limits)
    if not fs:
        return f"Проверено записей: {t.records}. Отклонений не найдено."
    top = max(fs, key=lambda f: f["amount"] or 0)
    return (f"Проверено записей: {t.records}. Найдено: {plural(len(fs), 'отклонение', 'отклонения', 'отклонений')}. "
            f"Самое крупное: {top['title']}" + (f" — {m(top['amount'])}." if top["amount"] else "."))


def _plain(x: Any) -> Any:
    if isinstance(x, Decimal):
        return int(x) if x == x.to_integral_value() else round(float(x), 2)
    return x.isoformat() if isinstance(x, date) else str(x)


def _texts(x: Any) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for k, v in x.items() if k not in ("number", "record_ids", "refs", "rule") for s in _texts(v)]
    return [s for v in x for s in _texts(v)] if isinstance(x, list) else []
