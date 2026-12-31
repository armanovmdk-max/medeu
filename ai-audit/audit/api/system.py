"""Connections to 1C and iiko, Claude settings and call log, live events."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select

from audit.ai import client as cl
from audit.ai import pricing
from audit.api.deps import Admin, Auditor, Route, Svc, Viewer, act, allowed, business, here, owned
from audit.connectors import control, guide
from audit.connectors.folder import check_folder
from audit.connectors.service import SYSTEMS, next_time, plan_of, schedule, schedule_probe
from audit.connectors.transport import ConnectorError, check_address
from audit.core import safety, vault
from audit.core.config import get_settings
from audit.core.events import as_dict, bus
from audit.db.models import ApiCall, Connection, Event, Plan, utcnow
from audit.db.session import session_scope
from audit.engine import taxonomy as tx
from audit.reports import export
from audit.reports.build import plain

router = APIRouter(prefix="/api", route_class=Route)


# ---------- external systems ----------
class ConnectionIn(BaseModel):
    system: str = Field(pattern="^(1c|iiko|folder)$")
    name: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=2, max_length=500, description="адрес сервера или путь к папке")
    login: str = Field("", max_length=200)
    password: SecretStr = SecretStr("")
    config: dict[str, Any] = {}
    read_only_user: bool = Field(False, description="владелец подтвердил, что у пользователя права только на чтение")


class ConnectionPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    base_url: str | None = Field(None, min_length=2, max_length=500)
    login: str | None = Field(None, max_length=200)
    password: SecretStr | None = None
    config: dict[str, Any] | None = None


class SyncIn(BaseModel):
    period_from: date
    period_to: date
    datasets: list[str] = []


class PlanIn(BaseModel):
    every: str = Field("", pattern="^(|hour|day|week)$")
    at: str = Field("04:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    months: int = Field(3, ge=1, le=12)
    audit: bool = True
    use_ai: bool = False


class ControlIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    kind: str
    value: Decimal | None = Field(None, ge=-Decimal(10) ** 13, le=Decimal(10) ** 13)


def _conn(c: Connection, p: Plan | None = None) -> dict[str, Any]:
    auto = {"every": p.every, "at": p.at, "months": p.months, "audit": p.audit, "use_ai": p.use_ai, "next_at": p.next_at if p.every else None, "last": p.last or {}, "waiting": bool(p.run)} if p else None
    return {"plan": auto, "access": (p.access or None) if p else None, "id": c.id, "system": c.system, "name": c.name, "base_url": c.base_url, "login": c.login, "config": c.config or {}, "status": c.status, "status_text": c.status_text, "checked_at": c.checked_at,
            "synced_at": c.synced_at, "datasets": SYSTEMS[c.system].datasets}


def _address(system: str, url: str) -> str:
    try:
        return str(check_folder(url)) if system == "folder" else check_address(url, resolve=False)
    except ConnectorError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/businesses/{business_id}/connections")
def connections(business_id: int, u: Viewer) -> list[dict]:
    business(u, business_id)
    with session_scope() as db:
        return [_conn(c, p) for c, p in db.execute(select(Connection, Plan).outerjoin(Plan, Plan.connection_id == Connection.id).where(Connection.business_id == business_id).order_by(Connection.id))]


@router.post("/businesses/{business_id}/connections", dependencies=[Depends(here)])
def add_connection(business_id: int, body: ConnectionIn, u: Admin) -> dict:
    business(u, business_id)
    if body.system != "folder" and not body.read_only_user:
        raise HTTPException(422, "Создайте в системе отдельного пользователя с правами только на чтение и отметьте это")
    url = _address(body.system, body.base_url)
    with session_scope() as db:
        c = Connection(business_id=business_id, system=body.system, name=body.name, base_url=url, login=body.login, config=body.config)
        db.add(c)
        db.flush()
        out, secret = _conn(c), c.secret_name
    if body.password.get_secret_value():
        vault.put(secret, body.password.get_secret_value())
    act(u, "connection.add", business_id, name=body.name, system=body.system)
    return out


@router.patch("/connections/{connection_id}", dependencies=[Depends(here)])
def edit_connection(connection_id: int, body: ConnectionPatch, u: Admin) -> dict:
    c0 = owned(u, Connection, connection_id)
    url = _address(c0.system, body.base_url) if body.base_url else None
    # a saved password is never sent to a new address: it must be typed again
    if c0.system != "folder" and url and url != c0.base_url and not (body.password and body.password.get_secret_value()):
        raise HTTPException(422, "Адрес изменён: введите пароль заново")
    if body.password and body.password.get_secret_value():
        vault.put(c0.secret_name, body.password.get_secret_value())
    with session_scope() as db:
        c = db.get(Connection, connection_id)
        for k in ("name", "login", "config"):
            if (v := getattr(body, k)) is not None:
                setattr(c, k, v)
        p = db.get(Plan, connection_id)
        if url and p and url != c.base_url:  # what was seen and what could be read there says nothing about the new place
            p.seen, p.access = {}, {}
        if url:
            c.base_url = url
        c.status, c.status_text = "new", ""
        out = _conn(c, p)
    act(u, "connection.edit", c0.business_id, id=connection_id)
    return out


@router.delete("/connections/{connection_id}")
def drop_connection(connection_id: int, u: Admin) -> dict:
    """Forgets the address and the password. Loaded documents stay."""
    c0 = owned(u, Connection, connection_id)
    vault.delete(c0.secret_name)
    with session_scope() as db:
        db.delete(db.get(Connection, connection_id))
    act(u, "connection.delete", c0.business_id, name=c0.name)
    return {"ok": True}


@router.post("/connections/{connection_id}/test")
async def test_connection(connection_id: int, u: Auditor, svc: Svc) -> dict:
    await asyncio.to_thread(owned, u, Connection, connection_id)
    return await svc.conn.test(connection_id)


@router.post("/connections/{connection_id}/probe")
def probe(connection_id: int, u: Auditor, svc: Svc) -> dict:
    """Reads two weeks of every section and saves nothing. The result comes with the connection."""
    c = owned(u, Connection, connection_id)
    if c.status == "sync":
        raise HTTPException(409, "Идёт загрузка. Дождитесь её окончания")
    schedule_probe(svc.queue, connection_id)
    act(u, "connection.probe", c.business_id, id=connection_id)
    return {"ok": True}


@router.put("/connections/{connection_id}/plan")
def set_plan(connection_id: int, body: PlanIn, u: Admin) -> dict:
    """Automatic loads. The first one comes at the chosen time; missed ones are done after the start of the program."""
    c0 = owned(u, Connection, connection_id)
    with session_scope() as db:
        p = plan_of(db, connection_id)
        for k, v in body.model_dump().items():
            setattr(p, k, v)
        p.next_at, p.attempts = next_time(p), 0
        out = _conn(db.get(Connection, connection_id), p)
    act(u, "connection.plan", c0.business_id, id=connection_id, **body.model_dump())
    return out


@router.get("/connections/{connection_id}/control")
def control_totals(connection_id: int, u: Viewer) -> dict:
    owned(u, Connection, connection_id)
    with session_scope() as db:
        return control.totals(db, db.get(Connection, connection_id))


@router.put("/connections/{connection_id}/control")
def set_control(connection_id: int, body: ControlIn, u: Auditor) -> dict:
    """A total from the report of the client's own system. Empty removes it."""
    c = owned(u, Connection, connection_id)
    if body.kind not in tx.KINDS:
        raise HTTPException(422, "Неизвестный вид записи")
    with session_scope() as db:
        p = plan_of(db, connection_id)
        said = {k: v for k, v in (p.control or {}).items() if k != f"{body.month}|{body.kind}"}
        if body.value is not None:
            said[f"{body.month}|{body.kind}"] = {"value": str(body.value), "by": u.login, "at": utcnow().isoformat()}
        p.control = said
        db.flush()
        out = control.totals(db, db.get(Connection, connection_id))
    act(u, "connection.control", c.business_id, id=connection_id, month=body.month, kind=body.kind, value=body.value)
    return out


