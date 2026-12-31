"""Exchange folder: exports, scans and photographs are taken from it by themselves.

For clients whose system gives no API: a scheduled export of 1C, a scanner, a cloud
folder on this computer. Files are only read, never moved, changed or deleted.
"""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator, Iterator
from datetime import date
from pathlib import Path
from typing import Any

from audit.connectors.base import Connector, Pull
from audit.connectors.transport import ConnectorError
from audit.core.config import get_settings
from audit.documents.storage import EXTENSIONS

LIMIT, DEPTH = 5000, 6
QUIET = 5  # seconds without changes: a file that is still being written is taken next time
PAUSE = 2  # seconds between two looks at the size of a new file


def check_folder(path: str) -> Path:
    """A folder that may be read. When others can reach the server, only the place chosen by its owner."""
    s, p = get_settings(), Path(path.strip()).expanduser()
    if not p.is_absolute():
        raise ConnectorError("Укажите полный путь к папке, например C:\\Обмен или /home/user/exchange")
    p = Path(os.path.realpath(p))
    if s.exchange_dir or not s.local:
        root = Path(os.path.realpath(s.exchange_dir)) if s.exchange_dir else None
        if root is None:
            raise ConnectorError("Сервер открыт для сети: задайте AUDIT_EXCHANGE_DIR, папка обмена должна быть внутри неё")
        if p != root and root not in p.parents:
            raise ConnectorError(f"Папка должна быть внутри {root}")
    data = Path(os.path.realpath(s.data_dir))
    if p == data or data in p.parents or p in data.parents:
        raise ConnectorError("Это папка самой программы. Выберите отдельную папку для обмена")
    if not p.is_dir():
        raise ConnectorError(f"Папка не найдена: {p}")
    return p


def files(root: Path) -> Iterator[tuple[str, Path, os.stat_result]]:
    """(name inside the folder, path, stat) of files that can be read as documents."""
    n = 0
    for base, dirs, names in os.walk(root):  # links to other places are not followed
        depth = len(Path(base).relative_to(root).parts)
        dirs[:] = sorted(d for d in dirs if not d.startswith((".", "$", "~"))) if depth < DEPTH else []
        for name in sorted(names):
            p = Path(base) / name
            if name.startswith((".", "~", "$")) or p.suffix.lower().lstrip(".") not in EXTENSIONS or p.is_symlink():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            n += 1
            if n > LIMIT:
                raise ConnectorError(f"В папке больше {LIMIT} файлов. Уберите старые в архив")
            yield p.relative_to(root).as_posix(), p, st


def ready(st: os.stat_result) -> bool:
    return st.st_size > 0 and time.time() - st.st_mtime >= QUIET


class Folder(Connector):
    system = "folder"
    datasets = {"files": "Файлы папки"}

    def __init__(self, base_url: str, login: str, password: str, config: dict[str, Any], transport: Any = None) -> None:
        self.root = check_folder(base_url)

    async def test(self) -> str:
        n = sum(1 for _ in files(self.root))
        return f"Папка доступна. Подходящих файлов: {n}"

    async def pull(self, dataset: str, start: date, end: date) -> AsyncIterator[Pull]:
        """Files are ordinary documents and go the way of uploads, see `ConnectorService`."""
        return
        yield  # pragma: no cover
