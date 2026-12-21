"""Additive schema migrations: add columns that exist in the models but not
yet in an existing database. Never drops or alters data."""

from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from astra.db.base import Base


def add_missing_columns(engine: Engine) -> list[str]:
    added = []
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                sd = getattr(col.server_default, "arg", None)
                if not col.nullable and sd is None:
                    raise RuntimeError(f"cannot auto-add NOT NULL column {table.name}.{col.name} "
                                       "without a server default")
                ddl = col.type.compile(dialect=engine.dialect)
                if sd is not None:
                    ddl += f" NOT NULL DEFAULT {sd if isinstance(sd, str) else sd.text}"
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))
                added.append(f"{table.name}.{col.name}")
    return added
