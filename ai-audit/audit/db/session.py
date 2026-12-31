"""Engine and session factory. SQLite runs in WAL mode with a busy timeout."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

BUSY_MS = 30_000
_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def init_engine(url: str) -> Engine:
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    is_sqlite = url.startswith("sqlite")
    kw = {"connect_args": {"check_same_thread": False, "timeout": BUSY_MS / 1000}, "pool_size": 20, "max_overflow": 20} \
        if is_sqlite else {"pool_pre_ping": True}
    _engine = create_engine(url, **kw)
    if is_sqlite:
        @event.listens_for(_engine, "connect")
        def _pragmas(conn, _):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute(f"PRAGMA busy_timeout={BUSY_MS}")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA secure_delete=ON")  # deleted data is overwritten, not only forgotten
            cur.close()
    _factory = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def engine() -> Engine:
    if _engine is None:
        raise RuntimeError("database is not initialised")
    return _engine


def create_schema() -> None:
    from audit.db import models

    models.Base.metadata.create_all(engine())


def compact() -> None:
    """Empties the free space of the database and its journal after deleting. PostgreSQL does it by itself."""
    if engine().dialect.name != "sqlite":
        return
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.exec_driver_sql("VACUUM")
        c.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")


@contextmanager
def session_scope() -> Iterator[Session]:
    if _factory is None:
        raise RuntimeError("database is not initialised")
    db = _factory()
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
