from __future__ import annotations

from html import escape as _escape
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from uuid import UUID

from ..db import get_session
from ..models.document import Document

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # chung_mung/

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


def _split_heading_pages(md: str) -> list[str] | None:
    """
    Split markdown text into pages using '## Page N' headings (as produced by PDF converters).
    Returns a list of page strings, or None if no headings are detected.
    """
    if not md:
        return None
    lines = md.splitlines(keepends=True)
    pages: list[list[str]] = []
    current: list[str] = []
    for ln in lines:
        if ln.startswith("## Page "):
            if current:
                pages.append(current)
            current = [ln]
        else:
            current.append(ln)
    if current:
        pages.append(current)
    if len(pages) <= 1:
        return None
    return ["".join(p).strip() for p in pages]


def _paginate_chars(md: str, page: int, per_chars: int) -> tuple[str, int, int]:
    """
    Character-window pagination as a fallback when page headings are not present.
    Returns (content, page_norm, total_pages).
    """
    total_len = len(md)
    if per_chars <= 0:
        per_chars = 4000
    total_pages = max(1, (total_len + per_chars - 1) // per_chars)
    page_norm = max(1, min(page, total_pages))
    start = (page_norm - 1) * per_chars
    end = min(total_len, start + per_chars)
    return md[start:end], page_norm, total_pages


@router.get("/grid", response_class=HTMLResponse)
def grid(db: Session = Depends(get_session), limit: int = 50) -> HTMLResponse:
    from ..services.templating import render_to_string  # local import

    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()
    if not rows:
        return HTMLResponse('<div class="docs-empty note">No documents yet</div>')

    rows_data = []
    for d in rows:
        meta = getattr(d, "meta_json", None) or {}
        prov = meta.get("provenance") or {}
        save_name = prov.get("save_filename") or ""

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
        })

    html = render_to_string("partials/docs/grid.html", {"rows": rows_data})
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
    mode: str = "auto",       # auto | page | chars
    page: int = 1,
    per_chars: int = 4000,
    db: Session = Depends(get_session),
) -> HTMLResponse:
    """
    DB preview: show one page at a time.

    - mode=auto: use '## Page N' headings if present, else chars fallback.
    - mode=page: require headings; if missing, fallback to chars.
    - mode=chars: always do character-window pagination.
    """
    from ..services.templating import render_to_string

    try:
        doc_id = UUID(id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid id")

    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    full = doc.content_md or ""
    use_chars = False
    pages = None

    if mode in ("auto", "page"):
        pages = _split_heading_pages(full)
        if not pages:
            use_chars = True
    if mode == "chars":
        use_chars = True

    if not use_chars and pages:
        total_pages = max(1, len(pages))
        page_norm = max(1, min(page, total_pages))
        content = pages[page_norm - 1]
    else:
        content, page_norm, total_pages = _paginate_chars(full, page=page, per_chars=per_chars)

    prev_page = max(1, page_norm - 1)
    next_page = min(total_pages, page_norm + 1)
    disabled_prev = page_norm <= 1
    disabled_next = page_norm >= total_pages

    title = doc.title or "Untitled"
    meta = f"{(doc.mime_type or '')} · {int(doc.size_bytes or 0)} B"

    html = render_to_string("partials/docs/preview.html", {
        "doc_id": str(doc.id),
        "title": title,
        "meta": meta,
        "content": content,
        "mode": mode,
        "page": page_norm,
        "total_pages": total_pages,
        "per_chars": per_chars,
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
    Allowed fields: title, author, category, pub_date.
    Returns:
      - OOB cell content update for #doc-{id}-{field}
      - OOB toast message
    """
    allowed = {"title", "author", "category", "pub_date"}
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
