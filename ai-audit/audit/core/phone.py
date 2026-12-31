"""The program on a telephone: a second door for the same Wi-Fi network and codes for signing in.

The program itself keeps listening to this computer only. The door is opened by its owner, answers
home and office networks only and never takes keys and passwords of other systems: Wi-Fi has no HTTPS.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import os
import secrets
import socket
import threading
import time
from typing import Any

from audit.core.logging import get_logger
from audit.db.models import Setting
from audit.db.session import session_scope

log = get_logger("phone")
KEY, FIRST_PORT, PORTS = "phone", 8200, 20
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no signs that look like each other
MINUTES, USES = 10, 3  # an iPhone asks once more when the program is opened from its own icon
DAYS = 30


def saved() -> dict[str, Any]:
    with session_scope() as db:
        x = db.get(Setting, KEY)
        return dict(x.value) if x else {}


def save(**kw: Any) -> None:
    with session_scope() as db:
        x = db.get(Setting, KEY)
        if x:
            x.value = {**x.value, **kw}
        else:
            db.add(Setting(key=KEY, value=kw))


def home(ip: str) -> bool:
    """An address of a home or office network, not of the internet."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    a = getattr(a, "ipv4_mapped", None) or a
    return (a.is_private or a.is_loopback) and not a.is_unspecified


def addresses() -> list[str]:
    """Addresses of this computer in its networks, the main one first."""
    found: list[str] = []
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as x:
        x.connect(("192.0.2.1", 9))  # nothing is sent: the system only chooses the network card
        found.append(x.getsockname()[0])
    with contextlib.suppress(OSError):
        found += [str(x[4][0]) for x in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    return [ip for ip in dict.fromkeys(found) if home(ip) and not (a := ipaddress.ip_address(ip)).is_loopback and not a.is_link_local]


def _listen(first: int) -> socket.socket:
    """The same port every time: the icon on the telephone remembers it."""
    for port in dict.fromkeys([first, *range(FIRST_PORT, FIRST_PORT + PORTS)]):
        x = socket.socket(socket.AF_INET)
        try:
            if os.name != "nt":  # on Windows the option would allow a port that is in use
                x.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            x.bind(("0.0.0.0", port))  # noqa: S104 - strangers are turned away in __call__
            x.listen(100)
            return x
        except OSError:
            x.close()
    raise OSError(f"Порты {FIRST_PORT}–{FIRST_PORT + PORTS - 1} заняты другими программами")


class Door:
    def __init__(self, app: Any) -> None:
        self.app, self.port = app, 0
        self._server: Any = None
        self._task: asyncio.Task[None] | None = None

    @property
    def on(self) -> bool:
        return self._task is not None and not self._task.done()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or not home((scope.get("client") or ("",))[0]):
            if scope["type"] == "http":
                await send({"type": "http.response.start", "status": 403, "headers": [(b"content-length", b"0")]})
                await send({"type": "http.response.body", "body": b""})
            return
        await self.app({**scope, "lan": True}, receive, send)

    async def open(self, port: int = 0) -> None:
        if self.on:
            return
        import uvicorn

        class Server(uvicorn.Server):
            def capture_signals(self) -> Any:  # Ctrl+C belongs to the main server
                return contextlib.nullcontext()

        x = await asyncio.to_thread(_listen, port or FIRST_PORT)
        self.port = x.getsockname()[1]
        self._server = Server(uvicorn.Config(self, lifespan="off", log_config=None, access_log=False, timeout_graceful_shutdown=1, server_header=False, proxy_headers=False))
        self._task = asyncio.create_task(self._server.serve(sockets=[x]))
        while not self._server.started and not self._task.done():
            await asyncio.sleep(0.02)
        log.info("door opened", extra={"ctx": {"port": self.port}})

    async def close(self) -> None:
        if self._task:
            self._server.should_exit = True
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


class Codes:
    """Short codes shown on the computer: the password does not have to be typed on a telephone or sent over Wi-Fi."""

    def __init__(self) -> None:
        self._lock, self._all = threading.Lock(), dict[str, list[float]]()

    def new(self, user_id: int) -> str:
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        with self._lock:  # the previous code of this person stops working
            self._all = {k: v for k, v in self._all.items() if v[0] != user_id and v[1] > time.monotonic()}
            self._all[code] = [user_id, time.monotonic() + MINUTES * 60, USES]
        return code

    def use(self, code: str) -> int | None:
        code = "".join(ch for ch in code.upper() if ch.isalnum())
        with self._lock:
            x = self._all.get(code)
            if not x or x[1] < time.monotonic() or x[2] <= 0:
                return None
            x[2] -= 1
            return int(x[0])


def qr(text: str) -> list[str]:
    """Rows of a QR code: 1 is a dark square."""
    from reportlab.graphics.barcode import qrencoder

    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    q.addData(text)
    q.make()
    n = q.getModuleCount()
    return ["".join("1" if q.isDark(r, c) else "0" for c in range(n)) for r in range(n)]
