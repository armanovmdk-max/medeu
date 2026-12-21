from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, TypeDecorator
from sqlalchemy.orm import DeclarativeBase

from astra.core.clock import ensure_utc


class UTCDateTime(TypeDecorator):
    """Stores datetimes as UTC and always returns aware UTC datetimes,
    on SQLite (which drops tz info) as well as PostgreSQL."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetime rejected: all timestamps must be timezone-aware UTC")
        return ensure_utc(value)

    def process_result_value(self, value: datetime | None, dialect):
        return None if value is None else ensure_utc(value)


class Base(DeclarativeBase):
    pass
