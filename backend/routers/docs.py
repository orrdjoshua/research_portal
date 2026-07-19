from __future__ import annotations

from html import escape as _escape
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from uuid import UUID
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends, Body, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import select

from ..db import get_session
from ..models.document import Document

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # chung_mung/

router = APIRouter(prefix="/docs")
ingest_router = APIRouter(prefix="/ingest")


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


@router.post("/upload", response_class=HTMLResponse)
async def deprecated_upload() -> HTMLResponse:
    return HTMLResponse("<div class='note'>410 Gone — direct upload disabled. Use Scratch Pad.</div>", status_code=410)


@ingest_router.post("/web", response_class=HTMLResponse)
async def deprecated_web_ingest(payload: Dict[str, Any] = Body(...)) -> HTMLResponse:
    return HTMLResponse("<div class='note'>410 Gone — web ingest disabled. Use URL holding tank.</div>", status_code=410)


@router.get("/list", response_class=HTMLResponse)
def list_recent(db: Session = Depends(get_session), limit: int = 20) -> HTMLResponse:
    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()
    if not rows:
        return HTMLResponse('<div class="docs-empty note">No documents yet</div>')
    items = "".join(_render_doc_row(d) for d in rows)
    return HTMLResponse(f'<div id="docs-table">{items}</div>')


@router.get("/grid", response_class=HTMLResponse)
def grid(db: Session = Depends(get_session), limit: int = 50) -> HTMLResponse:
    from ..services.templating import render_to_string  # local import

    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()
    if not rows:
        return HTMLResponse('<div class="docs-empty note">No documents yet</div>')

    rows_data = []
    for d in rows:
        rows_data.append({
            "id": str(d.id),
            "title": d.title or "Untitled",
            "category": getattr(d, "category", "") or "",
            "author": getattr(d, "author", "") or "",
            "pub_date": getattr(d, "pub_date", "") or "",
            "source": (d.source_type or ""),
            "norm_name": "",  # legacy column retained in template; empty under unified model
            "mime_type": d.mime_type or "",
            "size_bytes": int(d.size_bytes or 0),
            "status": d.status or "",
            "created_at": getattr(d, "created_at", None).isoformat() if getattr(d, "created_at", None) else "",
            "updated_at": getattr(d, "updated_at", None).isoformat() if getattr(d, "updated_at", None) else "",
        })

    html = render_to_string("partials/docs/grid.html", {"rows": rows_data})
    return HTMLResponse(html)


@router.get("/list.json")
def list_recent_json(db: Session = Depends(get_session), limit: int = 50):
    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()

    items = []
    for d in rows:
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
            "meta_json": getattr(d, "meta_json", None),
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
    limit_chars: int = 4000,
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

    text = (doc.content_md or "")[: max(0, int(limit_chars))]
    title = doc.title or "Untitled"
    meta = f"{(doc.mime_type or '')} · {int(doc.size_bytes or 0)} B"

    html = render_to_string("partials/docs/preview.html", {
        "title": title,
        "meta": meta,
        "snippet": text,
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
    db: Session = Depends(get_session),
) -> HTMLResponse:
    from uuid import UUID
    from ..services.templating import render_to_string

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
    text = (doc.content_md or "")[: max(0, int(limit_chars))]
    title = doc.title or "Untitled"
    meta = f"{(doc.mime_type or '')} · {int(doc.size_bytes or 0)} B"

    html = render_to_string("partials/docs/preview.html", {
        "title": title,
        "meta": meta,
        "snippet": text,
    })
    return HTMLResponse(html)