@router.get("/guides")
def guides(_: Viewer) -> dict:
    return guide.guides()


@router.get("/guides/{key}/pdf")
def guide_pdf(key: str, _: Viewer) -> Response:
    """A sheet that is sent to the client or to the administrator of 1C or iiko."""
    if key not in guide.GUIDES:
        raise HTTPException(404, "Инструкции нет")
    return Response(export.guide_pdf(guide.guides()[key]), media_type=export.MIME["pdf"], headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(guide.FILE[key])}.pdf"})


@router.get("/safety")
def data_safety(_: Admin) -> list[dict]:
    return safety.report()


@router.post("/connections/{connection_id}/sync")
def sync(connection_id: int, body: SyncIn, u: Auditor, svc: Svc) -> dict:
    c = owned(u, Connection, connection_id)
    if body.period_from > body.period_to or body.period_to - body.period_from > timedelta(days=1100):
        raise HTTPException(422, "Проверьте период: не больше трёх лет, начало раньше конца")
    if set(body.datasets) - set(SYSTEMS[c.system].datasets):
        raise HTTPException(422, "Неизвестный раздел")
    if c.status == "sync":
        raise HTTPException(409, "Загрузка уже идёт. Дождитесь её окончания")
    schedule(svc.queue, connection_id, body.period_from, body.period_to, body.datasets)
    act(u, "connection.sync", c.business_id, id=connection_id, period=[body.period_from, body.period_to])
    return {"ok": True}


