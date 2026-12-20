"""WebSocket helper: connect, subscribe, yield decoded messages, reconnect
with exponential backoff. Connection state is exposed for monitoring."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import websockets

from astra.core.logging import get_logger, redact

log = get_logger("data.ws")


@dataclass
class WsState:
    connected: bool = False
    reconnects: int = 0
    messages: int = 0
    last_error: str | None = None


async def ws_messages(url: str, on_open: Callable[[], list[dict]] | None = None, *,
                      state: WsState | None = None, max_backoff: float = 60.0,
                      max_reconnects: int | None = None) -> AsyncIterator[Any]:
    state = state or WsState()
    backoff = 1.0
    while True:
        try:
            async with websockets.connect(url, open_timeout=15, ping_interval=20,
                                          ping_timeout=20, max_size=2**22) as ws:
                state.connected = True
                backoff = 1.0
                for msg in (on_open() if on_open else []):
                    await ws.send(json.dumps(msg))
                async for raw in ws:
                    state.messages += 1
                    try:
                        yield json.loads(raw)
                    except ValueError:
                        log.warning("non-JSON ws message", extra={"ctx": {"url": url}})
        except asyncio.CancelledError:
            state.connected = False
            raise
        except Exception as e:
            state.last_error = redact(f"{type(e).__name__}: {e}")[:300]
            log.warning("ws disconnected", extra={"ctx": {"url": url.split("?")[0],
                                                          "error": state.last_error}})
        state.connected = False
        state.reconnects += 1
        if max_reconnects is not None and state.reconnects > max_reconnects:
            return
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, max_backoff)
