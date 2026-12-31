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
import html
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
NO_LICENCE = "Нет свободной лицензии"


class WriteForbidden(PermissionError):
    """An attempt to change data in an external system. It never leaves this computer."""


class ConnectorError(RuntimeError):
    later = False  # nothing is wrong with the settings: an automatic load may try again in an hour


class NoData(ConnectorError):
    """The section can be read, but this period is empty: other periods may still have data."""


def _trusted() -> Any:
    """Certificates known to this computer (a company may have its own) and the usual public ones."""
    import ssl  # not in the page edition, which has no direct connections

    import certifi

    ctx = ssl.create_default_context()
    ctx.load_verify_locations(certifi.where())
    return ctx


def _said(data: bytes) -> tuple[str, str]:
    """(code, text) of an error in the words of the system: OData of 1C, or plain text of iiko or of a web server."""
    text = data[:20000].decode("utf-8", "replace")
    code = re.search(r'"code"\s*:\s*"?(-?\d+)|<(?:\w+:)?code>(-?\d+)<', text)
    said = re.search(r'"value"\s*:\s*"((?:[^"\\]|\\.)*)"|<(?:\w+:)?message[^>]*>([^<]*)<', text) if "odata" in text.lower() else None
    if said:
        plain = (said[1] or said[2] or "").replace('\\"', '"').replace("\\n", " ").replace("\\r", "")
    else:
        code, plain = None, re.sub(r"(?s)<(style|script|title).*?</\1>|<[^>]+>", " ", text)
    return next((g for g in code.groups() if g), "") if code else "", redact(" ".join(html.unescape(plain).split()))[:300]


def refusal(status: int, data: bytes, path: str) -> tuple[str, bool]:
    """Why the system refused, what to do about it, and whether it makes sense to repeat the request."""
    code, said = _said(data)
    quote = f". Ответ: «{said}»" if said else ""
    if re.search(r"licen[sc]e|лицензи", said, re.I) and status >= 400:
        return f"{NO_LICENCE}{quote}. Закройте лишние сеансы или добавьте лицензию", status >= 500
    if code and (status in (401, 403) or code == "20"):  # the password is right: 1C itself answers
        return f"Вход выполнен, но не хватает прав на чтение{quote}", False
    if status == 401:
        return "Неверный логин или пароль (401)", False
    if status == 403:
        return f"Доступ отклонён (403): проверьте логин, пароль и права на чтение{quote}", False
    if status == 404:
        return f"Раздел не найден (404): {path.split('?')[0][:120]}", False
    if status == 405:
        return "Сервер не разрешает читать этот раздел запросом GET (405). Другие запросы программа не отправляет: загрузите этот раздел файлом", False
    if status < 500 and status != 429:
        return f"Сервер отклонил запрос ({status}){quote}", False
    if code:
        return f"Система не смогла выполнить запрос ({status}){quote}", False
    return f"Сервер временно недоступен ({status}){quote}", True


def no_link(e: httpx.TransportError) -> tuple[str, bool]:
    """Why there is no connection, in the words an administrator can act on."""
    if "CERTIFICATE" in str(e).upper():
        return "Сертификат сервера не проходит проверку: он самоподписанный, просрочен или выдан на другое имя. Попросите администратора поставить действующий сертификат, проверку программа не отключает", False
    if isinstance(e, httpx.ConnectTimeout):
        return "Сервер не отвечает: проверьте адрес, порт и брандмауэр", True
    if isinstance(e, httpx.ReadTimeout):
        return "Сервер не успел ответить. Уменьшите период или повторите позже", True
    if isinstance(e, httpx.ConnectError):
        return "Не удалось соединиться: сервер выключен, порт закрыт или адрес указан неверно", True
    return f"Связь с сервером прервалась ({type(e).__name__})", True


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
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved and not ip.is_loopback:  # ::1, this computer, counts as reserved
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
    pause = 0.5  # seconds before the second attempt

    def __init__(self, base_url: str, allow: tuple[str, ...], *, auth: tuple[str, str] | None = None, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 120) -> None:
        self.base = check_address(base_url, resolve=transport is None)
        u = httpx.URL(self.base)
        guard = _Guard(transport or httpx.AsyncHTTPTransport(retries=1, verify=_trusted()), (u.scheme, u.host, u.port), tuple(re.compile(a) for a in allow), u.path.rstrip("/"))
        self._http = httpx.AsyncClient(transport=guard, auth=auth, timeout=timeout, follow_redirects=False, trust_env=transport is None, headers={"Accept-Language": "ru"})

    async def __aenter__(self) -> ReadOnlyClient:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: list[tuple[str, str]] | dict[str, str] | None = None, cookies: dict[str, str] | None = None, tries: int = 3) -> bytes:
        for attempt in range(1, tries + 1):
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
                why, again = refusal(r.status_code, bytes(data), path)
            except httpx.TransportError as x:
                why, again = no_link(x)
            if not again:
                e = ConnectorError(why)
                e.later = why.startswith(NO_LICENCE)
                raise e
            if attempt < tries:
                await asyncio.sleep(self.pause * 2 ** (attempt - 1))
        raise TemporaryError(why)