# ---------- Claude ----------
class ClaudePatch(BaseModel):
    model: str | None = Field(None, pattern=r"^claude-[a-z0-9\-.]{2,60}$")
    effort: str | None = Field(None, pattern="^(low|medium|high|xhigh|max)$")
    month_budget_usd: float | None = Field(None, ge=0, le=100000)
    audit_budget_usd: float | None = Field(None, ge=0, le=100000)
    requests_per_minute: int | None = Field(None, ge=1, le=2000)
    max_parallel: int | None = Field(None, ge=1, le=32)
    max_output_tokens: int | None = Field(None, ge=4000, le=128000)
    agent_turns: int | None = Field(None, ge=1, le=20)
    anonymize: bool | None = None
    fallback: bool | None = None


class Key(BaseModel):
    key: SecretStr


def _claude_view() -> dict[str, Any]:
    s = cl.load_settings()
    problem = None
    try:
        key, src = vault.claude_key()
    except vault.VaultError as e:
        key, src, problem = None, None, str(e)
    month = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as db:
        n, ti, to, cr, cost = db.execute(select(func.count(), func.coalesce(func.sum(ApiCall.input_tokens), 0), func.coalesce(func.sum(ApiCall.output_tokens), 0), func.coalesce(func.sum(ApiCall.cache_read_tokens), 0),
                                                func.coalesce(func.sum(ApiCall.cost_usd), 0)).where(ApiCall.at >= month, ApiCall.status != "cached")).one()
        err = db.scalar(select(func.count()).select_from(ApiCall).where(ApiCall.at >= month, ApiCall.status == "error"))
        tested = db.scalar(select(ApiCall).where(ApiCall.purpose == "connection_test").order_by(ApiCall.id.desc()).limit(1))
        test = {"at": tested.at, "status": tested.status, "model": tested.model, "error": tested.error} if tested else None
    price = pricing.price(s.model)
    # Only a fingerprint of the key: the browser never receives the key or a part of it.
    return {"settings": s.model_dump(), "key": {"set": bool(key), "source": src, "fingerprint": vault.fingerprint(key) if key else None, "problem": problem},
            "month": {"calls": n, "input_tokens": ti, "output_tokens": to, "cache_read_tokens": cr, "errors": err, "cost_usd": cost if isinstance(cost, Decimal) else Decimal(cost), "budget_usd": s.month_budget_usd},
            "price": {"input": price[0], "output": price[1]}, "last_test": test}


@router.get("/claude")
def claude(_: Admin) -> dict:
    return _claude_view()


@router.get("/claude/status")
def claude_status(u: Viewer, svc: Svc, business_id: int | None = None) -> dict:
    if business_id is not None:
        business(u, business_id)
    off = svc.claude.problem(None)
    data = svc.claude.problem(business_id) if business_id else off
    return {"model": cl.load_settings().model, "connected": off is None, "problem": data, "photos_problem": svc.claude.problem(business_id, True) if business_id else data}


@router.patch("/claude")
async def edit_claude(body: ClaudePatch, u: Admin, svc: Svc) -> dict:
    s = await asyncio.to_thread(cl.load_settings)
    ch = body.model_dump(exclude_none=True)
    if "model" in ch and ch["model"] != s.model:
        try:  # what the model can do is asked from the API, not guessed
            m = next((x for x in await svc.claude.models() if x["id"] == ch["model"]), None)
        except (cl.ClaudeUnavailable, cl.ClaudeError, RuntimeError) as e:
            raise HTTPException(409, f"Модель нельзя проверить: {e}") from e
        if not m or not m["usable"]:
            raise HTTPException(422, "Эта модель не поддерживает ответы по схеме. Выберите другую")
        ch |= {"supports_effort": m["effort"], "supports_images": m["images"]}
    await asyncio.to_thread(cl.save_settings, s.model_copy(update=ch))
    act(u, "claude.settings", **ch)
    return await asyncio.to_thread(_claude_view)


