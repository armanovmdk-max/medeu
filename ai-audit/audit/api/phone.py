"""The program on a telephone: the door for Wi-Fi and the code that is shown on the computer."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from audit.api.deps import Admin, Route, Viewer, act, here
from audit.core import phone
from audit.core.config import get_settings
from audit.db.models import User
from audit.db.session import session_scope

router = APIRouter(prefix="/api", route_class=Route)


class Switch(BaseModel):
    on: bool


class For(BaseModel):
    user_id: int | None = None  # an administrator can connect the telephone of an employee


def _view(request: Request, u: User) -> dict[str, Any]:
    s, door = get_settings(), request.app.state.door
    if s.local and not s.cookie_secure:
        return {"mode": "wifi", "on": door.on, "addresses": [f"http://{ip}:{door.port}" for ip in phone.addresses()] if door.on else [], "switch": u.role == "admin" and not request.scope.get("lan")}
    return {"mode": "server", "on": True, "addresses": [f"{'https' if s.cookie_secure else request.url.scheme}://{request.headers.get('host', '')}"], "switch": False}


@router.get("/phone")
def state(request: Request, u: Viewer) -> dict:
    return _view(request, u)


@router.put("/phone", dependencies=[Depends(here)])
async def switch(body: Switch, request: Request, u: Admin) -> dict:
    s, door = get_settings(), request.app.state.door
    if not s.local or s.cookie_secure:
        raise HTTPException(409, "Программа уже открыта по адресу сервера: телефон подключается к нему")
    if body.on:
        try:
            await door.open((await asyncio.to_thread(phone.saved)).get("port", 0))
        except OSError as e:
            raise HTTPException(409, str(e)) from e
        await asyncio.to_thread(phone.save, on=True, port=door.port)
    else:
        await door.close()
        await asyncio.to_thread(phone.save, on=False)
    await asyncio.to_thread(act, u, "phone.on" if body.on else "phone.off")
    return await asyncio.to_thread(_view, request, u)


@router.post("/phone/code", dependencies=[Depends(here)])
def code(body: For, request: Request, u: Viewer) -> dict:
    """A code for ten minutes: the telephone signs in as the person it was made for."""
    who = body.user_id or u.id
    if who != u.id:
        if u.role != "admin":
            raise HTTPException(403, "Недостаточно прав")
        with session_scope() as db:
            if not db.scalar(select(User.id).where(User.id == who, User.active)):
                raise HTTPException(404, "Сотрудник не найден или отключён")
    v = _view(request, u)
    if not v["addresses"]:
        raise HTTPException(409, "Компьютер не подключён к Wi-Fi или локальной сети" if v["on"] else "Сначала включите доступ с телефона")
    c = request.app.state.codes.new(who)
    act(u, "phone.code", user_id=who)
    return {"code": c, "minutes": phone.MINUTES, "items": [{"address": a, "qr": phone.qr(f"{a}/#pair={c}")} for a in v["addresses"]]}
