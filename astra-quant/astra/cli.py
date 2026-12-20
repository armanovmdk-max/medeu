"""Command-line entry point.

    python -m astra.cli init-db     create the database schema
    python -m astra.cli serve       start the API + dashboard
"""

from __future__ import annotations

import argparse


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="astra")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db")
    srv = sub.add_parser("serve")
    srv.add_argument("--reload", action="store_true")
    a = ap.parse_args(argv)

    from astra.core.config import get_settings
    from astra.core.logging import setup_logging

    s = get_settings()
    setup_logging(s.resolved_log_dir, s.log_level)

    if a.cmd == "init-db":
        from astra.db.session import create_schema, init_engine
        from astra.services.audit import audit

        init_engine(s.resolved_database_url)
        tables = create_schema()
        audit("init_db", details={"tables": tables})
        print(f"Database ready at {s.resolved_database_url} ({len(tables)} tables)")
        return 0

    import uvicorn

    uvicorn.run("astra.api.app:app", host=s.host, port=s.port, reload=a.reload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
