"""One data folder, one running program: two servers would run the same job twice."""

from __future__ import annotations

import errno
import os
import time
from typing import BinaryIO

from audit.core.config import get_settings


def acquire(wait: float = 0) -> BinaryIO | None:
    """Lock the data folder. None: another program holds it. The system releases the lock when the process ends."""
    f = (get_settings().data_dir / "server.lock").open("a+b")
    end = time.monotonic() + wait
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                break  # a network folder without locks must not stop the program
            if time.monotonic() >= end:
                f.close()
                return None
            time.sleep(0.2)
        else:
            break
    set_address("")
    return f


def set_address(url: str) -> None:
    (get_settings().data_dir / "server.url").write_text(url, encoding="utf-8")


def address() -> str:
    try:
        return (get_settings().data_dir / "server.url").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
