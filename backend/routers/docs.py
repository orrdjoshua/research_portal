from __future__ import annotations

import json
import logging
from html import escape as _escape
from pathlib import Path
from typing import Any, Dict
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from ..db import get_session
from ..models.document import Document

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # chung_mung/
logger = logging.getLogger("docs")

router = APIRouter(prefix="/docs")


def _render_doc_row(doc: Document) -> str:
    title = getattr(doc, "title", "") or "Untitled"
    mime = getattr(doc, "mime_type", "") or ""
    size = int(getattr(doc, "size_bytes", 0) or 0)
    checksum = getattr(doc, "checksum_sha256", "") or ""
    return (
        f'<div class="doc-row" data-doc-id="{doc.id}">'
        f'<span class="title">{title}</span>'
        f' <span class="meta">{mime}</span>'
        f' <span class="bytes">{size} B</span>'
        f' <code class="checksum">{checksum[:12]}…</code>'
        f"</div>"
    )


@router.get("/list", response_class=HTMLResponse)
def list_recent(db: Session = Depends(get_session), limit: int = 20) -> HTMLResponse:
    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()
    if not rows:
        return HTMLResponse('<div class="docs-empty note">No documents yet</div>')
    items = "".join(_render_doc_row(d) for d in rows)
    return HTMLResponse(f'<div id="docs-table">{items}</div>')


def _fmt_date(dt) -> str:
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

    # If we have ext info but no source/strategy, fall back to 'ext -> ext'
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


@router.get("/grid", response_class=HTMLResponse)
def grid(
    db: Session = Depends(get_session),
    limit: int = 50,
    sort_by: str = "title",
    sort_dir: str = "asc",
) -> HTMLResponse:
    from ..services.templating import render_to_string  # local import

    # Resolve sort (default: title asc)
    sort_by = (sort_by or "title").lower()
    sort_dir = (sort_dir or "asc").lower()
    by_map = {
        "title": Document.title,
        "created_at": Document.created_at,
        "category": Document.category,
    }
    col = by_map.get(sort_by, Document.title)
    order = col.desc() if sort_dir == "desc" else col.asc()

    rows = db.execute(select(Document).order_by(order).limit(limit)).scalars().all()
    if not rows:
        return HTMLResponse('<div class="docs-empty note">No documents yet</div>')

    rows_data = []
    for d in rows:
        meta = getattr(d, "meta_json", None) or {}
        prov = meta.get("provenance") or {}
        save_name = prov.get("save_filename") or ""
        has_pages = bool((meta.get("pages") or {}).get("count"))

        rows_data.append({
            "id": str(d.id),
            "title": d.title or "Untitled",
            "category": getattr(d, "category", "") or "",
            "author": getattr(d, "author", "") or "",
            "pub_date": getattr(d, "pub_date", "") or "",
            "notes": _notes_from_meta(meta),
            "conversion": _conversion_summary(meta),
            "source": (d.source_type or ""),
            "filename": save_name,
            "size_bytes": int(d.size_bytes or 0),
            "created_at": _fmt_date(getattr(d, "created_at", None)),
            "updated_at": _fmt_date(getattr(d, "updated_at", None)),
            "has_pages": has_pages,
        })

    html = render_to_string("partials/docs/grid.html", {"rows": rows_data, "sort": {"by": sort_by, "dir": sort_dir}})
    return HTMLResponse(html)


@router.get("/list.json")
def list_recent_json(db: Session = Depends(get_session), limit: int = 50):
    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()

    items = []
    for d in rows:
        meta = getattr(d, "meta_json", None) or {}
        prov = meta.get("provenance") or {}
        conv = meta.get("conversion") or {}
        notes = prov.get("notes")

        items.append({
            "id": str(d.id),
            "title": d.title,
            "status": d.status,
            "source_type": d.source_type,
            "source_url": d.source_url,
            "mime_type": d.mime_type,
            "size_bytes": int(d.size_bytes or 0),
            "checksum_sha256_short": (d.checksum_sha256[:12] + "…") if d.checksum_sha256 else None,
            "created_at": getattr(d, "created_at", None).isoformat() if getattr(d, "created_at", None) else None,
            "updated_at": getattr(d, "updated_at", None).isoformat() if getattr(d, "updated_at", None) else None,
            "author": getattr(d, "author", None),
            "category": getattr(d, "category", None),
            "pub_date": getattr(d, "pub_date", None),
            "content_present": bool(getattr(d, "content_md", None)),
            "meta_json": meta,
            "notes": notes,
            "conversion": {
                "source": conv.get("source"),
                "strategy": conv.get("strategy"),
                "page_count": conv.get("page_count"),
                "original_ext": conv.get("original_ext"),
                "converted_ext": conv.get("converted_ext"),
            },
        })

    return {
        "meta": {
            "count": len(items),
            "total_count": len(items),
            "sort": {"by": "created_at", "dir": "desc"},
            "filters": {"q": None, "source_type": None, "mime": None, "status": None}
        },
        "items": items
    }


