"""Live quote streams. Each stream runs as its own asyncio task; a crash in
one stream is recorded and does not affect others or the API."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from astra.core.logging import get_logger
from astra.data.service import MarketDataService
from astra.services.audit import audit

log = get_logger("data.streams")


@dataclass
class StreamInfo:
    provider: str
    symbols: list[str]
    task: asyncio.Task | None = None
    received: int = 0
    stored: int = 0
    rejected: int = 0
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    latest: dict[str, dict] = field(default_factory=dict)


class StreamManager:
    def __init__(self, service: MarketDataService, persist_every_s: float = 5.0):
        self.service = service
        self.persist_every_s = persist_every_s
        self.streams: dict[str, StreamInfo] = {}

    async def _run(self, info: StreamInfo) -> None:
        a = self.service.get(info.provider)
        last_saved: dict[str, float] = {}
        try:
            async for q in a.stream_quotes(info.symbols):
                info.received += 1
                spec = a.instrument(q.symbol)
                now = time.monotonic()
                persist = now - last_saved.get(q.symbol, 0) >= self.persist_every_s
                try:
                    res = await self.service.accept_quote(info.provider, spec, q, persist=persist)
                except Exception as e:
                    info.rejected += 1
                    info.error = str(e)[:300]
                    continue
                if persist:
                    last_saved[q.symbol] = now
                    info.stored += 1
                info.latest[q.symbol] = res
        except asyncio.CancelledError:
            raise
        except Exception as e:
            info.error = f"{type(e).__name__}: {e}"[:300]
            log.exception("stream crashed", extra={"ctx": {"provider": info.provider}})
            audit("stream_crashed", entity="provider", entity_id=info.provider, level="error",
                  details={"error": info.error})

    def start(self, provider: str, symbols: list[str]) -> dict[str, Any]:
        a = self.service.get(provider)
        if not a.supports_websocket:
            raise ValueError(f"{provider} has no WebSocket stream")
        if not a.configured:
            raise ValueError(f"{provider} is not configured")
        self.stop(provider)
        info = StreamInfo(provider, [a.instrument(s).symbol for s in symbols])
        info.task = asyncio.create_task(self._run(info), name=f"stream:{provider}")
        self.streams[provider] = info
        audit("stream_started", actor="user", entity="provider", entity_id=provider,
              details={"symbols": info.symbols})
        return self.status()[provider]

    def stop(self, provider: str) -> bool:
        info = self.streams.pop(provider, None)
        if info and info.task:
            info.task.cancel()
            audit("stream_stopped", actor="user", entity="provider", entity_id=provider)
            return True
        return False

    async def stop_all(self) -> None:
        tasks = [i.task for i in self.streams.values() if i.task]
        for p in list(self.streams):
            self.stop(p)
        await asyncio.gather(*tasks, return_exceptions=True)

    def status(self) -> dict[str, dict]:
        out = {}
        for p, i in self.streams.items():
            ws = getattr(self.service.get(p), "ws_state", None)
            out[p] = {"provider": p, "symbols": i.symbols, "running": bool(i.task and not i.task.done()),
                      "received": i.received, "stored": i.stored, "rejected": i.rejected,
                      "error": i.error, "connected": ws.connected if ws else None,
                      "reconnects": ws.reconnects if ws else None, "latest": i.latest}
        return out
