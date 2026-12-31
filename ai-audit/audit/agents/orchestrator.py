"""Claude Orchestrator: plan of tasks, order, parallelism, pause, stop, repeat.

State lives in the database, each agent task is a job of the persistent queue.
After a restart the audit continues from the last finished task.
"""

from __future__ import annotations

import json
import threading
from datetime import date
from typing import Any

from sqlalchemy import delete, select

from audit.agents import cards, speech
from audit.agents.cards import Interrupted
from audit.agents.registry import AGENTS, PHASES, PLAN
from audit.agents.work import Task, Work, _plain
from audit.ai.anonymizer import Anonymizer
from audit.ai.client import ClaudeClient
from audit.core.events import emit
from audit.core.logging import get_logger
from audit.core.queue import MAX_ATTEMPTS, JobQueue, TemporaryError, in_thread
from audit.db.models import AgentTask, Audit, Business, Document, Finding, Recommendation, utcnow
from audit.db.session import session_scope
from audit.engine.ledger import Ledger, Scope, load
from audit.engine.values import plural

log = get_logger("orchestrator")
FINISHED = ("done", "review", "error", "stopped")
JOB = "agent"


class AuditError(ValueError):
    """The requested action is impossible in the current state."""


class Orchestrator:
    def __init__(self, claude: ClaudeClient, queue: JobQueue, submit_document: Any) -> None:
        self.queue = queue
        self.work = Work(claude, submit_document)
        self._ledgers: dict[int, Ledger] = {}
        self._guard = threading.RLock()
        queue.register(JOB, self._run)

    # ---------- data snapshot ----------
    def ledger(self, audit_id: int, fresh: bool = False) -> Ledger:
        """All agents of one audit work with the same snapshot of records."""
        with self._guard:
            if fresh or audit_id not in self._ledgers:
                with session_scope() as db:
                    scope = scope_of(db.get(Audit, audit_id))
                led = load(scope)
                led.metrics()
                for g in ("sale", "refund", "void", "discount", "expense", "payroll", "purchase", "writeoff"):
                    led.primary(g)
                if len(self._ledgers) > 3:
                    self._ledgers.pop(next(iter(self._ledgers)))
                self._ledgers[audit_id] = led
            return self._ledgers[audit_id]

    # ---------- commands of the user ----------
    def create(self, business_id: int, user: str, *, title: str = "", period_from: date | None = None, period_to: date | None = None, branches: list[str] | None = None,
               sources: list[str] | None = None, include_unconfirmed: bool = False, use_ai: bool = True) -> int:
        with session_scope() as db:
            b = db.get(Business, business_id)
            if not b:
                raise AuditError("Предприятие не найдено")
            if not db.scalar(select(Document.id).where(Document.business_id == business_id, Document.status != "rejected").limit(1)):
                raise AuditError("Сначала загрузите хотя бы один документ")
            if period_from and period_to and period_from > period_to:
                raise AuditError("Начало периода позже конца")
            if db.scalar(select(Audit.id).where(Audit.business_id == business_id, Audit.status.in_(("running", "paused"))).limit(1)):
                raise AuditError("По этому предприятию уже идёт аудит. Дождитесь завершения или остановите его")
            now = utcnow()
            a = Audit(business_id=business_id, title=(title or f"{'DEMO · ' if b.demo else ''}Аудит от {now:%d.%m.%Y}")[:200], period_from=period_from, period_to=period_to, branches=branches or [],
                      sources=sources or [], include_unconfirmed=include_unconfirmed, use_ai=use_ai, status="running", created_by=user, started_at=now, resumed_at=now)
            db.add(a)
            db.flush()
            db.add_all([AgentTask(audit_id=a.id, key=k, agent=ag, title=t, phase=p, depends_on=list(d)) for k, ag, t, p, d in PLAN])
            aid = a.id
        emit("audit.started", "Аудит начат", business_id=business_id, audit_id=aid, agent="chief", say=speech.START)
        self.advance(aid)
        return aid

    def pause(self, audit_id: int) -> None:
        with self._guard, session_scope() as db:
            a = self._audit(db, audit_id, "running")
            a.status = "paused"
            self._stop_clock(a)
            for t in self._tasks(db, audit_id):
                if t.status in ("pending", "queued"):
                    t.status = "paused"
            biz = a.business_id
        emit("audit.paused", "Аудит приостановлен. Начатые запросы завершатся и сохранятся", business_id=biz, audit_id=audit_id, level="warning")

    def resume(self, audit_id: int) -> None:
        with self._guard, session_scope() as db:
            a = self._audit(db, audit_id, "paused")
            self._start_clock(a)
            for t in self._tasks(db, audit_id):
                if t.status == "paused":
                    t.status = "pending"
            biz = a.business_id
        emit("audit.resumed", "Аудит продолжен", business_id=biz, audit_id=audit_id)
        self.advance(audit_id)

    def stop(self, audit_id: int) -> None:
        with self._guard, session_scope() as db:
            a = self._audit(db, audit_id, "running", "paused")
            self._stop_clock(a)
            a.status, a.finished_at = "stopped", utcnow()
            ids = [t.id for t in self._tasks(db, audit_id) if t.status not in FINISHED]
            for t in self._tasks(db, audit_id):
                if t.id in ids:
                    t.status, t.finished_at, t.step = "stopped", utcnow(), ""
            biz = a.business_id
        for i in ids:
            self.queue.cancel(JOB, i)
        emit("audit.stopped", "Аудит остановлен. Результаты завершённых задач сохранены", business_id=biz, audit_id=audit_id, level="warning")

    def stop_task(self, task_id: int) -> None:
        with self._guard, session_scope() as db:
            t = db.get(AgentTask, task_id)
            if not t or t.status in FINISHED:
                raise AuditError("Задача уже завершена")
            t.status, t.finished_at, t.step = "stopped", utcnow(), ""
            aid, agent, title, biz = t.audit_id, t.agent, t.title, db.get(Audit, t.audit_id).business_id
        self.queue.cancel(JOB, task_id)
        emit("agent.stopped", f"Задача остановлена: {title}", business_id=biz, audit_id=aid, agent=agent, level="warning", task_id=task_id)
        self.advance(aid)

    def retry(self, audit_id: int, task_id: int | None = None) -> None:
        """Repeat one task and everything that depends on it, or the whole audit."""
        with self._guard, session_scope() as db:
            a = self._audit(db, audit_id, "done", "stopped", "error", "running")
            ts = {t.key: t for t in self._tasks(db, audit_id)}
            if task_id is None:
                keys = set(ts)
            else:
                t0 = next((t for t in ts.values() if t.id == task_id), None)
                if not t0:
                    raise AuditError("Задача не найдена")
                keys = {t0.key}
                while more := {k for k, t in ts.items() if k not in keys and set(t.depends_on) & keys}:
                    keys |= more
            if any(ts[k].status in ("running", "queued") for k in keys):
                raise AuditError("Одна из этих задач ещё выполняется. Дождитесь её или остановите")
            for k in list(keys):
                if k.startswith("recheck.") and "qc" in keys:  # created anew when the controller disagrees again
                    db.delete(ts[k])
                    keys.discard(k)
            for k in keys:
                self._reset(db, ts[k])
            if a.status != "running":
                self._start_clock(a)
                a.finished_at, a.error = None, ""
            biz, names = a.business_id, sorted({AGENTS[ts[k].agent].title for k in keys})
        if task_id is None or "documents" in keys or "plan" in keys:
            with self._guard:
                self._ledgers.pop(audit_id, None)
        emit("audit.retry", "Повторная проверка: " + ", ".join(names), business_id=biz, audit_id=audit_id)
        self.advance(audit_id)

    # ---------- state ----------
    @staticmethod
    def _audit(db: Any, audit_id: int, *allowed: str) -> Audit:
        a = db.get(Audit, audit_id)
        if not a:
            raise AuditError("Аудит не найден")
        if a.status not in allowed:
            raise AuditError({"running": "Аудит уже идёт", "paused": "Аудит на паузе", "done": "Аудит уже завершён", "stopped": "Аудит остановлен"}.get(a.status, "Действие сейчас недоступно"))
        return a

    @staticmethod
    def _tasks(db: Any, audit_id: int) -> list[AgentTask]:
        return list(db.scalars(select(AgentTask).where(AgentTask.audit_id == audit_id).order_by(AgentTask.phase, AgentTask.id)))

    @staticmethod
    def _stop_clock(a: Audit) -> None:
        if a.resumed_at:
            a.active_ms += round((utcnow() - a.resumed_at).total_seconds() * 1000)
            a.resumed_at = None

    @staticmethod
    def _start_clock(a: Audit) -> None:
        a.status, a.resumed_at = "running", utcnow()

    @staticmethod
    def _reset(db: Any, t: AgentTask) -> None:
        old = list(db.scalars(select(Finding).where(Finding.audit_id == t.audit_id, Finding.task_key == t.key)))
        keep = {f.calc["fp"]: [f.decision, f.decision_note, f.decided_by] for f in old if f.decision != "open" and (f.calc or {}).get("fp")}
        for f in old:
            db.delete(f)
        if t.key == "profit":
            db.execute(delete(Recommendation).where(Recommendation.audit_id == t.audit_id))
        if t.key in ("profit", "report"):
            t.depends_on = [d for d in t.depends_on if not d.startswith("recheck.")]
        t.inputs = {**{k: v for k, v in (t.inputs or {}).items() if k == "decisions"}, **({"decisions": {**(t.inputs or {}).get("decisions", {}), **keep}} if keep else {})}
        t.status, t.step, t.error, t.result, t.attempts = "pending", "", "", {}, 0
        t.records_done, t.documents, t.findings_count, t.started_at, t.finished_at = 0, [], 0, None, None

    def advance(self, audit_id: int) -> None:
        """Queue every task whose predecessors are finished; close the audit when nothing is left."""
        with self._guard:
            with session_scope() as db:
                a = db.get(Audit, audit_id)
                if not a or a.status != "running":
                    return
                ts = self._tasks(db, audit_id)
                state = {t.key: t.status for t in ts}
                ready = []
                for t in ts:
                    if t.status == "pending" and all(state.get(d, "done") in FINISHED for d in t.depends_on):
                        t.status = "queued"  # so that a parallel call does not queue it twice
                        ready.append(t.id)
                over = all(s in FINISHED for s in state.values())
                if over:
                    self._stop_clock(a)
                    a.finished_at = utcnow()
                    a.status = "done" if state.get("report") in ("done", "review") else "error"
                    a.error = "" if a.status == "done" else "Отчёт не собран: повторите задачу «Предварительный отчёт»"
                    failed = [t.title for t in ts if t.status in ("error", "stopped")]
                    info = (a.business_id, db.get(Business, a.business_id).currency, a.status, a.active_ms, failed)
            for i in ready:
                self.queue.enqueue(JOB, i)
        if over:
            biz, currency, status, ms, failed = info
            found = cards.load(audit_id)
            n = len(found)
            text = f"Аудит завершён за {_time(ms)}. Карточек: {n}." + (" Не выполнено: " + ", ".join(failed) + "." if failed else "")
            emit("audit.finished", text, business_id=biz, audit_id=audit_id, agent="chief", level="success" if status == "done" and not failed else "warning",
                 say=speech.outcome(cards.totals(found), n, currency, len(failed), status == "done"))

    def recover(self) -> None:
        """After a restart: unfinished audits go on."""
        with session_scope() as db:
            ids = list(db.scalars(select(Audit.id).where(Audit.status == "running")))
            for t in db.scalars(select(AgentTask).where(AgentTask.audit_id.in_(ids), AgentTask.status == "queued")):
                t.status = "pending"
        for i in ids:
            self.advance(i)

    # ---------- execution ----------
    async def _run(self, task_id: int, _payload: dict) -> None:
        t = await in_thread(self._begin, task_id)
        if t is None:
            return
        try:
            await self.work.run(t)
        except Interrupted:
            await in_thread(self._interrupted, t)
            return
        except TemporaryError as e:
            if t.attempt < MAX_ATTEMPTS:
                await in_thread(self._waiting, t, str(e))
            raise
        await in_thread(self._end, t)
        await in_thread(self.advance, t.audit_id)

    def _begin(self, task_id: int) -> Task | None:
        with self._guard, session_scope() as db:  # a stop at the same moment must not be overwritten
            row = db.get(AgentTask, task_id)
            if not row or row.status not in ("queued", "running"):
                return None
            a = db.get(Audit, row.audit_id)
            if a.status != "running":
                if row.status == "running":
                    row.status = "paused" if a.status == "paused" else "stopped"
                return None
            db.execute(delete(Finding).where(Finding.audit_id == a.id, Finding.task_key == row.key))  # leftovers of an interrupted attempt
            if row.key == "profit":
                db.execute(delete(Recommendation).where(Recommendation.audit_id == a.id))
            row.status, row.step, row.error = "running", "Подготовка данных", ""
            row.attempts += 1
            row.started_at = row.started_at or utcnow()
            plan = db.scalar(select(AgentTask).where(AgentTask.audit_id == a.id, AgentTask.key == "plan"))
            focus = [f["question"] for f in (plan.result or {}).get("focus", []) if f["agent"] == row.agent and row.key != "plan"]
            inputs = {**(row.inputs or {}), "focus": focus}
            aid, biz, key, agent = a.id, a.business_id, row.key, row.agent

            t = Task(id=task_id, audit_id=aid, business_id=biz, key=key, agent=agent, attempt=row.attempts, inputs=inputs, use_ai=a.use_ai,
                     ledger=lambda fresh=False: self.ledger(aid, fresh), step=lambda text, n=None: self._step(task_id, aid, biz, agent, text, n))
            title = row.title
        emit("agent.started", f"{AGENTS[agent].title}: {title}", business_id=biz, audit_id=aid, agent=agent, task_id=task_id, key=key)
        return t

    def _step(self, task_id: int, audit_id: int, biz: int, agent: str, text: str | None, records: int | None) -> None:
        with session_scope() as db:
            a, t = db.get(Audit, audit_id), db.get(AgentTask, task_id)
            if a.status != "running" or not t or t.status != "running":
                raise Interrupted
            if text is None:
                return
            t.step = text[:300]
            if records is not None:
                t.records_done = records
            done = t.records_done
        emit("agent.step", text, business_id=biz, audit_id=audit_id, agent=agent, store=False, task_id=task_id, records=done)

    def _interrupted(self, t: Task) -> None:
        with self._guard, session_scope() as db:
            row, a = db.get(AgentTask, t.id), db.get(Audit, t.audit_id)
            if row and row.status == "running":
                row.status, row.step = ("paused" if a.status == "paused" else "pending" if a.status == "running" else "stopped"), ""
                row.attempts = 0
        self.advance(t.audit_id)  # the audit may have been resumed in the meantime

    def _waiting(self, t: Task, why: str) -> None:
        with session_scope() as db:
            row = db.get(AgentTask, t.id)
            if row and row.status == "running":
                row.step = f"{why}. Повторю автоматически"[:300]
        emit("agent.waiting", f"{AGENTS[t.agent].title}: {why}. Повторю автоматически", business_id=t.business_id, audit_id=t.audit_id, agent=t.agent, level="warning", task_id=t.id, say=speech.WAIT)

    def _end(self, t: Task) -> None:
        with self._guard, session_scope() as db:
            row = db.get(AgentTask, t.id)
            if not row or row.status != "running":
                return  # stopped while finishing
            high = any(f["risk"] == "high" and f["decision"] == "open" for f in cards.load(t.audit_id, t.agent)) if t.key not in ("plan", "report", "profit", "qc") else False
            row.status = "review" if t.review or high else "done"
            row.result = json.loads(json.dumps(t.result, ensure_ascii=False, default=_plain))
            row.records_done, row.documents, row.findings_count = t.records, sorted(t.documents), t.findings
            row.finished_at, row.step = utcnow(), ""
            if t.key == "qc" and (disputed := t.result.get("disputed")):
                for agent, items in disputed.items():
                    key = f"recheck.{agent}"
                    db.add(AgentTask(audit_id=t.audit_id, key=key, agent=agent, title="Ответ на возражения контролёра", phase=4, depends_on=["qc"], inputs={"disputed": items}))
                    for x in self._tasks(db, t.audit_id):
                        if x.key in ("profit", "report"):
                            x.depends_on = [*x.depends_on, key]
                db.flush()
            next_agents = [(x.agent, x.key) for x in self._tasks(db, t.audit_id) if t.key in x.depends_on and x.agent != t.agent]
            status, found, title = row.status, row.findings_count, row.title
        said = speech.short(t.key, t.result, t.records, Anonymizer.for_business(t.business_id))
        emit("agent.finished", f"{AGENTS[t.agent].title}: {t.result.get('summary') or title}", business_id=t.business_id, audit_id=t.audit_id, agent=t.agent,
             level="warning" if status == "review" else "success", task_id=t.id, status=status, records=t.records, findings=found, say=said)
        for agent in dict.fromkeys(a for a, _ in next_agents):
            emit("agent.handoff", f"{AGENTS[t.agent].title} → {AGENTS[agent].title}: " + (plural(found, "карточка", "карточки", "карточек") if found else f"записей {t.records}"),
                 business_id=t.business_id, audit_id=t.audit_id, agent=t.agent, from_agent=t.agent, to_agent=agent, findings=found, records=t.records)

    def failed(self, kind: str, ref: int, err: str) -> None:
        if kind != JOB:
            return
        with self._guard, session_scope() as db:
            row = db.get(AgentTask, ref)
            if not row or row.status != "running":
                return
            row.status, row.error, row.step, row.finished_at = "error", err[:2000], "", utcnow()
            aid, agent, biz = row.audit_id, row.agent, db.get(Audit, row.audit_id).business_id
        emit("agent.error", f"{AGENTS[agent].title}: ошибка. {err[:300]}", business_id=biz, audit_id=aid, agent=agent, level="error", task_id=ref, say=speech.ERROR)
        self.advance(aid)

    # ---------- view ----------
    def progress(self, audit_id: int) -> dict[str, Any]:
        """Real progress against the 60-minute scenario. Nothing is estimated from the clock."""
        with session_scope() as db:
            a = db.get(Audit, audit_id)
            ts = self._tasks(db, audit_id)
            ms = a.active_ms + (round((utcnow() - a.resumed_at).total_seconds() * 1000) if a.resumed_at else 0)
            phases = []
            for n, (name, m1, m2) in PHASES.items():
                x = [t for t in ts if t.phase == n]
                done = sum(t.status in FINISHED for t in x)
                starts, ends = [t.started_at for t in x if t.started_at], [t.finished_at for t in x if t.finished_at]
                phases.append({"n": n, "name": name, "target_from": m1, "target_to": m2, "tasks": len(x), "done": done,
                               "status": "done" if x and done == len(x) else "running" if any(t.status == "running" for t in x) else "pending",
                               "started_at": min(starts) if starts else None, "finished_at": max(ends) if x and done == len(x) and ends else None})
            left = [t.title for t in ts if t.status not in FINISHED]
            return {"active_ms": ms, "target_minutes": 60, "over_target": ms > 3_600_000, "tasks": len(ts), "done": len(ts) - len(left), "left": left, "phases": phases}


def scope_of(a: Audit) -> Scope:
    return Scope(a.business_id, a.period_from, a.period_to, tuple(a.branches or ()), tuple(a.sources or ()), a.include_unconfirmed)


def _time(ms: int) -> str:
    s = max(1, round(ms / 1000))
    return f"{s} с" if s < 60 else f"{s // 60} мин {s % 60} с"
