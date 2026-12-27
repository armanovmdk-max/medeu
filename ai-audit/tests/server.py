"""A real server in its own process with its own data folder."""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).parents[1]


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def running(data: Path, port: int | None = None):
    port = port or _port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AUDIT_", "ANTHROPIC_"))}
    env |= {"AUDIT_DATA_DIR": str(data), "AUDIT_PORT": str(port), "AUDIT_BACKUP_HOURS": "0", "PYTHONUTF8": "1"}
    log = (data.parent / "server.txt").open("ab")
    p = subprocess.Popen([sys.executable, "-m", "audit", "serve"], cwd=ROOT, env=env, stdout=log, stderr=log)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(150):
            with contextlib.suppress(httpx.HTTPError):
                if httpx.get(f"{url}/api/health", trust_env=False).status_code == 200:
                    break
            if p.poll() is not None:
                raise RuntimeError(Path(log.name).read_text(encoding="utf-8", errors="replace")[-2000:])
            time.sleep(0.1)
        yield url, p
    finally:
        p.terminate()
        try:
            p.wait(12)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        log.close()
