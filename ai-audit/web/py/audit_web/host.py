"""Starts the program in the page and passes the interface's requests to it."""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import os
import shutil
import sqlite3
import sys
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import unquote

DATA = Path("/data")
COPY = ("originals", "derived")
os.environ.update(AUDIT_DATA_DIR=str(DATA), AUDIT_BACKUP_HOURS="0", AUDIT_AUTO_SECONDS="0", AUDIT_SESSION_HOURS="1000000", AUDIT_MAX_UPLOAD_MB="50", AUDIT_LOG_LEVEL="WARNING")


async def _inline(fn: Any, /, *args: Any, **kw: Any) -> Any:
    """A browser gives Python no threads: the work is done here, and the messages go out before and after it."""
    await asyncio.sleep(0)
    r = fn(*args, **kw)
    if inspect.isawaitable(r):
        r = await r
    await asyncio.sleep(0)
    return r


async def _anyio(fn: Any, *args: Any, **_kw: Any) -> Any:
    return await _inline(fn, *args)


class Host:
    def __init__(self, js: Any) -> None:
        import anyio.to_thread

        from audit_web import pictures
        from audit_web.bridge import Bridge

        asyncio.to_thread = _inline  # type: ignore[assignment]
        anyio.to_thread.run_sync = _anyio  # type: ignore[assignment]
        self.bridge = pictures.bridge = Bridge(js)
        sys.modules["audit.documents.images"] = pictures.module()
        self.app: Any = None
        self.cookie = ""
        self._seen: Any = None
        self._pump: list[asyncio.Task] = []

    # ---------- life ----------
    async def start(self) -> None:
        from audit import demo
        from audit.api import app as web
        from audit.api import deps
        from audit.documents import banya, parsers
        from audit_web import pictures
        from audit_web.account import AccountClaude

        read = parsers.read_pdf

        async def read_pdf(path: Path) -> list[dict]:
            await self.bridge.need("pdf")
            return read(path)

        if self.app is None:
            parsers.read_pdf, parsers.render_pdf_page = read_pdf, pictures.render_pdf_page  # type: ignore[assignment]
            demo._page_image, banya._image = pictures.demo_page, pictures.banya_image
            self.claude = AccountClaude(self.bridge)
            deps.ClaudeClient = lambda _transport=None: self.claude  # type: ignore[assignment, misc]
        await self._open(web)

    async def _open(self, web: Any) -> None:
        from sqlalchemy import event

        from audit.db import session

        self.app = web.create_app()
        self._life = self.app.router.lifespan_context(self.app)
        await self._life.__aenter__()
        # the journal is merged into the database only by settle(): the copy in the browser is then always whole
        event.listen(session.engine(), "connect", lambda conn, _: conn.execute("PRAGMA wal_autocheckpoint=0").close())
        session.engine().dispose()
        self.cookie = self._owner()
        self._pump = [asyncio.create_task(self._events()), asyncio.create_task(self._keep())]

    async def _close(self) -> None:
        from audit.db import session

        for t in self._pump:
            t.cancel()
        await asyncio.gather(*self._pump, return_exceptions=True)
        await self._life.__aexit__(None, None, None)
        session.engine().dispose()

    @staticmethod
    def _owner() -> str:
        """The page belongs to one person and keeps its data in their browser: no password is asked."""
        from sqlalchemy import select

        from audit.core import security
        from audit.db.models import User
        from audit.db.session import session_scope

        with session_scope() as db:
            u = db.scalar(select(User).where(User.role == "admin", User.active).order_by(User.id).limit(1))
            if not u:
                u = User(login="owner", name="Владелец", role="admin", password_hash="none")
                db.add(u)
                db.flush()
            return f"{security.COOKIE}={security.create_session(db, u)}"

    async def _events(self) -> None:
        from audit.core.events import bus
        from audit.reports.build import plain

        q = bus.subscribe()
        try:
            while True:
                e = await q.get()
                if e.get("type") == "_overflow":
                    bus.unsubscribe(q)
                    q = bus.subscribe()
                    continue
                self.bridge.tell("event", text=json.dumps(plain(e), ensure_ascii=False))
        finally:
            bus.unsubscribe(q)

    async def _keep(self) -> None:
        """What the background work changed is saved in the browser every two seconds."""
        self._seen = self._stamp()
        self.bridge.tell("save")
        while True:
            await asyncio.sleep(2)
            if (now := self._stamp()) != self._seen:
                self._seen = now
                self.bridge.tell("save")

    def settle(self) -> None:
        """Called right before the browser takes its copy: without it the journal would only grow."""
        from sqlalchemy import text

        from audit.db import session

        with session.engine().connect() as c:
            c.execute(text("PRAGMA wal_checkpoint(PASSIVE)"))
        self._seen = self._stamp()

    @staticmethod
    def _stamp() -> tuple:
        out = []
        for n in ("audit.db", "audit.db-wal"):
            try:
                st = os.stat(DATA / n)
                out.append((st.st_mtime_ns, st.st_size))
            except FileNotFoundError:
                out.append(None)
        return tuple(out)

    # ---------- requests ----------
    async def request(self, method: str, url: str, kind: str, body: Any) -> tuple[int, str, str, bytes]:
        """(status, content type, file name, body)."""
        path, _, query = url.partition("?")
        data = body.to_bytes() if hasattr(body, "to_bytes") else b""
        try:
            if own := {"/api/web/copy": self.copy, "/api/web/restore": self.restore}.get(path):
                return await own(data)
        except ValueError as e:
            return 422, "application/json", "", json.dumps({"detail": str(e)}, ensure_ascii=False).encode()
        if path.endswith(("/report/pdf", "/guides/1c/pdf", "/guides/iiko/pdf", "/guides/folder/pdf")):
            await self.bridge.need("report")
        if "/connections" in path and method != "GET":
            return 409, "application/json", "", json.dumps({"detail": "Страница не может соединиться с 1С или iiko. Загрузите выгрузку в «Документы» или используйте установленную программу"}, ensure_ascii=False).encode()
        headers = [(b"host", b"localhost"), (b"cookie", self.cookie.encode()), (b"x-audit", b"1"), (b"content-length", str(len(data)).encode())]
        if kind:
            headers.append((b"content-type", kind.encode()))
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http", "path": unquote(path), "raw_path": path.encode(),
                 "query_string": query.encode(), "root_path": "", "headers": headers, "client": ("127.0.0.1", 1), "server": ("localhost", 80), "state": {}}
        sent, over = False, asyncio.Event()
        got: dict[str, Any] = {"status": 500, "headers": {}, "body": []}

        async def receive() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": data, "more_body": False}
            await over.wait()
            return {"type": "http.disconnect"}

        async def send(m: dict[str, Any]) -> None:
            if m["type"] == "http.response.start":
                got["status"], got["headers"] = m["status"], {k.decode().lower(): v.decode("latin-1") for k, v in m["headers"]}
            elif m["type"] == "http.response.body":
                got["body"].append(bytes(m.get("body", b"")))

        try:
            await self.app(scope, receive, send)
        finally:
            over.set()
        h = got["headers"]
        return got["status"], h.get("content-type", ""), _file_name(h.get("content-disposition", "")), b"".join(got["body"])

    async def tool(self, n: str, name: str, args: str) -> str:
        return await self.claude.tool(n, name, json.loads(args or "{}"))

    # ---------- a copy of everything in one file ----------
    async def copy(self, _data: bytes) -> tuple[int, str, str, bytes]:
        from datetime import datetime

        out, db = io.BytesIO(), Path("/tmp/copy.db")
        db.unlink(missing_ok=True)
        with closing(sqlite3.connect(DATA / "audit.db")) as a, closing(sqlite3.connect(db)) as b:
            a.backup(b)
            b.execute("DELETE FROM login_sessions")
            b.commit()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            z.write(db, "audit.db")
            for d in COPY:
                for p in sorted((DATA / d).iterdir()):
                    if p.is_file() and not p.name.startswith("."):
                        z.write(p, f"{d}/{p.name}")
        db.unlink()
        return 200, "application/zip", f"ai-audit-copy-{datetime.now():%Y-%m-%d}.zip", out.getvalue()

    async def restore(self, data: bytes) -> tuple[int, str, str, bytes]:
        from audit.api import app as web

        new = Path("/tmp/new")
        shutil.rmtree(new, ignore_errors=True)
        for d in COPY:
            (new / d).mkdir(parents=True)
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist()) > 1_000_000_000:
                    raise ValueError("Копия слишком большая")
                for i in z.infolist():
                    d, _, name = i.filename.rpartition("/")
                    if i.filename == "audit.db" or (d in COPY and name == Path(name).name and not name.startswith(".")):
                        (new / i.filename).write_bytes(z.read(i))
            with closing(sqlite3.connect(new / "audit.db")) as c:
                if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'businesses'").fetchone():
                    raise ValueError("В файле нет базы AI Audit")
        except (zipfile.BadZipFile, sqlite3.DatabaseError, KeyError, RuntimeError, NotImplementedError) as e:
            raise ValueError("Это не копия AI Audit или файл повреждён") from e
        await self._close()
        for n in ("audit.db", "audit.db-wal", "audit.db-shm"):
            (DATA / n).unlink(missing_ok=True)
        for d in COPY:
            shutil.rmtree(DATA / d, ignore_errors=True)
            shutil.move(new / d, DATA / d)
        shutil.move(new / "audit.db", DATA / "audit.db")
        await self._open(web)
        return 200, "application/json", "", b'{"ok": true}'


def _file_name(disposition: str) -> str:
    from email.message import Message

    if not disposition:
        return ""
    m = Message()
    m["content-disposition"] = disposition
    return m.get_filename() or ""