@router.put("/claude/key", dependencies=[Depends(here)])
def put_key(body: Key, u: Admin) -> dict:
    v = body.key.get_secret_value().strip()
    if not v.startswith("sk-ant-") or not 20 <= len(v) <= 300 or any(ch.isspace() for ch in v):
        raise HTTPException(422, "Это не похоже на ключ Claude API: он начинается с sk-ant-")
    if get_settings().anthropic_api_key and get_settings().anthropic_api_key.get_secret_value():
        raise HTTPException(409, "Ключ задан переменной AUDIT_ANTHROPIC_API_KEY на сервере. Измените его там")
    vault.put(vault.CLAUDE_KEY, v)
    act(u, "claude.key", fingerprint=vault.fingerprint(v))
    return _claude_view()


@router.delete("/claude/key")
def drop_key(u: Admin) -> dict:
    vault.delete(vault.CLAUDE_KEY)
    act(u, "claude.key.delete")
    return _claude_view()


@router.post("/claude/test")
async def test_claude(u: Admin, svc: Svc) -> dict:
    try:
        r = await svc.claude.test()
    except (cl.ClaudeUnavailable, cl.ClaudeError, RuntimeError) as e:
        return {"ok": False, "error": str(e)}
    act(u, "claude.test", model=r["model"])
    return r


@router.get("/claude/models")
async def models(_: Admin, svc: Svc) -> list[dict]:
    try:
        return await svc.claude.models()
    except (cl.ClaudeUnavailable, cl.ClaudeError, RuntimeError) as e:
        raise HTTPException(409, str(e)) from e


@router.get("/claude/calls")
def calls(_: Admin, before: int | None = None, limit: int = 100) -> list[dict]:
    with session_scope() as db:
        q = select(ApiCall).order_by(ApiCall.id.desc()).limit(min(limit, 500))
        if before:
            q = q.where(ApiCall.id < before)
        return [{k: getattr(c, k) for k in ("id", "at", "purpose", "agent", "business_id", "audit_id", "document_id", "model", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "cost_usd", "ms", "status",
                                            "stop_reason", "request_id", "error")} for c in db.scalars(q)]


# ---------- events ----------
def _visible(e: dict[str, Any], ids: set[int] | None) -> bool:
    return ids is None or (e.get("business_id") is not None and e["business_id"] in ids)


@router.get("/events")
def events(u: Viewer, business_id: int | None = None, audit_id: int | None = None, before: int | None = None, limit: int = 100) -> list[dict]:
    ids = allowed(u)
    if business_id is not None:
        business(u, business_id)
    with session_scope() as db:
        q = select(Event).order_by(Event.id.desc()).limit(min(limit, 500))
        if business_id is not None:
            q = q.where(Event.business_id == business_id)
        if audit_id is not None:
            q = q.where(Event.audit_id == audit_id)
        if before:
            q = q.where(Event.id < before)
        if ids is not None:
            q = q.where(Event.business_id.in_(ids))
        return [as_dict(e) for e in db.scalars(q)][::-1]


@router.get("/stream")
async def stream(request: Request, u: Viewer, after: int = 0) -> StreamingResponse:
    """Server-sent events. After a break the browser sends Last-Event-ID (or `after`) and gets what it missed."""
    last = request.headers.get("last-event-id") or str(after)
    ids = await asyncio.to_thread(allowed, u)
    stop: asyncio.Event = request.app.state.stopping

    def missed(after: int) -> list[dict]:
        with session_scope() as db:
            return [as_dict(e) for e in db.scalars(select(Event).where(Event.id > after).order_by(Event.id).limit(1000))]

    def pack(e: dict[str, Any]) -> str:
        head = f"id: {e['id']}\n" if e.get("id") else ""
        return f"{head}data: {json.dumps(plain(e), ensure_ascii=False)}\n\n"

    async def gen():
        q = bus.subscribe()
        seen = int(last) if last.isdigit() else 0
        try:
            yield "retry: 2000\n\n"
            if seen:
                for e in await asyncio.to_thread(missed, seen):
                    seen = e["id"]
                    if _visible(e, ids):
                        yield pack(e)
            idle = 0
            while not stop.is_set():
                try:
                    async with asyncio.timeout(1):
                        e = await q.get()
                except TimeoutError:
                    idle += 1
                    if idle % 15 == 0:
                        yield ": keep\n\n"
                    if await request.is_disconnected():
                        return
                    continue
                if e.get("type") == "_overflow":
                    return  # the browser reconnects and reads the rest from the database
                if (not e["id"] or e["id"] > seen) and _visible(e, ids):
                    yield pack(e)
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
