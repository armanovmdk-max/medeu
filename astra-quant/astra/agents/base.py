"""Agent base class.

Every agent has: id, name, description, responsibilities, state, last run
time, inputs (with a fingerprint), validated structured outputs, an action
log, error handling and input-data checks. An agent that lacks the data
or component it needs raises `Blocked` with the reason; it never invents
results.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from abc import ABC, abstractmethod
from collections import deque
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np
import pandas as pd
from pydantic import BaseModel, ValidationError

from astra.core.clock import utc_now
from astra.core.logging import get_logger

if TYPE_CHECKING:
    from astra.agents.context import CycleContext


class AgentState(str, Enum):
    idle = "idle"
    running = "running"
    ok = "ok"
    blocked = "blocked"
    error = "error"


class Blocked(Exception):
    """The agent cannot do its job honestly (missing data, provider or component)."""


def clean(obj: Any) -> Any:
    """Make a value JSON-safe and deterministic (NaN/inf -> None)."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [clean(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        return None if math.isnan(f) or math.isinf(f) else round(f, 8)
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, (datetime, date, pd.Timestamp)):
        return obj.isoformat()
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, BaseModel):
        return clean(obj.model_dump())
    return obj


def fingerprint(obj: Any) -> str:
    h = hashlib.sha256()
    if isinstance(obj, pd.DataFrame):
        h.update(pd.util.hash_pandas_object(obj, index=True).to_numpy().tobytes())
        h.update(",".join(map(str, obj.columns)).encode())
    elif isinstance(obj, pd.Series):
        h.update(pd.util.hash_pandas_object(obj, index=True).to_numpy().tobytes())
    else:
        h.update(json.dumps(clean(obj), sort_keys=True, separators=(",", ":")).encode())
    return h.hexdigest()


class AgentResult(BaseModel):
    agent_id: str
    status: AgentState
    started_at: datetime
    finished_at: datetime
    duration_ms: float
    inputs: dict[str, Any]
    inputs_hash: str | None
    outputs: dict[str, Any]
    reason: str | None = None  # why blocked / error message
    warnings: list[str] = []


class Agent(ABC):
    id: ClassVar[str]
    name: ClassVar[str]
    description: ClassVar[str]
    responsibilities: ClassVar[list[str]]
    requires: ClassVar[tuple[str, ...]] = ()  # upstream agents that must be ok
    uses: ClassVar[tuple[str, ...]] = ()  # optional upstream agents
    Output: ClassVar[type[BaseModel]]

    def __init__(self) -> None:
        self.state = AgentState.idle
        self.last_run_at: datetime | None = None
        self.last_result: AgentResult | None = None
        self.runs = 0
        self.errors = 0
        self.log: deque[dict] = deque(maxlen=300)
        self._log = get_logger(f"agent.{self.id}")
        self._inputs: dict[str, Any] = {}
        self._hashes: dict[str, str] = {}
        self._warnings: list[str] = []

    # ----- helpers for implementations ------------------------------------
    def note(self, msg: str, level: str = "info", **ctx: Any) -> None:
        entry = {"ts": utc_now().isoformat(), "level": level, "msg": msg, **clean(ctx)}
        self.log.append(entry)
        self._log.log({"info": 20, "warning": 30, "error": 40}.get(level, 20), msg,
                      extra={"ctx": {"agent": self.id, **clean(ctx)}})
        if level == "warning":
            self._warnings.append(msg)

    def input(self, name: str, data: Any, summary: Any = None) -> Any:
        """Register an input: its fingerprint enters inputs_hash, its summary
        is stored with the run. Returns `data` for convenience."""
        self._hashes[name] = fingerprint(data)
        self._inputs[name] = clean(summary if summary is not None else data)
        return data

    # ----- contract ---------------------------------------------------------
    @abstractmethod
    async def execute(self, ctx: CycleContext) -> dict[str, Any]:
        """Do the work and return outputs matching `Output`."""

    def describe(self) -> dict[str, Any]:
        r = self.last_result
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "responsibilities": self.responsibilities, "requires": list(self.requires),
            "uses": list(self.uses), "state": self.state.value,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_reason": r.reason if r else None, "last_duration_ms": r.duration_ms if r else None,
            "runs": self.runs, "errors": self.errors,
            "output_schema": self.Output.model_json_schema(),
        }

    async def run(self, ctx: CycleContext) -> AgentResult:
        self.state = AgentState.running
        self._inputs, self._hashes, self._warnings = {}, {}, []
        started, t0 = utc_now(), time.perf_counter()
        outputs: dict[str, Any] = {}
        reason = None
        self.note("run started", cycle=ctx.cycle_id)
        try:
            missing = [d for d in self.requires if not ctx.ok(d)]
            if missing:
                raise Blocked("required upstream not available: " + ", ".join(
                    f"{d} ({ctx.status(d)})" for d in missing))
            raw = await self.execute(ctx)
            try:
                outputs = clean(self.Output.model_validate(clean(raw)).model_dump())
            except ValidationError as e:
                raise RuntimeError(f"output failed schema validation: {e.errors()[:3]}") from e
            status = AgentState.ok
        except asyncio.CancelledError:
            # Never leave an agent stuck in "running" when a cycle is cancelled (e.g. shutdown).
            self.state, self.last_run_at = AgentState.error, utc_now()
            self.note("cancelled before finishing", "error")
            raise
        except Blocked as e:
            status, reason = AgentState.blocked, str(e)
            self.note(f"blocked: {reason}", "warning")
        except Exception as e:  # isolate failures: the cycle continues
            status, reason = AgentState.error, f"{type(e).__name__}: {e}"[:500]
            self.errors += 1
            self.note(f"error: {reason}", "error")
        finished = utc_now()
        inputs_hash = fingerprint(self._hashes) if self._hashes else None
        result = AgentResult(agent_id=self.id, status=status, started_at=started, finished_at=finished,
                             duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                             inputs=self._inputs, inputs_hash=inputs_hash, outputs=outputs,
                             reason=reason, warnings=list(self._warnings))
        self.note(f"run finished: {status.value}", duration_ms=result.duration_ms)
        self.state, self.last_run_at, self.last_result = status, finished, result
        self.runs += 1
        return result
