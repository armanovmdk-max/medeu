"""Strategy Lab: runs single backtests, grid optimisations and walk-forward
validations on stored candles, persists every result, and runs long jobs
in the background so the API stays responsive."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from astra.agents.base import clean, fingerprint
from astra.analytics import performance as perf
from astra.analytics.backtest import COSTS, simulate
from astra.analytics.research import OBJECTIVES, optimize, walk_forward
from astra.analytics.strategies import PARAM_SPACES, TEMPLATES, with_params
from astra.core.clock import utc_now
from astra.core.logging import get_logger
from astra.data.schemas import TIMEFRAMES
from astra.data.service import asset_class_of, candles_frame
from astra.db.models import BacktestRun
from astra.db.session import session_scope
from astra.services.audit import audit

log = get_logger("lab")


class LabRequest(BaseModel):
    kind: Literal["single", "optimization", "walk_forward"] = "single"
    provider: str
    symbol: str
    timeframe: str = "1h"
    template: str
    params: dict[str, Any] | None = None
    bars: int | None = Field(None, ge=100, le=50_000)  # most recent N stored bars (None = all)
    # optimisation / walk-forward
    space: dict[str, list] | None = None
    objective: str = "sharpe"
    min_trades: int = Field(10, ge=1)
    train_bars: int = Field(2000, ge=50)
    test_bars: int = Field(500, ge=20)
    optimize_params: bool = True
    anchored: bool = False

    @model_validator(mode="after")
    def _check(self):
        if self.template not in TEMPLATES:
            raise ValueError(f"unknown template {self.template!r}; available {sorted(TEMPLATES)}")
        if self.timeframe not in TIMEFRAMES:
            raise ValueError(f"unsupported timeframe {self.timeframe!r}")
        if self.objective not in OBJECTIVES:
            raise ValueError(f"objective must be one of {OBJECTIVES}")
        with_params(TEMPLATES[self.template], self.params)  # validates params
        return self


def run_to_dict(r: BacktestRun, full: bool = True) -> dict[str, Any]:
    d = {"id": r.id, "kind": r.kind, "status": r.status, "strategy": r.strategy_name,
         "version": r.strategy_version, "params": r.params, "provider": r.provider, "symbol": r.symbol,
         "timeframe": r.timeframe, "asset_class": r.asset_class,
         "start": r.start.isoformat() if r.start else None, "end": r.end.isoformat() if r.end else None,
         "bars": r.bars, "data_hash": r.data_hash, "costs": r.costs, "metrics": r.metrics,
         "signal_id": r.signal_id, "actor": r.actor, "error": r.error, "duration_ms": r.duration_ms,
         "created_at": r.created_at.isoformat()}
    if full:
        d.update(config=r.config, equity=r.equity, trades=r.trades, extra=r.extra)
    return d


def execute(req: LabRequest, actor: str = "user", signal_id: int | None = None) -> dict[str, Any]:
    """Run synchronously (call from a worker thread) and persist the result."""
    t0 = time.perf_counter()
    df = candles_frame(req.provider, req.symbol, req.timeframe, req.bars)
    if len(df) < 100:
        raise ValueError(f"{req.provider}:{req.symbol}:{req.timeframe} has {len(df)} stored bars; "
                         "need >= 100 (fetch or backfill data first)")
    ac = asset_class_of(req.provider, req.symbol) or "crypto"
    tmpl = with_params(TEMPLATES[req.template], req.params)
    row = dict(kind=req.kind, strategy_name=tmpl.name, strategy_version=tmpl.version,
               provider=req.provider, symbol=req.symbol.upper(), timeframe=req.timeframe, asset_class=ac,
               start=df.index[0].to_pydatetime(), end=df.index[-1].to_pydatetime(), bars=len(df),
               data_hash=fingerprint(df), config=clean(req.model_dump()), signal_id=signal_id, actor=actor)
    if req.kind == "single":
        r = simulate(df, tmpl, ac)
        row.update(params=r.params, costs=r.costs, metrics=clean(r.metrics),
                   equity=perf.downsample(r.equity), trades=clean(r.trades[-500:]),
                   extra={"monte_carlo": perf.monte_carlo([t["return_pct"] for t in r.trades]),
                          "trades_total": len(r.trades)})
    elif req.kind == "optimization":
        o = optimize(df, req.template, ac, req.space, req.objective, req.min_trades)
        best = o["best"]
        row.update(params=best["params"] if best else {}, costs=COSTS.get(ac, COSTS["crypto"]),
                   metrics=clean({k: v for k, v in (best or {}).items() if k != "params"}),
                   extra=clean({k: o[k] for k in ("objective", "min_trades", "combos", "valid", "score_p50",
                                                  "share_positive_pct", "top", "all")}))
        if best:  # equity curve of the winning parameter set, for inspection
            rb = simulate(df, with_params(TEMPLATES[req.template], best["params"]), ac)
            row["equity"] = perf.downsample(rb.equity)
    else:
        w = walk_forward(df, req.template, ac, req.train_bars, req.test_bars, req.space, req.params,
                         req.optimize_params, req.objective, anchored=req.anchored)
        row.update(params=req.params or {}, costs=COSTS.get(ac, COSTS["crypto"]),
                   metrics=clean(w.get("oos", {})),
                   equity=perf.downsample(w["equity"]) if "equity" in w else [],
                   trades=clean(w["trades"][-500:]),
                   extra=clean({k: w.get(k) for k in ("folds", "folds_ok", "profitable_folds_pct",
                                                      "distinct_param_sets", "monte_carlo", "fold_results")}))
    row["duration_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    with session_scope() as s:
        run = BacktestRun(**row)
        s.add(run)
        s.flush()
        result = run_to_dict(run)
    audit("backtest_run", actor=actor, entity="backtest_run", entity_id=result["id"],
          details={"kind": req.kind, "strategy": req.template, "instrument": f"{req.provider}:{req.symbol}",
                   "timeframe": req.timeframe, "bars": len(df), "return_pct": result["metrics"].get("return_pct")})
    return result


def list_runs(limit: int = 50, kind: str | None = None, strategy: str | None = None) -> list[dict]:
    with session_scope() as s:
        q = select(BacktestRun).order_by(BacktestRun.id.desc()).limit(limit)
        if kind:
            q = q.where(BacktestRun.kind == kind)
        if strategy:
            q = q.where(BacktestRun.strategy_name == strategy)
        return [run_to_dict(r, full=False) for r in s.scalars(q)]


def get_run(run_id: int) -> dict | None:
    with session_scope() as s:
        r = s.get(BacktestRun, run_id)
        return run_to_dict(r) if r else None


def templates() -> list[dict]:
    return [{"name": t.name, "version": t.version, "style": t.style, "description": t.description,
             "params": t.params, "stop_atr": t.stop_atr, "reward_risk": t.reward_risk,
             "param_space": PARAM_SPACES[t.name]} for t in TEMPLATES.values()]


@dataclass
class Job:
    id: str
    request: dict
    status: str = "running"  # running | done | error
    created_at: str = field(default_factory=lambda: utc_now().isoformat())
    finished_at: str | None = None
    run_id: int | None = None
    error: str | None = None
    task: asyncio.Task | None = field(default=None, repr=False)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "task"}


class LabJobs:
    """Background jobs; at most `max_running` CPU-heavy runs at once."""

    def __init__(self, max_running: int = 2):
        self.jobs: dict[str, Job] = {}
        self._sem = asyncio.Semaphore(max_running)

    def submit(self, req: LabRequest, actor: str = "user") -> Job:
        job = Job(uuid.uuid4().hex[:12], clean(req.model_dump()))

        async def go():
            async with self._sem:
                try:
                    res = await asyncio.to_thread(execute, req, actor)
                    job.status, job.run_id = "done", res["id"]
                except Exception as e:
                    job.status, job.error = "error", f"{type(e).__name__}: {e}"[:500]
                    log.warning("lab job failed", extra={"ctx": {"job": job.id, "error": job.error}})
                job.finished_at = utc_now().isoformat()

        job.task = asyncio.create_task(go(), name=f"lab:{job.id}")
        self.jobs[job.id] = job
        if len(self.jobs) > 200:  # keep memory bounded
            for k in [k for k, j in self.jobs.items() if j.status != "running"][:50]:
                self.jobs.pop(k)
        return job

    async def cancel_all(self) -> None:
        tasks = [j.task for j in self.jobs.values() if j.task and not j.task.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
