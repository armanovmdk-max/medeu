"""Real requests to Claude. They cost money (usually well under 3 $) and run only by hand:

    python -m pytest -m live -o addopts="" -s tests/test_live.py

The key is taken from AUDIT_TEST_CLAUDE_KEY. Without it the tests are skipped."""

import asyncio
import os

import pytest
from sqlalchemy import select

from audit import demo
from audit.core import vault
from audit.db.models import ApiCall, Audit, Business, Document, Record, Report
from audit.db.session import session_scope
from tests.conftest import settle

KEY = os.environ.get("AUDIT_TEST_CLAUDE_KEY", "")
pytestmark = [pytest.mark.live, pytest.mark.skipif(not KEY, reason="нет AUDIT_TEST_CLAUDE_KEY")]


@pytest.fixture
def live(system):
    s = system()
    vault.put("anthropic_api_key", KEY)
    return s


def spent() -> float:
    with session_scope() as db:
        return float(sum(x or 0 for x in db.scalars(select(ApiCall.cost_usd))))


async def test_connection(live):
    r = await live.claude.test()
    print(r)
    assert r["ok"] and r["tokens_out"] > 0


async def test_pages_are_read_from_the_picture(live, monkeypatch):
    files, _ = demo.build()
    pages = {f["name"]: f["lines"] for f in files if f.get("journal")}
    monkeypatch.setattr(demo, "build", lambda: ([f for f in files if f.get("journal")], {}))
    biz = await asyncio.to_thread(demo.load, live.docs, "live", False)
    with session_scope() as db:
        db.get(Business, biz).consent = {"data": True, "images": True}
        docs = {d.id: d.name for d in db.scalars(select(Document))}
    for i in docs:
        live.docs.submit(i)
    await settle(live, 600)
    right = total = 0
    with session_scope() as db:
        for i, name in docs.items():
            rows = list(db.scalars(select(Record).where(Record.document_id == i, Record.kind == "sale")))
            assert rows, db.get(Document, i).problems
            assert not any(r.status == "confirmed" for r in rows), "only a person confirms what was read from a photo"
            got = {(r.date, int(r.amount)) for r in rows if r.amount is not None}
            right += len(got & set(pages[name]))
            total += len(pages[name])
    print(f"прочитано верно {right} из {total}, {spent():.4f} $")
    assert right >= total * 0.95


async def test_full_audit(live, demo_biz):
    vault.put("anthropic_api_key", KEY)  # demo_biz replaced the database
    with session_scope() as db:
        db.get(Business, demo_biz).consent = {"data": True, "images": True}
    aid = live.orch.create(demo_biz, "live")
    await settle(live, 1500)
    with session_scope() as db:
        a = db.get(Audit, aid)
        report = db.scalar(select(Report)).data
        print(f"{a.status}, {spent():.4f} $\n{report['summary']}")
        assert a.status == "done" and report["summary_by"] == "claude"
        assert 0 < spent() <= 5
