"""HTTP plumbing shared by all REST adapters: rate limiting, retries with
exponential backoff, a small TTL cache and request accounting."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from astra.core.logging import get_logger, redact

log = get_logger("data.http")

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class ProviderError(RuntimeError):
    def __init__(self, provider: str, message: str, status: int | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status


class RateLimiter:
    """Token bucket: `rate` requests per `per` seconds, bursts up to `rate`."""

    def __init__(self, rate: int, per: float):
        self.capacity = float(rate)
        self.tokens = float(rate)
        self.fill_rate = rate / per
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> float:
        """Wait for a token; returns seconds waited."""
        waited = 0.0
        async with self._lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.fill_rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return waited
                delay = (1 - self.tokens) / self.fill_rate
                waited += delay
                await asyncio.sleep(delay)


class TTLCache:
    def __init__(self, max_items: int = 512):
        self._d: dict[str, tuple[float, Any]] = {}
        self.max_items = max_items
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:
        item = self._d.get(key)
        if item and item[0] > time.monotonic():
            self.hits += 1
            return item[1]
        self._d.pop(key, None)
        self.misses += 1
        return None

    def set(self, key: str, value: Any, ttl: float) -> None:
        if len(self._d) >= self.max_items:
            self._d.pop(next(iter(self._d)))
        self._d[key] = (time.monotonic() + ttl, value)


@dataclass
class HttpStats:
    requests: int = 0
    errors: int = 0
    retries: int = 0
    rate_limited_wait_s: float = 0.0
    last_error: str | None = None
    last_latency_ms: float | None = None
    extra: dict = field(default_factory=dict)


class ProviderHttp:
    def __init__(self, provider: str, base_url: str, *, rate: int, per: float,
                 headers: dict[str, str] | None = None, timeout: float = 10.0,
                 max_retries: int = 3, backoff_base: float = 0.5,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.limiter = RateLimiter(rate, per)
        self.cache = TTLCache()
        self.stats = HttpStats()
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self._client = httpx.AsyncClient(base_url=self.base_url, headers=headers or {},
                                         timeout=timeout, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_json(self, path: str, params: dict[str, Any] | None = None,
                       cache_ttl: float = 0.0) -> tuple[Any, float]:
        """GET and decode JSON. Returns (payload, latency_ms)."""
        params = {k: v for k, v in (params or {}).items() if v is not None}
        key = f"{path}?{json.dumps(params, sort_keys=True, default=str)}"
        if cache_ttl > 0 and (hit := self.cache.get(key)) is not None:
            return hit, 0.0

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self.stats.rate_limited_wait_s += await self.limiter.acquire()
            t0 = time.perf_counter()
            try:
                self.stats.requests += 1
                r = await self._client.get(path, params=params)
                ms = (time.perf_counter() - t0) * 1000
                self.stats.last_latency_ms = ms
                if r.status_code in RETRY_STATUS and attempt < self.max_retries:
                    self.stats.retries += 1
                    retry_after = r.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after and retry_after.isdigit() \
                        else self.backoff_base * 2 ** attempt
                    log.warning("retrying", extra={"ctx": {"provider": self.provider, "path": path,
                                                           "status": r.status_code, "delay": delay}})
                    await asyncio.sleep(min(delay, 30))
                    continue
                if r.status_code >= 400:
                    raise ProviderError(self.provider, f"HTTP {r.status_code} on {path}: "
                                        + redact(r.text[:300]), r.status_code)
                data = r.json()
                if cache_ttl > 0:
                    self.cache.set(key, data, cache_ttl)
                return data, ms
            except (httpx.TransportError, httpx.TimeoutException) as e:
                last_exc = e
                if attempt < self.max_retries:
                    self.stats.retries += 1
                    await asyncio.sleep(self.backoff_base * 2 ** attempt)
                    continue
            except ProviderError as e:
                self.stats.errors += 1
                self.stats.last_error = str(e)
                raise
            except ValueError as e:  # invalid JSON
                last_exc = e
                break
        self.stats.errors += 1
        msg = f"request failed after retries: {type(last_exc).__name__}: {redact(str(last_exc))}"
        self.stats.last_error = msg
        raise ProviderError(self.provider, msg)
