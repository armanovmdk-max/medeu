"""Photos: a normalised copy for viewing and crops for recognition. The original stays as uploaded."""

from __future__ import annotations

import io
from pathlib import Path

import pillow_heif
from PIL import Image, ImageOps, UnidentifiedImageError

from audit.documents.parsers import UnreadableDocument

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 120_000_000
VIEW_EDGE = 2400


def normalise(src: Path, dest: Path, rotation: int = 0) -> dict:
    try:
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            if rotation % 360:
                im = im.rotate(-rotation, expand=True)
            im.thumbnail((VIEW_EDGE, VIEW_EDGE), Image.Resampling.LANCZOS)
            im.save(dest, "JPEG", quality=90)
            return {"width": im.width, "height": im.height, "dhash": dhash(im)}
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise UnreadableDocument("Изображение повреждено или слишком большое") from e


def dhash(im: Image.Image) -> str:
    g = im.convert("L").resize((17, 16), Image.Resampling.LANCZOS)
    px = list(g.tobytes())
    bits = 0
    for y in range(16):
        for x in range(16):
            bits = (bits << 1) | (px[y * 17 + x] > px[y * 17 + x + 1])
    return f"{bits:064x}"


def hash_distance(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def crops(path: Path) -> list[bytes]:
    """The whole page plus two enlarged overlapping halves: small handwriting stays readable."""
    def enc(im: Image.Image, edge: int) -> bytes:
        im = im.copy()
        im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
        return buf.getvalue()

    with Image.open(path) as im:
        im.load()
        w, h = im.size
        out = [enc(im, 1568)]
        if max(w, h) > 1200:
            if h >= w:
                parts = [(0, 0, w, int(h * .58)), (0, int(h * .42), w, h)]
            else:
                parts = [(0, 0, int(w * .58), h), (int(w * .42), 0, w, h)]
            out += [enc(im.crop(p), 1920) for p in parts]
        return out