@router.get("/preview", response_class=HTMLResponse)
def preview_document(
    id: str,
    mode: str = "chars",           # "page" | "chars"
    page: int = 1,                 # used when mode="page"
    per_chars: int = 4000,         # used when mode="chars"
    db: Session = Depends(get_session),
) -> HTMLResponse:
    from ..services.templating import render_to_string

    try:
        doc_id = UUID(id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid id")

    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    title = doc.title or "Untitled"
    meta_str = f"{(doc.mime_type or '')} · {int(doc.size_bytes or 0)} B"

    text = doc.content_md or ""

    # Defaults for nav to satisfy StrictUndefined
    total_pages = 0
    page_norm = 1
    prev_page = 1
    next_page = 1
    disabled_prev = True
    disabled_next = True
    mode_used = mode if mode in {"page", "chars"} else "chars"
    snippet = ""

    if mode_used == "page":
        pages = (getattr(doc, "meta_json", None) or {}).get("pages") or {}
        ranges = pages.get("ranges") or []
        total_pages = int(pages.get("count") or len(ranges) or 0)

        if total_pages >= 1 and ranges:
            page_norm = max(1, min(int(page), total_pages))
            rng = ranges[page_norm - 1]
            try:
                start = int(rng.get("start", 0))
                end = int(rng.get("end", 0))
            except Exception:
                start, end = 0, min(len(text), per_chars)
            snippet = text[start:end]
            prev_page = max(1, page_norm - 1)
            next_page = min(total_pages, page_norm + 1)
            disabled_prev = page_norm <= 1
            disabled_next = page_norm >= total_pages

            logger.info("preview.page.load %s", json.dumps({
                "id": str(doc.id),
                "page": page_norm,
                "total": total_pages,
                "mode": "page"
            }))
        else:
            # Fallback to chars mode if pages index is missing
            mode_used = "chars"
            snippet = text[: max(0, int(per_chars))]
    else:
        snippet = text[: max(0, int(per_chars))]

    html = render_to_string("partials/docs/preview.html", {
        "id": str(doc.id),
        "title": title,
        "meta": meta_str,
        "snippet": snippet,
        "mode": mode_used,
        "page": page_norm,
        "total_pages": total_pages,
        "prev_page": prev_page,
        "next_page": next_page,
        "disabled_prev": disabled_prev,
        "disabled_next": disabled_next,
    })
    return HTMLResponse(html)


@router.post("/update", response_class=HTMLResponse)
def update_document_field(
    id: str = Form(...),
    field: str = Form(...),
    value: str = Form(""),
    db: Session = Depends(get_session),
) -> HTMLResponse:
    """
    Inline cell edit: updates a single Document field.
    Allowed fields: title, author, category, pub_date, notes.
    Returns:
      - OOB cell content update for #doc-{id}-{field}
      - OOB toast message
    """
    allowed = {"title", "author", "category", "pub_date", "notes"}
    if field not in allowed:
        raise HTTPException(status_code=400, detail="Field not editable")

    try:
        doc_id = UUID(id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid id")

    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    # Normalize value (trim)
    new_val = (value or "").strip()
    if field == "notes":
        # Persist notes into meta_json.provenance.notes
        meta = getattr(doc, "meta_json", None) or {}
        prov = meta.get("provenance") or {}
        prov["notes"] = new_val
        meta["provenance"] = prov
        doc.meta_json = meta
    else:
        # Direct column update for the rest
        setattr(doc, field, new_val)
    try:
        db.commit()
        db.refresh(doc)
    except SQLAlchemyError as e:
        # Roll back and surface an explicit error toast (keep grid cell unchanged)
        db.rollback()
        err_type = e.__class__.__name__
        try:
            orig = getattr(e, "orig", None)
            err_detail = str(orig) if orig else str(e)
        except Exception:
            err_detail = str(e)
        logger.error("docs.update.error %s", json.dumps({
            "id": id, "field": field, "error": err_type, "detail": err_detail
        }))
        toast_oob = (
            "<div id=\"toast-container\" hx-swap-oob=\"beforeend\">"
            + "<div class=\"toast autodismiss\"><div class=\"title\">Database</div>"
            + f"<div>Save failed for {field}: {_escape(err_detail)}</div>"
            + "<button class=\"close\" _=\"on click remove the closest .toast\">Close</button></div>"
            + "</div>"
        )
        return HTMLResponse(toast_oob, status_code=400)
        prov = meta.get("provenance") or {}
        prov["notes"] = new_val
        meta["provenance"] = prov
        doc.meta_json = meta
    else:
        # Direct column update for the rest
        setattr(doc, field, new_val)
    db.commit()
    db.refresh(doc)

    # Build OOB updates: the edited cell and a toast
    cell_id = f"doc-{id}-{field}"
    safe_val = _escape(new_val)

    # OOB target for the cell (replace innerHTML)
    cell_oob = f'<span id="{cell_id}" hx-swap-oob="innerHTML">{safe_val}</span>'

    # OOB toast
    toast_oob = (
        "<div id=\"toast-container\" hx-swap-oob=\"beforeend\">"
        + f"<div class=\"toast autodismiss\"><div class=\"title\">Database</div><div>Saved {field}</div>"
        + "<button class=\"close\" _=\"on click remove the closest .toast\">Close</button></div>"
        + "</div>"
    )

    return HTMLResponse(cell_oob + toast_oob, status_code=200)


@router.delete("/delete", response_class=HTMLResponse)
def delete_document(
    id: str,
    db: Session = Depends(get_session),
) -> HTMLResponse:
    """
    Delete a Document row by id.
    UI pattern:
    - Button uses hx-delete to this route with ?id=...
    - hx-target is the <tr> for this row with hx-swap='outerHTML'
    - We return only an OOB toast so the row is effectively removed (replaced with empty).
    """
    try:
        doc_id = UUID(id)
    except Exception:
        # Return toast only; row will be cleared due to target swap but that's acceptable if stale
        toast = (
            "<div id=\"toast-container\" hx-swap-oob=\"beforeend\">"
            "<div class=\"toast autodismiss\"><div class=\"title\">Database</div>"
            "<div>Delete failed: invalid id</div>"
            "<button class=\"close\" _=\"on click remove the closest .toast\">Close</button></div>"
            "</div>"
        )
        return HTMLResponse(toast, status_code=400)

    doc = db.get(Document, doc_id)
    if doc:
        try:
            db.delete(doc)
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            try:
                orig = getattr(e, "orig", None)
                err_detail = str(orig) if orig else str(e)
            except Exception:
                err_detail = str(e)
            toast = (
                "<div id=\"toast-container\" hx-swap-oob=\"beforeend\">"
                "<div class=\"toast autodismiss\"><div class=\"title\">Database</div>"
                f"<div>Delete failed: {_escape(err_detail)}</div>"
                "<button class=\"close\" _=\"on click remove the closest .toast\">Close</button></div></div>"
            )
            return HTMLResponse(toast, status_code=400)
    toast = (
        "<div id=\"toast-container\" hx-swap-oob=\"beforeend\">"
        "<div class=\"toast autodismiss\"><div class=\"title\">Database</div><div>Document deleted</div>"
        "<button class=\"close\" _=\"on click remove the closest .toast\">Close</button></div></div>"
    )
    # Fire an app-level event so the client can clear the DB preview if it references this doc.
    # Use After-Swap/After-Settle to ensure event dispatch even if the row element was removed.
    headers = {
        "HX-Trigger": json.dumps({"db:clearPreview": {"id": id}}),
        "HX-Trigger-After-Swap": json.dumps({"db:clearPreview": {"id": id}}),
        "HX-Trigger-After-Settle": json.dumps({"db:clearPreview": {"id": id}}),
    }
    return HTMLResponse(toast, status_code=200, headers=headers)
