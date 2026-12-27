import asyncio
import io
import os
import shutil
from types import SimpleNamespace

import openpyxl
import pytest

from audit import demo
from audit.agents.orchestrator import Orchestrator
from audit.ai.client import ClaudeClient
from audit.core import config, vault
from audit.core.queue import JobQueue
from audit.db import session
from audit.db.models import Business
from audit.documents.service import DocumentService

session.BUSY_MS = 4000  # a forgotten nested write fails quickly


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Clean data directory and database for each test."""
    for k in list(os.environ):
        if k.startswith(("AUDIT_", "ANTHROPIC_")):
            monkeypatch.delenv(k)
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path / "data"))
    config.get_settings.cache_clear()
    session.init_engine(config.get_settings().resolved_database_url)
    session.create_schema()
    yield config.get_settings()
    session.engine().dispose()
    config.get_settings.cache_clear()


@pytest.fixture
def biz(env):
    with session.session_scope() as db:
        b = Business(name="Тест", kind="cafe", consent={"data": True, "images": True})
        db.add(b)
        db.flush()
        return b.id


@pytest.fixture
def system(env):
    """Queue, documents and orchestrator. `system.start(emulator)` connects a fake Claude."""
    def start(emulator=None, workers=3):
        if emulator is not None:
            vault.put("anthropic_api_key", "sk-ant-test-key-000000000000")
        q, c = JobQueue(workers), ClaudeClient(emulator)
        docs = DocumentService(c, q)
        orch = Orchestrator(c, q, docs.submit)
        q.on_failure = lambda *a: (docs.failed(*a), orch.failed(*a))
        return SimpleNamespace(queue=q, claude=c, docs=docs, orch=orch)
    return start


@pytest.fixture(scope="session")
def demo_template(tmp_path_factory):
    """DEMO files are imported once and copied for each test."""
    path = tmp_path_factory.mktemp("demo") / "data"
    keep = os.environ.get("AUDIT_DATA_DIR")
    os.environ["AUDIT_DATA_DIR"] = str(path)
    config.get_settings.cache_clear()
    session.init_engine(config.get_settings().resolved_database_url)
    session.create_schema()

    async def go():
        q = JobQueue(3)
        docs = DocumentService(ClaudeClient(), q)
        q.on_failure = docs.failed
        await q.start()
        b = await asyncio.to_thread(demo.load, docs)
        await q.idle(120)
        await q.stop()
        return b
    b = asyncio.run(go())
    session.engine().dispose()
    config.get_settings.cache_clear()
    os.environ.pop("AUDIT_DATA_DIR") if keep is None else os.environ.update(AUDIT_DATA_DIR=keep)
    return path, b


@pytest.fixture
def demo_biz(demo_template, env):
    path, b = demo_template
    session.engine().dispose()
    shutil.rmtree(env.data_dir)
    shutil.copytree(path, env.data_dir)
    session.init_engine(env.resolved_database_url)
    return b


def xlsx(*rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(list(r))
    b = io.BytesIO()
    wb.save(b)
    b.seek(0)
    return b


async def settle(s, timeout=60):
    await s.queue.start()
    await s.queue.idle(timeout)
    await asyncio.sleep(0.05)
    await s.queue.idle(timeout)
    await s.queue.stop()
