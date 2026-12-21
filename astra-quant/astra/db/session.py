from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from astra.db.base import Base

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _sqlite_pragmas(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")  # concurrent readers while agents write
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


def init_engine(url: str) -> Engine:
    global _engine, _SessionLocal
    import astra.risk.guard  # noqa: F401  (registers the order guard; must exist before any order insert)

    if _engine is not None:
        _engine.dispose()
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        event.listen(_engine, "connect", _sqlite_pragmas)
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        from astra.core.config import get_settings

        init_engine(get_settings().resolved_database_url)
    assert _engine is not None
    return _engine


def create_schema() -> list[str]:
    from astra.db import models  # noqa: F401  (register models)

    from astra.db.migrate import add_missing_columns

    engine = get_engine()
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    return sorted(Base.metadata.tables.keys())


@contextmanager
def session_scope() -> Iterator[Session]:
    get_engine()
    assert _SessionLocal is not None
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def db_ping() -> bool:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
