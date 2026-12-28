"""Command line: server, users, DEMO, backups, live check of Claude."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from sqlalchemy import select

from audit.core import backup, security
from audit.core.config import get_settings
from audit.db import session
from audit.db.models import User


def _db() -> None:
    session.init_engine(get_settings().resolved_database_url)
    session.create_schema()


def serve(_: argparse.Namespace) -> int:
    import uvicorn

    s = get_settings()
    if s.host not in ("127.0.0.1", "localhost", "::1") and not s.cookie_secure:
        print("Внимание: сервер открыт для сети без HTTPS. Поставьте перед ним HTTPS-прокси и включите AUDIT_COOKIE_SECURE=true.")
    print(f"AI Audit Command Center: http://{s.host}:{s.port}")
    uvicorn.run("audit.api.app:create_app", factory=True, host=s.host, port=s.port, log_level="warning", access_log=False, timeout_graceful_shutdown=5, server_header=False, proxy_headers=False)
    return 0


def create_user(a: argparse.Namespace) -> int:
    _db()
    pw = getpass.getpass("Пароль (не короче 8 символов): ")
    try:
        h = security.hash_password(pw)
    except ValueError as e:
        print(e)
        return 1
    with session.session_scope() as db:
        u = db.scalar(select(User).where(User.login == a.login.lower()))
        if u:
            u.password_hash, u.active, u.role = h, True, a.role
        else:
            db.add(User(login=a.login.lower(), role=a.role, password_hash=h))
    print(f"Готово: {a.login.lower()} ({a.role})")
    return 0


def demo(_: argparse.Namespace) -> int:
    from audit import demo as d
    from audit.api.deps import Services

    _db()

    async def go() -> int:
        s = Services()
        await s.queue.start()
        b = await asyncio.to_thread(d.load, s.docs)
        await s.queue.idle(600)
        await s.queue.stop()
        return b
    print(f"DEMO-предприятие создано, номер {asyncio.run(go())}")
    return 0


def do_backup(_: argparse.Namespace) -> int:
    _db()
    r = backup.create()
    print(f"Копия {r['name']}: оригиналов {r['originals']}. {r['note']}")
    return 0


def restore(a: argparse.Namespace) -> int:
    print("Остановите сервер перед восстановлением.")
    if not a.yes and input(f"Восстановить копию {a.name}? Текущая база сохранится рядом. (да/нет): ").strip().lower() != "да":
        return 1
    try:
        r = backup.restore(a.name)
    except FileNotFoundError as e:
        print(e)
        return 1
    print(f"Восстановлено: {r['database']}, оригиналов добавлено {r['originals_restored']}")
    return 0


def check_claude(_: argparse.Namespace) -> int:
    """One small paid request to the real Claude API with the configured key."""
    from audit.ai.client import ClaudeClient, ClaudeError, ClaudeUnavailable

    _db()

    async def go() -> dict:
        c = ClaudeClient()
        try:
            return await c.test()
        finally:
            await c.aclose()
    try:
        r = asyncio.run(go())
    except (ClaudeUnavailable, ClaudeError, RuntimeError) as e:
        print(f"Claude API не отвечает: {e}")
        return 1
    print(f"Claude API работает: {r['model']}, {r['ms']} мс, {r['cost_usd']:.5f} $")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m audit", description="AI Audit Command Center")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="запустить сервер").set_defaults(fn=serve)
    x = sub.add_parser("create-user", help="создать пользователя или сменить пароль")
    x.add_argument("login")
    x.add_argument("--role", choices=list(security.ROLES), default="admin")
    x.set_defaults(fn=create_user)
    sub.add_parser("demo", help="создать DEMO-предприятие").set_defaults(fn=demo)
    sub.add_parser("backup", help="создать резервную копию").set_defaults(fn=do_backup)
    x = sub.add_parser("restore", help="восстановить копию")
    x.add_argument("name")
    x.add_argument("--yes", action="store_true")
    x.set_defaults(fn=restore)
    sub.add_parser("check-claude", help="проверить реальное подключение к Claude API").set_defaults(fn=check_claude)
    a = p.parse_args(argv)
    for out in (sys.stdout, sys.stderr):  # an old Windows console must not stop the program
        if hasattr(out, "reconfigure"):
            out.reconfigure(errors="replace")
    return (a.fn if a.cmd else serve)(a)


if __name__ == "__main__":
    sys.exit(main())
