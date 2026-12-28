"""The only way to external systems: GET and HEAD, one host, known paths.

Four independent locks against changes in 1C and iiko:
1. `ReadOnlyClient` has no method that sends a body: only `get`.
2. The lowest network layer refuses any HTTP method except GET and HEAD, even if
   other code gets hold of the client.
3. A request may go only to the host of the connection; redirects are not followed.
4. Only paths from the allowlist of the system are possible.
In addition the owner is asked to create a user with read-only rights.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urlsplit

import httpx

from audit.core.logging import get_logger, redact
from audit.core.queue import TemporaryError

log = get_logger("connectors")
MAX_ANSWER = 150 * 1024 * 1024
SAFE_METHODS = frozenset({"GET", "HEAD"})


class WriteForbidden(PermissionError):
    """An attempt to change data in an external system. It never leaves this computer."""


class ConnectorError(RuntimeError):
    pass


class NoData(ConnectorError):
    """The section can be read, but this period is empty: other periods may still have data."""


def check_address(base_url: str, resolve: bool = True) -> str:
    """Validate the address of the server; returns it without a trailing slash."""
    u = urlsplit(base_url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ConnectorError("Адрес должен начинаться с http:// или https://")
    if u.username or u.password or u.query or u.fragment:
        raise ConnectorError("Адрес не должен содержать логин, пароль или параметры")
    if resolve:
        try:
            found = {ipaddress.ip_address(x[4][0].split("%")[0]) for x in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), type=socket.SOCK_STREAM)}
        except OSError as e:
            raise ConnectorError(f"Сервер {u.hostname} не найден") from e
        for ip in found:
            if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
                raise ConnectorError("Этот адрес запрещён")
            if u.scheme == "http" and not (ip.is_private or ip.is_loopback):
                raise ConnectorError("Через интернет подключайтесь только по https://, иначе пароль передаётся открыто")
    return base_url.strip().rstrip("/")


class _Guard(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport, origin: tuple[str, str, int | None], allow: tuple[re.Pattern[str], ...], prefix: str) -> None:
        self.inner, self.origin, self.allow, self.prefix = inner, origin, allow, prefix

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        u = request.url
        if request.method not in SAFE_METHODS:
            log.error("write attempt blocked", extra={"ctx": {"method": request.method, "path": u.path}})
            raise WriteForbidden(f"Метод {request.method} запрещён: система работает только на чтение")
        if (u.scheme, u.host, u.port) != self.origin:
            raise WriteForbidden("Запрос на другой сервер запрещён")
        path = u.path
        if ".." in path or not path.startswith(self.prefix) or not any(rx.fullmatch(path[len(self.prefix):]) for rx in self.allow):
            raise WriteForbidden(f"Путь не входит в список разрешённых для чтения: {path[:120]}")
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


class ReadOnlyClient:
    def __init__(self, base_url: str, allow: tuple[str, ...], *, auth: tuple[str, str] | None = None, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 120) -> None:
        self.base = check_address(base_url, resolve=transport is None)
        u = httpx.URL(self.base)
        guard = _Guard(transport or httpx.AsyncHTTPTransport(retries=1), (u.scheme, u.host, u.port), tuple(re.compile(a) for a in allow), u.path.rstrip("/"))
        self._http = httpx.AsyncClient(transport=guard, auth=auth, timeout=timeout, follow_redirects=False, trust_env=transport is None, headers={"Accept-Language": "ru"})

    async def __aenter__(self) -> ReadOnlyClient:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: list[tuple[str, str]] | dict[str, str] | None = None, cookies: dict[str, str] | None = None) -> bytes:
        for attempt in range(3):
            try:
                headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())} if cookies else None
                async with self._http.stream("GET", self.base + path, params=params, headers=headers) as r:
                    data = bytearray()
                    async for chunk in r.aiter_bytes():
                        data += chunk
                        if len(data) > MAX_ANSWER:
                            raise ConnectorError("Ответ слишком большой. Уменьшите период")
                if r.status_code < 300:
                    return bytes(data)
                if r.status_code < 400:
                    raise ConnectorError("Сервер перенаправляет на другой адрес. Укажите точный адрес API")
                if r.status_code in (401, 403):
                    raise ConnectorError(f"Доступ отклонён ({r.status_code}): проверьте логин, пароль и права на чтение")
                if r.status_code == 404:
                    raise ConnectorError(f"Раздел не найден (404): {path.split('?')[0][:120]}")
                if r.status_code < 500 and r.status_code != 429:
                    raise ConnectorError(f"Сервер отклонил запрос ({r.status_code}): {redact(bytes(data[:300]).decode('utf-8', 'replace'))}")
                why = f"Сервер временно недоступен ({r.status_code})"
            except httpx.TransportError as e:
                why = f"Нет связи с сервером ({type(e).__name__})"
            if attempt < 2:
                await asyncio.sleep(2 ** attempt * (0.5 if self._http.timeout.read and self._http.timeout.read > 5 else 0.01))
        raise TemporaryError(why)
