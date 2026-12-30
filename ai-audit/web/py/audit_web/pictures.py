"""Photos and PDF pages. The browser decodes and draws them; the originals stay as uploaded."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from types import ModuleType
from typing import Any

from audit_web.bridge import Bridge, PageError

VIEW_EDGE = 2400
bridge: Bridge = None  # type: ignore[assignment]  # set by Host
DEMO = Path(__file__).parent / "demo"


def _bad(e: PageError) -> Exception:
    from audit.documents.parsers import UnreadableDocument

    return UnreadableDocument("Браузер не смог открыть изображение. Если это HEIC с iPhone, сохраните фото как JPEG" if e.code == "decode" else str(e))


async def normalise(src: Path, dest: Path, rotation: int = 0) -> dict:
    try:
        r = await bridge.ask("picture", data=Path(src).read_bytes(), rotation=rotation % 360, edge=VIEW_EDGE)
    except PageError as e:
        raise _bad(e) from e
    Path(dest).write_bytes(bytes(r["jpeg"]))
    return {"width": r["width"], "height": r["height"], "dhash": dhash(bytes(r["small"]))}


def dhash(px: bytes) -> str:
    """The same fingerprint as in the installed program: 17 × 16 grey points, neighbours compared."""
    bits = 0
    for y in range(16):
        for x in range(16):
            bits = (bits << 1) | (px[y * 17 + x] > px[y * 17 + x + 1])
    return f"{bits:064x}"


def hash_distance(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


async def crops(path: Path) -> list[bytes]:
    try:
        return [bytes(x) for x in await bridge.ask("crops", data=Path(path).read_bytes())]
    except PageError as e:
        raise _bad(e) from e


def module() -> ModuleType:
    m = ModuleType("audit.documents.images")
    m.__dict__.update(normalise=normalise, crops=crops, dhash=dhash, hash_distance=hash_distance, VIEW_EDGE=VIEW_EDGE)
    return m


async def render_pdf_page(path: Path, number: int, out: Path) -> None:
    await bridge.need("pdf")
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        bm = pdf[number - 1].render(scale=200 / 72, rev_byteorder=True, prefer_bgrx=True)
        size, stride, raw = (bm.width, bm.height), bm.stride, bytes(bm.buffer)
    finally:
        pdf.close()
    w, h = size
    if stride != w * 4:
        raw = b"".join(raw[y * stride:y * stride + w * 4] for y in range(h))
    out.write_bytes(await bridge.ask("jpeg", rgba=raw, width=w, height=h))


def demo_page(number: int, _lines: list) -> bytes:
    """Drawn by the installed program when this edition was built: the DEMO dates never change."""
    return (DEMO / f"page-{number}.jpg").read_bytes()


def banya_image(src: Any, sha: str, n: int) -> str | None:
    from audit.documents import storage

    if not isinstance(src, str) or not src.startswith("data:image/"):
        return None
    try:
        data = base64.b64decode(src.split(",", 1)[1], validate=True)
    except (ValueError, IndexError):
        return None
    if not data.startswith((b"\xff\xd8\xff", b"\x89PNG", b"RIFF")):
        return None
    out = f"{sha[:24]}-b{n}-{hashlib.sha256(data).hexdigest()[:8]}.jpg"
    storage.derived_path(out).write_bytes(data)
    return out
