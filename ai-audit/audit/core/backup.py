"""Backups: a consistent copy of the database and an incremental copy of originals.

Secrets inside the database stay encrypted; the master key is not copied.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from audit.core.config import get_settings
from audit.core.logging import get_logger

log = get_logger("backup")
_NAME = re.compile(r"\d{8}-\d{6}")


def _db_path() -> Path | None:
    url = get_settings().resolved_database_url
    return Path(url.removeprefix("sqlite:///")) if url.startswith("sqlite") else None


def create() -> dict[str, Any]:
    s = get_settings()
    while (dest := s.backups_dir / (name := datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))).exists():
        time.sleep(0.2)
    dest.mkdir()
    src = _db_path()
    if src:
        with closing(sqlite3.connect(src)) as a, closing(sqlite3.connect(dest / "audit.db")) as b:
            a.backup(b)
    store = s.backups_dir / "originals"
    store.mkdir(exist_ok=True)
    files = [p for p in s.originals_dir.iterdir() if p.is_file() and not p.name.startswith(".")]
    for p in files:  # names are hashes: a file already copied never changes
        if not (store / p.name).exists():
            shutil.copy2(p, store / p.name)
    info = {"name": name, "database": bool(src), "originals": [p.name for p in files], "created_at": datetime.now(timezone.utc).isoformat(),
            "note": "Ключ data/master.key не входит в копию: без него пароли и API-ключ придётся ввести заново." if src else
            "В копии только оригиналы документов. Базу PostgreSQL копируйте средствами PostgreSQL (pg_dump)."}
    (dest / "manifest.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    prune()
    return {**info, "originals": len(files)}


def prune() -> None:
    names = sorted(p.name for p in get_settings().backups_dir.iterdir() if _NAME.fullmatch(p.name))
    for n in names[: -get_settings().backup_keep]:
        shutil.rmtree(get_settings().backups_dir / n)


def start_over() -> dict[str, Any]:
    """One fresh copy instead of all the old ones: what was deleted from the program must not stay in its copies."""
    s, r = get_settings(), create()
    for p in list(s.backups_dir.iterdir()):
        if _NAME.fullmatch(p.name) and p.name != r["name"]:
            shutil.rmtree(p)
    keep = set(json.loads((s.backups_dir / r["name"] / "manifest.json").read_text(encoding="utf-8"))["originals"])
    for p in list((s.backups_dir / "originals").iterdir()):
        if p.name not in keep:
            storage_free(p)
    if db := _db_path():
        for p in db.parent.glob(f"{db.name}.before-*"):
            p.unlink()
    return r


def storage_free(p: Path) -> None:
    """Originals are read-only, and Windows does not delete read-only files."""
    if p.exists():
        os.chmod(p, 0o600)
        p.unlink()


def listing() -> list[dict[str, Any]]:
    out = []
    for p in sorted(get_settings().backups_dir.iterdir(), reverse=True):
        if _NAME.fullmatch(p.name) and (p / "manifest.json").exists():
            m = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
            db = p / "audit.db"
            out.append({"name": p.name, "created_at": m["created_at"], "originals": len(m["originals"]), "size": db.stat().st_size if db.exists() else 0})
    return out


def restore(name: str) -> dict[str, Any]:
    """Only for the command line with the server stopped. The current database is kept next to the new one."""
    s = get_settings()
    src, db = s.backups_dir / name, _db_path()
    if not _NAME.fullmatch(name) or not (src / "audit.db").exists() or db is None:
        raise FileNotFoundError(f"Копия {name} не найдена")
    if db.exists():
        shutil.move(db, db.with_name(f"audit.db.before-{name}"))
    for extra in ("-wal", "-shm"):
        Path(str(db) + extra).unlink(missing_ok=True)
    shutil.copy2(src / "audit.db", db)
    n = 0
    for f in json.loads((src / "manifest.json").read_text(encoding="utf-8"))["originals"]:
        if not (s.originals_dir / f).exists() and (s.backups_dir / "originals" / f).exists():
            shutil.copy2(s.backups_dir / "originals" / f, s.originals_dir / f)
            n += 1
    return {"database": str(db), "originals_restored": n}
