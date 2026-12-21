"""Agent engine: orders agents by their dependencies, runs a cycle, persists
every run, and keeps one cycle at a time."""

from __future__ import annotations

import asyncio
import uuid
from collections import deque
from typing import Any

from sqlalchemy import select

from astra.agents.base import Agent, AgentResult, AgentState
from astra.agents.context import CycleContext, UniverseItem
from astra.core.clock import utc_now
from astra.core.config import RiskLimits, Settings
from astra.core.logging import get_logger
from astra.db.models import AgentRun
from astra.db.session import session_scope
from astra.services.audit import audit

log = get_logger("agents.engine")


class CycleBusy(RuntimeError):
    pass


def topo_order(agents: list[Agent]) -> list[Agent]:
    by_id = {a.id: a for a in agents}
    if len(by_id) != len(agents):
        raise ValueError("duplicate agent ids")
    order, state = [], {}

    def visit(a: Agent, path: tuple[str, ...]) -> None:
        if state.get(a.id) == "done":
            return
        if state.get(a.id) == "visiting":
            raise ValueError("dependency cycle: " + " -> ".join(path + (a.id,)))
        state[a.id] = "visiting"
        for dep in (*a.requires, *a.uses):
            if dep not in by_id:
                raise ValueError(f"{a.id} depends on unknown agent {dep}")
            visit(by_id[dep], path + (a.id,))
        state[a.id] = "done"
        order.append(a)

    for a in agents:  # registration order breaks ties -> deterministic
        visit(a, ())
    return order


def _persist(cycle_id: str, agent: Agent, r: AgentResult) -> None:
    with session_scope() as s:
        s.add(AgentRun(agent_id=agent.id, agent_name=agent.name, cycle_id=cycle_id,
                       status=r.status.value, started_at=r.started_at, finished_at=r.finished_at,
                       inputs=r.inputs, outputs=r.outputs, inputs_hash=r.inputs_hash,
                       validation={"warnings": r.warnings}, log=list(agent.log)[-50:], error=r.reason))


class AgentEngine:
    def __init__(self, agents: list[Agent], settings: Settings, risk_limits: RiskLimits,
                 market=None, ai=None):
        self.agents = {a.id: a for a in topo_order(agents)}
        self.settings, self.risk_limits, self.market, self.ai = settings, risk_limits, market, ai
        self._lock = asyncio.Lock()
        self.current: dict[str, Any] | None = None
        self.history: deque[dict] = deque(maxlen=50)
        self.last_ctx: CycleContext | None = None
        self._scheduler: asyncio.Task | None = None
        self.scheduler_interval_min = 0
        self._load_last_runs()

    def _load_last_runs(self) -> None:
        """Restore each agent's state and last run time after a restart."""
        try:
            with session_scope() as s:
                for a in self.agents.values():
                    run = s.scalars(select(AgentRun).where(AgentRun.agent_id == a.id)
                                    .order_by(AgentRun.id.desc()).limit(1)).first()
                    if run:
                        a.state = AgentState(run.status)
                        a.last_run_at = run.finished_at
                        a.log.extend(run.log or [])
        except Exception:
            log.exception("could not restore agent state")

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    def universe(self) -> list[UniverseItem]:
        return [UniverseItem(*t) for t in self.settings.universe_items()]

    async def run_cycle(self, trigger: str = "manual", only: list[str] | None = None) -> dict[str, Any]:
        if self._lock.locked():
            raise CycleBusy("a cycle is already running")
        async with self._lock:
            cycle_id = utc_now().strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
            ctx = CycleContext(cycle_id, self.settings, self.risk_limits, self.universe(),
                               market=self.market, ai=self.ai)
            self.current = {"cycle_id": cycle_id, "trigger": trigger, "started_at": ctx.started_at.isoformat(),
                            "running": True, "done": [], "agents": {}}
            audit("agent_cycle_started", entity="cycle", entity_id=cycle_id, details={"trigger": trigger})
            for agent in self.agents.values():
                if only and agent.id not in only:
                    continue
                self.current["now"] = agent.id
                result = await agent.run(ctx)
                ctx.results[agent.id] = result
                try:
                    await asyncio.to_thread(_persist, cycle_id, agent, result)
                except Exception:
                    log.exception("could not persist agent run", extra={"ctx": {"agent": agent.id}})
                self.current["done"].append(agent.id)
                self.current["agents"][agent.id] = {"status": result.status.value, "reason": result.reason}
            summary = self._summary(ctx, trigger)
            self.current = None
            self.last_ctx = ctx
            self.history.appendleft(summary)
            audit("agent_cycle_finished", entity="cycle", entity_id=cycle_id,
                  details={"counts": summary["counts"], "duration_s": summary["duration_s"]})
            return summary

    def _summary(self, ctx: CycleContext, trigger: str) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for r in ctx.results.values():
            counts[r.status.value] = counts.get(r.status.value, 0) + 1
        return {
            "cycle_id": ctx.cycle_id, "trigger": trigger, "started_at": ctx.started_at.isoformat(),
            "finished_at": utc_now().isoformat(),
            "duration_s": round((utc_now() - ctx.started_at).total_seconds(), 2),
            "counts": counts,
            "agents": {k: {"status": r.status.value, "reason": r.reason, "duration_ms": r.duration_ms,
                           "inputs_hash": r.inputs_hash} for k, r in ctx.results.items()},
            "briefing": ctx.out("commander"),
            "audit": ctx.out("auditor"),
        }

    def describe(self) -> list[dict]:
        return [a.describe() for a in self.agents.values()]

    # ----- scheduler ---------------------------------------------------------
    def start_scheduler(self, interval_min: int) -> None:
        self.stop_scheduler()
        if interval_min <= 0:
            return
        self.scheduler_interval_min = interval_min

        async def loop():
            while True:
                if not self.busy:
                    cycle = asyncio.create_task(self.run_cycle(trigger="scheduler"))
                    try:
                        # Stopping the scheduler must not abort a cycle half-way: shield it.
                        await asyncio.shield(cycle)
                    except CycleBusy:
                        pass
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        log.exception("scheduled cycle failed")
                await asyncio.sleep(interval_min * 60)

        self._scheduler = asyncio.create_task(loop(), name="agent-scheduler")
        audit("scheduler_started", details={"interval_min": interval_min})

    def stop_scheduler(self) -> None:
        if self._scheduler:
            self._scheduler.cancel()
            self._scheduler = None
            self.scheduler_interval_min = 0
            audit("scheduler_stopped")
