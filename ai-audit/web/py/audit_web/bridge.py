"""Requests from Python to the page: pictures, Claude, saving."""

from __future__ import annotations

from typing import Any

from pyodide.ffi import to_js


class PageError(RuntimeError):
    def __init__(self, code: str, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.code, self.reason = code, reason


class Bridge:
    def __init__(self, js: Any) -> None:
        self._js = js

    async def ask(self, kind: str, **data: Any) -> Any:
        from js import Object

        r = (await self._js.ask(kind, to_js(data, dict_converter=Object.fromEntries))).to_py()
        if not r["ok"]:
            raise PageError(r.get("code") or "error", r.get("message") or "", r.get("reason") or "")
        v = r.get("value")
        return bytes(v) if isinstance(v, memoryview) else v

    def tell(self, kind: str, **data: Any) -> None:
        from js import Object

        self._js.tell(kind, to_js(data, dict_converter=Object.fromEntries))

    async def need(self, group: str) -> None:
        """Libraries for PDF and for reports come after the start: wait for them here."""
        await self._js.need(group)
