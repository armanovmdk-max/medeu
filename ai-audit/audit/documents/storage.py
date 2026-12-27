"""Original files: stored once under their SHA-256, read-only, never modified."""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path
from typing import BinaryIO

from audit.core.config import get_settings

EXTENSIONS = {"jpg": "jpg", "jpeg": "jpg", "png": "png", "webp": "webp", "heic": "heic", "heif": "heic", "pdf": "pdf",
              "xlsx": "xlsx", "xlsm": "xlsx", "xls": "xls", "csv": "csv", "tsv": "csv", "txt": "csv", "docx": "docx"}
IMAGES = {"jpg", "png", "webp", "heic"}
MEDIA = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "heic": "image/heic", "pdf": "application/pdf",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xls": "application/vnd.ms-excel",
         "csv": "text/csv", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "json": "application/json", "xml": "application/xml"}


class UploadRejected(ValueError):
    pass


def _sniff(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"heif", b"msf1", b"hevc"):
        return "heic"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"
    return None


def detect_format(name: str, head: bytes) -> str:
    ext = EXTENSIONS.get(Path(name).suffix.lower().lstrip("."))
    kind = _sniff(head)
    if kind in IMAGES or kind == "pdf":
        return kind  # content wins over the extension
    if ext is None:
        raise UploadRejected(f"Формат файла «{name}» не поддерживается")
    if kind == "zip" and ext in ("xlsx", "docx"):
        return ext
    if kind == "zip" and ext == "xls":
        return "xlsx"
    if ext == "xls" and kind == "xls":
        return ext
    if ext == "csv" and kind is None and b"\x00\x00\x00" not in head:
        return ext
    if ext == "xls" and kind is None:
        return ext  # HTML saved as .xls: the reader explains what to do
    raise UploadRejected(f"Содержимое файла «{name}» не соответствует его расширению")


def save_stream(src: BinaryIO, name: str) -> dict:
    """Write in chunks, hash on the way, enforce the size limit."""
    s = get_settings()
    limit = s.max_upload_mb * 1024 * 1024
    tmp = s.originals_dir / f".upload-{secrets.token_hex(8)}"
    h, size, head = hashlib.sha256(), 0, b""
    try:
        with open(tmp, "wb") as f:
            while chunk := src.read(1024 * 1024):
                if not head:
                    head = chunk[:512]
                size += len(chunk)
                if size > limit:
                    raise UploadRejected(f"Файл «{name}» больше {s.max_upload_mb} МБ")
                h.update(chunk)
                f.write(chunk)
        if size == 0:
            raise UploadRejected(f"Файл «{name}» пуст")
        fmt = detect_format(name, head)
        digest = h.hexdigest()
        stored = f"{digest}.{fmt}"
        dest = s.originals_dir / stored
        if not dest.exists():
            os.replace(tmp, dest)
            os.chmod(dest, 0o444)
        return {"sha256": digest, "size": size, "fmt": fmt, "stored_as": stored}
    finally:
        tmp.unlink(missing_ok=True)


def save_bytes(data: bytes, ext: str) -> dict:
    """Answers of external systems are kept like any other original."""
    s = get_settings()
    digest = hashlib.sha256(data).hexdigest()
    dest = s.originals_dir / f"{digest}.{ext}"
    if not dest.exists():
        dest.write_bytes(data)
        os.chmod(dest, 0o444)
    return {"sha256": digest, "size": len(data), "fmt": ext, "stored_as": dest.name}


def original_path(stored_as: str) -> Path:
    p = (get_settings().originals_dir / stored_as).resolve()
    if p.parent != get_settings().originals_dir.resolve():
        raise ValueError("bad path")
    return p


def derived_path(name: str) -> Path:
    p = (get_settings().derived_dir / name).resolve()
    if p.parent != get_settings().derived_dir.resolve():
        raise ValueError("bad path")
    return p


def verify(stored_as: str, sha256: str) -> bool:
    p = original_path(stored_as)
    if not p.exists():
        return False
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest() == sha256
