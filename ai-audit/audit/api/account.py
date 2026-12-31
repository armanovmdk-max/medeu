"""First start, login, users, actions, backups."""

from __future__ import annotations

import hmac
import ipaddress

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from audit import __version__
from audit.api.deps import Admin, Route, Viewer, act, here
from audit.core import backup, phone, security
from audit.core.config import get_settings
from audit.core.events import emit
from audit.db.models import ActionLog, LoginSession, Membership, User
from audit.db.session import session_scope

router = APIRouter(prefix="/api", route_class=Route)
throttle = security.LoginThrottle()


class Credentials(BaseModel):
    login: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=200)


class Setup(Credentials):
    name: str = Field("", max_length=200)
    token: str = Field("", max_length=200)


class Pair(BaseModel):
    code: str = Field(min_length=1, max_length=40)


class NewPassword(BaseModel):
    old: str = Field(max_length=200)
    new: str = Field(min_length=8, max_length=200)


class NewUser(Credentials):
    name: str = Field("", max_length=200)
    role: str = Field("viewer", pattern="^(viewer|auditor|admin)$")
    businesses: list[int] = []


class UserPatch(BaseModel):
    name: str | None = Field(None, max_length=200)
    role: str | None = Field(None, pattern="^(viewer|auditor|admin)$")
    active: bool | None = None
    password: str | None = Field(None, min_length=8, max_length=200)
    businesses: list[int] | None = None


def _local(request: Request) -> bool:
    """Opened from this very computer: loopback address, no proxy in between, a local host name."""
    try:
        ip = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    proxied = any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip"))
    return ip.is_loopback and not proxied and (request.url.hostname or "") in ("localhost", "127.0.0.1", "::1")


def _visitor(request: Request) -> str:
    """Address for counting failed attempts. Behind a proxy all visitors would share one, and a stranger could lock everybody out."""
    if get_settings().behind_proxy and not request.scope.get("lan") and (via := request.headers.get("x-forwarded-for")):
        return via.split(",")[-1].strip()[:60]  # the last one is written by the proxy itself
    return request.client.host if request.client else ""


def _user(u: User) -> dict:
    return {"id": u.id, "login": u.login, "name": u.name, "role": u.role, "active": u.active}


def _cookie(response: Response, token: str, hours: int = 0) -> None:
    s = get_settings()
    response.set_cookie(security.COOKIE, token, max_age=(hours or s.session_hours) * 3600, httponly=True, samesite="strict", secure=s.cookie_secure, path="/")


def _hash(password: str) -> str:
    try:
        return security.hash_password(password)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/session")
def session_info(request: Request) -> dict:
    with session_scope() as db:
        empty = db.scalar(select(func.count()).select_from(User)) == 0
        u = security.user_by_token(db, request.cookies.get(security.COOKIE))
        return {"version": __version__, "setup": empty, "setup_token": empty and not _local(request), "user": _user(u) if u else None, "lan": bool(request.scope.get("lan"))}


@router.post("/setup", dependencies=[Depends(here)])
def setup(body: Setup, request: Request, response: Response) -> dict:
    key = f"setup:{_visitor(request)}"
    if throttle.blocked(key):
        raise HTTPException(429, "Слишком много попыток. Подождите 10 минут")
    t = get_settings().setup_token
    ok = bool(t and body.token and hmac.compare_digest(t.get_secret_value(), body.token))
    if not ok and not _local(request):
        throttle.fail(key)
        raise HTTPException(403, "Нужен код AUDIT_SETUP_TOKEN: первый администратор создаётся не с этого компьютера")
    pw = _hash(body.password)
    with session_scope() as db:
        if db.scalar(select(func.count()).select_from(User)):
            raise HTTPException(409, "Администратор уже создан")
        u = User(login=body.login.strip().lower(), name=body.name, role="admin", password_hash=pw)
        db.add(u)
        db.flush()
        _cookie(response, security.create_session(db, u))
        out = _user(u)
    act(out["login"], "setup")
    return out


@router.post("/login", dependencies=[Depends(here)])
def login(body: Credentials, request: Request, response: Response) -> dict:
    keys = (f"login:{body.login.strip().lower()}", f"ip:{_visitor(request)}")
    if any(throttle.blocked(k) for k in keys):
        raise HTTPException(429, "Слишком много попыток входа. Подождите 10 минут")
    with session_scope() as db:
        u = security.authenticate(db, body.login, body.password)
        if u:
            _cookie(response, security.create_session(db, u))
            out = _user(u)
    if not u:
        for k in keys:
            throttle.fail(k)
        raise HTTPException(401, "Неверный логин или пароль")
    throttle.reset(keys[0])
    act(out["login"], "login")
    return out


