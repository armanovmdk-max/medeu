"""Structured JSON logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from astra.core.clock import utc_now

_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|token|password|authorization)(\"?\s*[:=]\s*\"?)([^\s\"',&]+)"),
    re.compile(r"(?i)(apca-api-(?:key-id|secret-key)\"?\s*[:=]\s*\"?)([^\s\"',&]+)"),
]


def redact(text: str) -> str:
    """Mask anything that looks like a credential."""
    text = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _SECRET_PATTERNS[1].sub(lambda m: f"{m.group(1)}***", text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": utc_now().isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        extra = getattr(record, "ctx", None)
        if extra:
            payload["ctx"] = json.loads(redact(json.dumps(extra, default=str)))
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


_configured = False


def setup_logging(log_dir: Path, level: str = "INFO") -> None:
    global _configured
    if _configured:
        return
    root = logging.getLogger("astra")
    root.setLevel(level)
    root.propagate = False

    file_handler = RotatingFileHandler(
        log_dir / "astra.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(JsonFormatter())
    console = logging.StreamHandler()
    console.setFormatter(JsonFormatter())
    root.addHandler(file_handler)
    root.addHandler(console)
    # httpx logs full URLs at INFO; FRED requires its key in the query string.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"astra.{name}")
