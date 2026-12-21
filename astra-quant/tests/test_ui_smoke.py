"""Optional browser smoke test of all 15 dashboard sections (pytest -m ui).
Starts the real server on a free port with a temporary database and runs
tests/ui/smoke.js in headless Chromium. Skipped when Node.js or the
`playwright` npm package is not available."""

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.ui
ROOT = Path(__file__).resolve().parents[1]


def _node_with_playwright() -> dict | None:
    node = shutil.which("node")
    if not node:
        return None
    env = dict(os.environ)
    try:
        root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, timeout=30,
                              shell=sys.platform == "win32").stdout.strip()
    except (OSError, subprocess.SubprocessError):
        root = ""
    if root:
        env["NODE_PATH"] = os.pathsep.join(filter(None, [env.get("NODE_PATH"), root]))
    ok = subprocess.run([node, "-e", "require('playwright')"], env=env, capture_output=True).returncode == 0
    return env if ok else None


def test_all_sections_render_without_errors(tmp_path):
    env = _node_with_playwright()
    if env is None:
        pytest.skip("Node.js with the playwright package is not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    senv = {**os.environ, "ASTRA_PORT": str(port), "ASTRA_DATABASE_URL": f"sqlite:///{(tmp_path / 'ui.db').as_posix()}",
            "ASTRA_LOG_DIR": str(tmp_path), "ASTRA_PAPER_MONITOR_INTERVAL_S": "0", "ASTRA_TRADING_MODE": "paper"}
    server = subprocess.Popen([sys.executable, "-m", "astra.cli", "serve"], cwd=ROOT, env=senv,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.5)
        else:
            pytest.fail("server did not start")
        r = subprocess.run(["node", str(ROOT / "tests" / "ui" / "smoke.js"), f"http://127.0.0.1:{port}"], env=env,
                           capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        server.terminate()
        server.wait(timeout=20)
