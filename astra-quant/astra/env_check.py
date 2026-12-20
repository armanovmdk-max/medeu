"""Environment analysis.

Run on the target machine (Windows or otherwise):

    python -m astra.env_check            # local checks only
    python -m astra.env_check --network  # also test each data provider's host
    python -m astra.env_check --json     # machine-readable output

Every result is measured on the machine itself; nothing is assumed.
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import os
import platform
import socket
import sqlite3
import struct
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

REQUIRED_PACKAGES = [
    "fastapi", "uvicorn", "SQLAlchemy", "pydantic", "pydantic-settings", "httpx",
    "websockets", "pandas", "numpy", "backtesting", "python-dotenv", "pytest",
]

# Public endpoints that answer without a key; used only to test reachability.
PROVIDER_ENDPOINTS = {
    "binance": "https://data-api.binance.vision/api/v3/ping",
    "binance(api.binance.com)": "https://api.binance.com/api/v3/ping",
    "kraken": "https://api.kraken.com/0/public/Time",
    "twelvedata": "https://api.twelvedata.com/time_series?symbol=AAPL&interval=1day&outputsize=1",
    "alpaca": "https://data.alpaca.markets/v2/stocks/AAPL/bars/latest",
    "fred": "https://api.stlouisfed.org/fred/series?series_id=GDP&file_type=json",
}


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail | skip
    detail: str


def _python() -> Check:
    v = sys.version_info
    ok = (3, 11) <= (v.major, v.minor) <= (3, 13)
    bits = struct.calcsize("P") * 8
    detail = f"{platform.python_version()} ({bits}-bit) at {sys.executable}"
    if (v.major, v.minor) < (3, 11):
        return Check("python", "fail", detail + " — need 3.11+")
    if bits != 64:
        return Check("python", "fail", detail + " — 64-bit Python required for pandas/numpy")
    return Check("python", "ok" if ok else "warn",
                 detail + ("" if ok else " — tested on 3.11–3.13"))


def _os() -> Check:
    sysname = platform.system()
    detail = f"{sysname} {platform.release()} ({platform.version()}), {platform.machine()}"
    return Check("os", "ok", detail + ("" if sysname == "Windows" else " — not Windows"))


def _venv() -> Check:
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    return Check("virtualenv", "ok" if in_venv else "warn",
                 sys.prefix if in_venv else "not running inside a virtual environment")


def _packages() -> list[Check]:
    out = []
    for pkg in REQUIRED_PACKAGES:
        try:
            out.append(Check(f"pkg:{pkg}", "ok", md.version(pkg)))
        except md.PackageNotFoundError:
            out.append(Check(f"pkg:{pkg}", "fail", "not installed — run pip install -r requirements.txt"))
    return out


def _sqlite() -> Check:
    try:
        con = sqlite3.connect(":memory:")
        con.execute("SELECT json('{\"a\":1}')")
        wal_dir = tempfile.mkdtemp()
        con2 = sqlite3.connect(os.path.join(wal_dir, "t.db"))
        mode = con2.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        con2.close()
        return Check("sqlite", "ok", f"SQLite {sqlite3.sqlite_version}, JSON1 ok, journal={mode}")
    except Exception as e:
        return Check("sqlite", "fail", repr(e))


def _writable(path: Path, name: str) -> Check:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return Check(name, "ok", str(path))
    except Exception as e:
        return Check(name, "fail", f"{path}: {e!r}")


def _port(host: str, port: int) -> Check:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return Check("port", "ok", f"{host}:{port} is free")
        except OSError as e:
            return Check("port", "warn", f"{host}:{port} busy ({e.strerror}) — set ASTRA_PORT")


def _env_file() -> Check:
    p = PROJECT_ROOT / ".env"
    if p.exists():
        return Check(".env", "ok", str(p))
    return Check(".env", "warn", "missing — copy .env.example to .env")


def _config() -> list[Check]:
    try:
        from astra.core.config import get_risk_limits, get_settings

        s = get_settings()
        get_risk_limits()
        creds = s.provider_credentials_status()
        out = [Check("config", "ok", f"trading_mode={s.trading_mode}, db={s.resolved_database_url.split(':')[0]}")]
        for prov, has in creds.items():
            out.append(Check(f"credentials:{prov}", "ok" if has else "warn",
                             "configured" if has else "no API key in .env (provider will be disabled)"))
        return out
    except Exception as e:
        return [Check("config", "fail", str(e).splitlines()[0])]


def _clock() -> Check:
    tz = time.strftime("%Z")
    return Check("clock", "ok", f"local tz={tz}, utc offset={-time.timezone // 3600}h; ASTRA stores UTC")


def _network() -> list[Check]:
    import httpx

    out = []
    for prov, url in PROVIDER_ENDPOINTS.items():
        t0 = time.perf_counter()
        try:
            r = httpx.get(url, timeout=8.0)
            ms = (time.perf_counter() - t0) * 1000
            if r.status_code == 451:
                # Legal/region block by the provider itself: the host answers but refuses service.
                out.append(Check(f"net:{prov}", "warn",
                                 f"HTTP 451 in {ms:.0f} ms — provider refuses this region"))
                continue
            # 401/403 from the provider still proves the host is reachable.
            reachable = r.status_code < 500
            note = "" if r.status_code < 400 else " (reachable; endpoint requires an API key)"
            out.append(Check(f"net:{prov}", "ok" if reachable else "warn",
                             f"HTTP {r.status_code} in {ms:.0f} ms{note}"))
        except Exception as e:
            out.append(Check(f"net:{prov}", "fail", f"unreachable: {type(e).__name__}: {e}"[:200]))
    return out


def run(network: bool = False) -> list[Check]:
    from astra.core.config import get_settings

    try:
        s = get_settings()
        host, port = s.host, s.port
    except Exception:
        host, port = "127.0.0.1", 8000
    checks = [_os(), _python(), _venv(), *_packages(), _sqlite(),
              _writable(PROJECT_ROOT / "data", "data_dir"), _writable(PROJECT_ROOT / "logs", "log_dir"),
              _port(host, port), _env_file(), *_config(), _clock()]
    if network:
        checks += _network()
    else:
        checks.append(Check("network", "skip", "run with --network to test provider hosts"))
    return checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ASTRA QUANT environment check")
    ap.add_argument("--network", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    checks = run(network=a.network)
    if a.json:
        print(json.dumps([asdict(c) for c in checks], indent=2, ensure_ascii=False))
    else:
        icons = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]", "skip": "[SKIP]"}
        for c in checks:
            print(f"{icons[c.status]} {c.name:<24} {c.detail}")
        fails = sum(c.status == "fail" for c in checks)
        warns = sum(c.status == "warn" for c in checks)
        print(f"\n{len(checks)} checks: {fails} failed, {warns} warnings")
    return 1 if any(c.status == "fail" for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
