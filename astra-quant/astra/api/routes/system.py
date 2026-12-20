from __future__ import annotations

import platform
import sys
from dataclasses import asdict

from fastapi import APIRouter, Query
from sqlalchemy import inspect

import astra
from astra.core.clock import utc_now
from astra.core.config import get_risk_limits, get_settings
from astra.db.session import db_ping, get_engine
from astra.services import audit

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
def health() -> dict:
    db_ok = db_ping()
    return {
        "status": "ok" if db_ok else "degraded",
        "time_utc": utc_now().isoformat(),
        "version": astra.__version__,
        "phase": astra.__phase__,
        "trading_mode": get_settings().trading_mode,
        "live_trading_enabled": False,
        "database": "ok" if db_ok else "unreachable",
    }


@router.get("/system/info")
def system_info() -> dict:
    return {
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "executable_in_venv": sys.prefix != sys.base_prefix,
        "tables": sorted(inspect(get_engine()).get_table_names()),
    }


@router.get("/system/config")
def system_config() -> dict:
    """Read-only. There is deliberately no endpoint that writes risk limits."""
    return {"settings": get_settings().public_view(), "risk_limits": get_risk_limits().model_dump()}


@router.get("/system/audit")
def system_audit(limit: int = Query(100, ge=1, le=1000)) -> list[dict]:
    return audit.recent(limit)


@router.get("/system/env-check")
def env_check(network: bool = False) -> list[dict]:
    from astra.env_check import run

    audit.audit("env_check", actor="user", details={"network": network})
    return [asdict(c) for c in run(network=network)]
