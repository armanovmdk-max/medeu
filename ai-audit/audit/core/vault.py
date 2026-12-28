"""Encrypted secrets on the server (Claude API key, 1C and iiko passwords).

The master key comes from AUDIT_SECRET_KEY or from data/master.key, which is
generated with 0600 permissions and is never put into backups. Secrets are
write-only from the browser's point of view: the API returns a fingerprint.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select

from audit.core.config import Settings, get_settings
from audit.db.models import Secret, utcnow
from audit.db.session import session_scope

CLAUDE_KEY = "anthropic_api_key"


class VaultError(RuntimeError):
    pass


def _fernet(s: Settings) -> Fernet:
    if s.secret_key and s.secret_key.get_secret_value():
        raw = s.secret_key.get_secret_value().encode()
    else:
        path = s.data_dir / "master.key"
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        raw = path.read_bytes().strip()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))


def put(name: str, value: str) -> None:
    token = _fernet(get_settings()).encrypt(value.encode()).decode()
    with session_scope() as db:
        row = db.get(Secret, name)
        if row:
            row.value, row.updated_at = token, utcnow()
        else:
            db.add(Secret(name=name, value=token))


def get(name: str) -> str | None:
    with session_scope() as db:
        token = db.scalar(select(Secret.value).where(Secret.name == name))
    if token is None:
        return None
    try:
        return _fernet(get_settings()).decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise VaultError("Секрет не расшифровывается: изменился AUDIT_SECRET_KEY или data/master.key. "
                         "Введите ключ заново.") from e


def delete(name: str) -> None:
    with session_scope() as db:
        row = db.get(Secret, name)
        if row:
            db.delete(row)


def fingerprint(value: str) -> str:
    """Lets the owner tell keys apart without seeing any part of them."""
    return hashlib.sha256(value.encode()).hexdigest()[:8]


def claude_key() -> tuple[str | None, str | None]:
    """(key, source). The environment wins over the value saved in the UI."""
    s = get_settings()
    if s.anthropic_api_key and s.anthropic_api_key.get_secret_value():
        return s.anthropic_api_key.get_secret_value(), "env"
    v = get(CLAUDE_KEY)
    return (v, "vault") if v else (None, None)
