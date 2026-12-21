"""TEST FIXTURES ONLY. Payloads reproduce each provider's response *format*
so that parsing can be tested offline. They are never used outside tests."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx

Handler = Callable[[httpx.Request], httpx.Response]


def router(routes: dict[str, object]) -> httpx.MockTransport:
    """Map URL path -> JSON body, (status, body), or a callable(request)."""
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        spec = routes.get(request.url.path)
        if spec is None:
            return httpx.Response(404, json={"error": "no route"})
        if callable(spec):
            return spec(request)
        status, body = spec if isinstance(spec, tuple) else (200, spec)
        return httpx.Response(status, content=json.dumps(body).encode(),
                              headers={"content-type": "application/json"})

    t = httpx.MockTransport(handle)
    t.calls = calls  # type: ignore[attr-defined]
    return t


H = 3_600_000  # one hour in ms
T0 = 1_796_083_200_000  # 2026-12-01T00:00:00Z, safely in the past


def binance_klines(n: int = 3, start_ms: int = T0) -> list:
    out = []
    for i in range(n):
        o = 100 + i
        out.append([start_ms + i * H, f"{o}.0", f"{o + 2}.0", f"{o - 1}.0", f"{o + 1}.0", "10.5",
                    start_ms + (i + 1) * H - 1, "1050.0", 42, "5.0", "500.0", "0"])
    return out