@router.post("/pair")
def pair(body: Pair, request: Request, response: Response) -> dict:
    """A telephone signs in with the code shown on the computer and stays signed in for a month."""
    key = f"pair:{_visitor(request)}"
    if throttle.blocked(key):
        raise HTTPException(429, "Слишком много попыток входа. Подождите 10 минут")
    uid = request.app.state.codes.use(body.code)
    with session_scope() as db:
        u = db.get(User, uid) if uid else None
        if u and u.active:
            _cookie(response, security.create_session(db, u, phone.DAYS * 24), phone.DAYS * 24)
            out = _user(u)
    if not u or not u.active:
        throttle.fail(key)
        raise HTTPException(401, "Код не подходит или устарел. Получите новый на компьютере: «На телефоне»")
    act(out["login"], "phone.login")
    emit("phone.login", "Телефон подключён", level="success", store=False)
    return out


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    with session_scope() as db:
        security.drop_session(db, request.cookies.get(security.COOKIE))
    response.delete_cookie(security.COOKIE, path="/")
    return {"ok": True}


@router.post("/password", dependencies=[Depends(here)])
def password(body: NewPassword, u: Viewer, response: Response) -> dict:
    pw = _hash(body.new)
    with session_scope() as db:
        x = db.get(User, u.id)
        if not security.verify_password(body.old, x.password_hash):
            raise HTTPException(403, "Текущий пароль неверен")
        x.password_hash = pw
        db.execute(delete(LoginSession).where(LoginSession.user_id == u.id))
        db.flush()
        _cookie(response, security.create_session(db, x))
    act(u, "password")
    return {"ok": True}


# ---------- users ----------
@router.get("/users")
def users(_: Admin) -> list[dict]:
    with session_scope() as db:
        m: dict[int, list[int]] = {}
        for x in db.scalars(select(Membership)):
            m.setdefault(x.user_id, []).append(x.business_id)
        return [{**_user(u), "businesses": m.get(u.id, [])} for u in db.scalars(select(User).order_by(User.id))]


@router.post("/users", dependencies=[Depends(here)])
def add_user(body: NewUser, u: Admin) -> dict:
    pw, name = _hash(body.password), body.login.strip().lower()
    with session_scope() as db:
        if db.scalar(select(User.id).where(User.login == name)):
            raise HTTPException(409, "Такой логин уже есть")
        x = User(login=name, name=body.name, role=body.role, password_hash=pw)
        db.add(x)
        db.flush()
        db.add_all([Membership(user_id=x.id, business_id=b) for b in set(body.businesses)])
        out = _user(x)
    act(u, "user.add", login=name, role=body.role)
    return out


@router.patch("/users/{user_id}", dependencies=[Depends(here)])
def edit_user(user_id: int, body: UserPatch, u: Admin) -> dict:
    pw = _hash(body.password) if body.password else None
    with session_scope() as db:
        x = db.get(User, user_id)
        if not x:
            raise HTTPException(404, "Не найдено")
        if x.id == u.id and (body.active is False or body.role not in (None, "admin")):
            raise HTTPException(409, "Нельзя отключить себя или снять с себя права администратора")
        for f in ("name", "role", "active"):
            if (v := getattr(body, f)) is not None:
                setattr(x, f, v)
        if pw:
            x.password_hash = pw
        if pw or body.active is False:
            db.execute(delete(LoginSession).where(LoginSession.user_id == x.id))
        if body.businesses is not None:
            db.execute(delete(Membership).where(Membership.user_id == x.id))
            db.add_all([Membership(user_id=x.id, business_id=b) for b in set(body.businesses)])
        out = _user(x)
    act(u, "user.edit", login=out["login"], fields=sorted(body.model_dump(exclude_none=True)))
    return out


@router.get("/actions")
def actions(_: Admin, before: int | None = None, limit: int = 100) -> list[dict]:
    with session_scope() as db:
        q = select(ActionLog).order_by(ActionLog.id.desc()).limit(min(limit, 500))
        if before:
            q = q.where(ActionLog.id < before)
        return [{"id": a.id, "at": a.at, "user": a.user, "action": a.action, "business_id": a.business_id, "details": a.details} for a in db.scalars(q)]


@router.get("/backups")
def backups(_: Admin) -> dict:
    s = get_settings()
    return {"items": backup.listing(), "every_hours": s.backup_hours, "keep": s.backup_keep, "folder": str(s.backups_dir)}


@router.post("/backups")
def make_backup(u: Admin) -> dict:
    r = backup.create()
    act(u, "backup", name=r["name"])
    return r
