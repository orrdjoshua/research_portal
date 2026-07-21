from __future__ import annotations

from typing import Any, Dict

from ..models.document import Document


def _fmt_date(dt: Any) -> str:
    """
    Format a datetime as MM-DD-YY for display in the DB grid.
    Returns empty string if dt is falsy or not a datetime-like object.
    """
    if not dt:
        return ""
    try:
        return dt.strftime("%m-%d-%y")
    except Exception:
        return ""


def _conversion_summary(meta: Dict[str, Any] | None) -> str:
    """
    Build a short human-readable conversion summary from Document.meta_json.
    Example: 'pdf (pdfplumber, 3 pages)' or 'html (markdownify)'.
    """
    meta = meta or {}
    conv = meta.get("conversion") or {}
    source = (conv.get("source") or "").strip()
    strategy = (conv.get("strategy") or "").strip()
    page_count = conv.get("page_count")
    original_ext = (conv.get("original_ext") or "").strip()
    converted_ext = (conv.get("converted_ext") or "").strip()

    parts: list[str] = []
    if source:
        parts.append(source)
    if strategy:
        parts.append(f"({strategy}" + (f", {page_count} pages)" if isinstance(page_count, int) else ")"))
    elif isinstance(page_count, int):
        parts.append(f"({page_count} pages)")

    if not parts and (original_ext or converted_ext):
        if original_ext and converted_ext:
            parts.append(f"{original_ext} \u2192 {converted_ext}")
        elif original_ext:
            parts.append(original_ext)
        elif converted_ext:
            parts.append(converted_ext)

    return " ".join(parts)


def _notes_from_meta(meta: Dict[str, Any] | None) -> str:
    """
    Extract notes from meta_json.provenance.notes if present.
    """
    meta = meta or {}
    prov = meta.get("provenance") or {}
    notes = prov.get("notes")
    return notes or ""


def document_to_grid_row(doc: Document) -> Dict[str, Any]:
    """
    Normalize a Document ORM row into the exact template-facing shape used by the DB grid.
    This keeps initial grid renders and OOB appended rows consistent.
    """
    meta = getattr(doc, "meta_json", None) or {}
    prov = meta.get("provenance") or {}
    save_name = prov.get("save_filename") or ""
    has_pages = bool((meta.get("pages") or {}).get("count"))

    return {
        "id": str(doc.id),
        "title": doc.title or "Untitled",
        "category": getattr(doc, "category", "") or "",
        "author": getattr(doc, "author", "") or "",
        "pub_date": getattr(doc, "pub_date", "") or "",
        "notes": _notes_from_meta(meta),
        "conversion": _conversion_summary(meta),
        "source": (doc.source_type or ""),
        "filename": save_name,
        "size_bytes": int(doc.size_bytes or 0),
        "created_at": _fmt_date(getattr(doc, "created_at", None)),
        "updated_at": _fmt_date(getattr(doc, "updated_at", None)),
        "has_pages": has_pages,
    }
