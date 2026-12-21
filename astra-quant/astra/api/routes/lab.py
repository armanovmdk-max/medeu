from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from astra.services import lab

router = APIRouter(prefix="/api/lab", tags=["strategy-lab"])


@router.get("/templates")
def templates() -> list[dict]:
    return lab.templates()


@router.post("/run")
async def run(request: Request, body: lab.LabRequest, wait: bool = False) -> dict:
    """Start a backtest / optimisation / walk-forward. With wait=true the
    result is returned directly (fine for single backtests)."""
    if wait:
        try:
            return await asyncio.to_thread(lab.execute, body, "user")
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
    job = request.app.state.lab_jobs.submit(body)
    return job.as_dict()


@router.get("/jobs")
def jobs(request: Request) -> list[dict]:
    return [j.as_dict() for j in reversed(list(request.app.state.lab_jobs.jobs.values()))][:50]


@router.get("/jobs/{job_id}")
def job(request: Request, job_id: str) -> dict:
    j = request.app.state.lab_jobs.jobs.get(job_id)
    if j is None:
        raise HTTPException(404, "job not found")
    return j.as_dict()


@router.get("/runs")
def runs(limit: int = Query(50, ge=1, le=500), kind: str | None = None, strategy: str | None = None) -> list[dict]:
    return lab.list_runs(limit, kind, strategy)


@router.get("/runs/{run_id}")
def run_detail(run_id: int) -> dict:
    r = lab.get_run(run_id)
    if r is None:
        raise HTTPException(404, "run not found")
    return r


@router.get("/compare")
def compare(ids: str = Query(..., description="comma-separated run ids")) -> dict:
    try:
        wanted = [int(x) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "ids must be integers") from None
    found = [r for r in (lab.get_run(i) for i in wanted[:10]) if r]
    keys = ("return_pct", "cagr_pct", "sharpe", "sortino", "calmar", "max_drawdown_pct", "profit_factor",
            "trades", "win_rate_pct", "expectancy_r", "buy_hold_return_pct")
    return {"runs": [{"id": r["id"], "kind": r["kind"], "strategy": r["strategy"], "params": r["params"],
                      "instrument": f"{r['provider']}:{r['symbol']}:{r['timeframe']}", "bars": r["bars"],
                      **{k: r["metrics"].get(k) for k in keys}} for r in found],
            "missing": sorted(set(wanted) - {r["id"] for r in found})}
