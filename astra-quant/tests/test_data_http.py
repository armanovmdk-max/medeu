import time

import httpx
import pytest

from astra.data.http import ProviderError, ProviderHttp, RateLimiter
from tests.fixtures_http import router


def make(transport, **kw):
    return ProviderHttp("p", "https://x.test", rate=100, per=1, transport=transport,
                        backoff_base=0.01, **kw)


async def test_retry_then_success():
    n = {"i": 0}

    def flaky(req):
        n["i"] += 1
        return httpx.Response(429 if n["i"] < 3 else 200, json={"ok": n["i"]})

    h = make(router({"/a": flaky}))
    data, _ = await h.get_json("/a")
    assert data == {"ok": 3} and h.stats.retries == 2


async def test_gives_up_after_max_retries():
    h = make(router({"/a": (503, {"e": 1})}), max_retries=2)
    with pytest.raises(ProviderError) as e:
        await h.get_json("/a")
    assert e.value.status == 503 and h.stats.requests == 3


async def test_client_error_not_retried():
    h = make(router({"/a": (401, {"msg": "bad key"})}))
    with pytest.raises(ProviderError):
        await h.get_json("/a")
    assert h.stats.requests == 1 and h.stats.retries == 0


async def test_transport_error_retried_and_redacted():
    def boom(req):
        raise httpx.ConnectError("failed for https://x.test/a?api_key=SECRET123")

    h = make(router({"/a": boom}), max_retries=1)
    with pytest.raises(ProviderError) as e:
        await h.get_json("/a")
    assert "SECRET123" not in str(e.value) and h.stats.requests == 2


async def test_error_body_redacted():
    h = make(router({"/a": (400, {"msg": "apikey=SECRET123 invalid"})}))
    with pytest.raises(ProviderError) as e:
        await h.get_json("/a")
    assert "SECRET123" not in str(e.value)


async def test_cache():
    t = router({"/a": {"v": 1}})
    h = make(t)
    await h.get_json("/a", {"q": 1}, cache_ttl=60)
    await h.get_json("/a", {"q": 1}, cache_ttl=60)
    await h.get_json("/a", {"q": 2}, cache_ttl=60)
    assert len(t.calls) == 2 and h.cache.hits == 1


async def test_rate_limiter_throttles():
    rl = RateLimiter(rate=2, per=0.4)
    t0 = time.monotonic()
    for _ in range(4):
        await rl.acquire()
    assert time.monotonic() - t0 >= 0.35
