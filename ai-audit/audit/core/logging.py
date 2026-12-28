"""Structured JSON logging. Anything that looks like a credential is masked."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRETS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]+"), "sk-ant-***"),
    (re.compile(r"(?i)((?:x-)?api[_-]?key|secret|token|password|pass|authorization|key)(\"?\s*[:=]\s*\"?)([^\s\"',&]+)"),
     r"\1\2***"),
    (re.compile(r"(?i)(basic|bearer)\s+[A-Za-z0-9+/=._\-]{8,}"), r"\1 ***"),
]


def redact(text: str) -> str:
    for rx, sub in _SECRETS:
        text = rx.sub(sub, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"ts": datetime.now(timezone.utc).isoformat(), "level": record.levelname, "logger": record.name,
                   "msg": redact(record.getMessage())}
        ctx = getattr(record, "ctx", None)
        if ctx:
            payload["ctx"] = json.loads(redact(json.dumps(ctx, default=str)))
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(log_dir: Path, level: str = "INFO") -> None:
    root = logging.getLogger("audit")
    if root.handlers:
        return
    root.setLevel(level)
    root.propagate = False
    fh = RotatingFileHandler(log_dir / "audit.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    ch = logging.StreamHandler()
    for h in (fh, ch):
        h.setFormatter(JsonFormatter())
        root.addHandler(h)
    for noisy in ("httpx", "httpx2", "httpcore", "anthropic", "pdfminer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"audit.{name}")
