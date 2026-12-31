"""Passwords (scrypt), sessions (random token, only its hash is stored), roles."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from audit.core.config import get_settings
from audit.db.models import LoginSession, User, utcnow

ROLES = {"viewer": 0, "auditor": 1, "admin": 2}
COOKIE = "audit_session"
_N, _R, _P = 2 ** 14, 8, 1


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Пароль должен быть не короче 8 символов")
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=_N, r=_R, p=_P, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except ValueError:
        return False


_DUMMY = "scrypt$" + "00" * 16 + "$" + "00" * 32


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User, hours: int = 0) -> str:
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.expires_at < utcnow()))
    db.add(LoginSession(token_hash=_digest(token), user_id=user.id,
                        expires_at=utcnow() + timedelta(hours=hours or get_settings().session_hours)))
    db.flush()
    return token


def user_by_token(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = db.scalar(select(LoginSession).where(LoginSession.token_hash == _digest(token)))
    if not row or row.expires_at < utcnow():
        return None
    u = db.get(User, row.user_id)
    return u if u and u.active else None


def drop_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == _digest(token)))


def authenticate(db: Session, login: str, password: str) -> User | None:
    u = db.scalar(select(User).where(User.login == login.strip().lower()))
    ok = verify_password(password, u.password_hash if u else _DUMMY)  # same time for unknown logins
    return u if u and ok and u.active else None


class LoginThrottle:
    """At most `limit` failed logins per key in `window` seconds."""

    def __init__(self, limit: int = 8, window: int = 600):
        self.limit, self.window = limit, window
        self._fails: dict[str, deque[float]] = defaultdict(deque)

    def blocked(self, key: str) -> bool:
        q = self._fails[key]
        while q and q[0] < time.monotonic() - self.window:
            q.popleft()
        return len(q) >= self.limit

    def fail(self, key: str) -> None:
        self._fails[key].append(time.monotonic())

    def reset(self, key: str) -> None:
        self._fails.pop(key, None)
