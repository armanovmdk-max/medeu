"""Import of a backup made by the existing `banya-audit` page of this repository.

The backup file itself is the original. Statuses, notes, the text "as written" and
the history of edits are kept.
"""

from __future__ import annotations

import base64
import io
import json
from datetime import datetime, timezone
from typing import Any

from audit.db.models import Document, Page, Record, RecordChange
from audit.db.session import session_scope
from audit.documents import storage
from audit.documents.service import register_saved
from audit.engine import taxonomy as tx
from audit.engine.values import parse_date, parse_number

KIND = {"income": "sale", "expense": "expense", "visits": "visits", "total": "total", "note": "note"}
INCOME = {"rent": "rent_in"}
SCOPE = {"income": "sale", "expense": "expense", "visits": "visits", "day": "sale", "week": "sale", "month": "sale"}


def parse(data: bytes) -> dict[str, Any]:
    try:
        j = json.loads(data)
    except ValueError as e:
        raise storage.UploadRejected("Файл не читается как JSON") from e
    if not isinstance(j, dict) or j.get("app") != "banya-audit" or not isinstance(j.get("pages"), list):
        raise storage.UploadRejected("Это не резервная копия «Аудит бани»")
    return j


def record(e: dict[str, Any], n: int) -> dict[str, Any]:
    kind = KIND.get(e.get("kind"), "note")
    cat = e.get("category")
    if kind == "sale":
        cat = INCOME.get(cat, cat) if INCOME.get(cat, cat) in tx.INCOME_CATEGORIES else "unclassified_in"
    elif kind == "expense":
        cat = cat if cat in tx.EXPENSE_CATEGORIES else "unclassified_out"
    else:
        cat = None
    d, amount = parse_date(e.get("date")), parse_number(e.get("amount"))
    status = e.get("status") if e.get("status") in tx.RECORD_STATUSES else "review"
    guests = e.get("visitors")
    return {"row": n, "kind": kind, "category": cat, "date": d, "date_raw": str(e.get("dateRaw") or "")[:80], "amount": amount, "amount_raw": str(e.get("amountRaw") or "")[:80],
            "guests": int(guests) if isinstance(guests, (int, float)) else None, "total_scope": SCOPE.get(e.get("totalScope"), "sale") if kind == "total" else None, "text": str(e.get("text") or ""),
            "uncertain": str(e.get("uncertain") or ""), "confidence": e.get("confidence") if isinstance(e.get("confidence"), (int, float)) else None,
            "flags": [f for f in e.get("flags") or [] if f in tx.FLAGS], "status": status, "manual": bool(e.get("manual"))}


def load(business_id: int, data: bytes, name: str, user: str) -> int:
    j = parse(data)
    doc_id = register_saved(business_id, storage.save_bytes(data, "json"), name, user=user, source="paper", doc_type="journal", meta={"imported_from": "banya-audit", "exported_at": j.get("exportedAt")})
    with session_scope() as db:
        doc = db.get(Document, doc_id)
        for n, p in enumerate(j["pages"], 1):
            page = Page(document_id=doc_id, number=n, label=str(p.get("fileName") or ("Ручной ввод" if p.get("kind") == "manual" else f"Страница {n}"))[:200], status="done")
            page.image = _image(p.get("imageData"), doc.sha256, n)
            db.add(page)
            db.flush()
            for i, e in enumerate(p.get("entries") or [], 1):
                r = Record(business_id=business_id, document_id=doc_id, page_id=page.id, source="paper", **record(e, i))
                db.add(r)
                db.flush()
                for h in e.get("history") or []:
                    at = h.get("at")
                    db.add(RecordChange(record_id=r.id, field=str(h.get("field") or "")[:40], old=_s(h.get("from")), new=_s(h.get("to")), user="banya-audit",
                                        at=datetime.fromtimestamp(at / 1000, timezone.utc) if isinstance(at, (int, float)) else datetime.now(timezone.utc)))
    return doc_id


def _s(v: Any) -> str | None:
    return None if v is None else str(v)


def _image(src: Any, sha: str, n: int) -> str | None:
    if not isinstance(src, str) or not src.startswith("data:image/"):
        return None
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1])))).convert("RGB")
    except (ValueError, IndexError, UnidentifiedImageError, OSError):
        return None
    out = f"{sha[:24]}-b{n}.jpg"
    im.thumbnail((2400, 2400))
    im.save(storage.derived_path(out), quality=88)
    return out
