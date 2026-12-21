"""Command-line entry point.

    python -m astra.cli init-db
    python -m astra.cli serve
    python -m astra.cli health                       check every data provider
    python -m astra.cli fetch binance BTC/USDT 1h --limit 200
    python -m astra.cli quote kraken BTC/USD
    python -m astra.cli macro FEDFUNDS --limit 24
    python -m astra.cli backfill binance BTC/USDT 1h --bars 5000
    python -m astra.cli lab walk_forward binance BTC/USDT 1h trend_ema
"""

from __future__ import annotations

import argparse
import asyncio
import json


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


async def _with_service(fn):
    from astra.core.config import get_settings
    from astra.data.registry import build_adapters
    from astra.data.service import MarketDataService

    svc = MarketDataService(build_adapters(get_settings()))
    try:
        return await fn(svc)
    finally:
        await svc.aclose()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="astra")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db")
    srv = sub.add_parser("serve")
    srv.add_argument("--reload", action="store_true")
    h = sub.add_parser("health")
    h.add_argument("provider", nargs="?")
    f = sub.add_parser("fetch")
    f.add_argument("provider")
    f.add_argument("symbol")
    f.add_argument("timeframe", default="1h", nargs="?")
    f.add_argument("--limit", type=int, default=200)
    q = sub.add_parser("quote")
    q.add_argument("provider")
    q.add_argument("symbol")
    bf = sub.add_parser("backfill")
    bf.add_argument("provider")
    bf.add_argument("symbol")
    bf.add_argument("timeframe", default="1h", nargs="?")
    bf.add_argument("--bars", type=int, default=5000)
    lb = sub.add_parser("lab")
    lb.add_argument("kind", choices=["single", "optimization", "walk_forward"])
    lb.add_argument("provider")
    lb.add_argument("symbol")
    lb.add_argument("timeframe")
    lb.add_argument("template")
    lb.add_argument("--train-bars", type=int, default=2000)
    lb.add_argument("--test-bars", type=int, default=500)
    lb.add_argument("--objective", default="sharpe")
    m = sub.add_parser("macro")
    m.add_argument("series_id")
    m.add_argument("--limit", type=int, default=100)
    a = ap.parse_args(argv)

    from astra.core.config import get_settings
    from astra.core.logging import setup_logging
    from astra.db.session import create_schema, init_engine

    s = get_settings()
    setup_logging(s.resolved_log_dir, s.log_level)

    if a.cmd == "serve":
        import uvicorn

        uvicorn.run("astra.api.app:app", host=s.host, port=s.port, reload=a.reload)
        return 0

    init_engine(s.resolved_database_url)
    tables = create_schema()
    if a.cmd == "init-db":
        from astra.services.audit import audit

        audit("init_db", details={"tables": tables})
        print(f"Database ready at {s.resolved_database_url} ({len(tables)} tables)")
        return 0

    from astra.data.http import ProviderError

    try:
        if a.cmd == "health":
            res = asyncio.run(_with_service(lambda svc: svc.health(a.provider)))
            _print(res)
            return 0 if all(r["status"] in ("up", "unconfigured") for r in res) else 1
        if a.cmd == "fetch":
            _print(asyncio.run(_with_service(
                lambda svc: svc.ingest_candles(a.provider, a.symbol, a.timeframe, a.limit))))
        elif a.cmd == "quote":
            _print(asyncio.run(_with_service(lambda svc: svc.quote(a.provider, a.symbol))))
        elif a.cmd == "backfill":
            _print(asyncio.run(_with_service(
                lambda svc: svc.backfill(a.provider, a.symbol, a.timeframe, a.bars))))
        elif a.cmd == "lab":
            from astra.services.lab import LabRequest, execute

            r = execute(LabRequest(kind=a.kind, provider=a.provider, symbol=a.symbol, timeframe=a.timeframe,
                                   template=a.template, train_bars=a.train_bars, test_bars=a.test_bars,
                                   objective=a.objective), actor="cli")
            _print({k: r[k] for k in ("id", "kind", "strategy", "params", "bars", "start", "end", "metrics")}
                   | {"extra": {k: v for k, v in r["extra"].items() if k not in ("all", "fold_results")}})
        elif a.cmd == "macro":
            _print(asyncio.run(_with_service(lambda svc: svc.ingest_macro(a.series_id, a.limit))))
    except (ProviderError, ValueError, KeyError) as e:
        print(f"ERROR: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
