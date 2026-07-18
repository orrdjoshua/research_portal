from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path
from urllib.parse import urlparse
from typing import Any, Dict

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Body
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models.document import Document
from ..models.document_version import DocumentVersion
from ..models.file_asset import FileAsset

# Project/data roots
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # chung_mung/
DATA_ROOT = PROJECT_ROOT / "data"


def _ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def _safe_filename(name: str | None, mime_type: str | None) -> str:
    base = Path(name or "upload")
    stem = base.stem or "upload"
    ext = base.suffix
    if not ext and mime_type:
        guessed = mimetypes.guess_extension(mime_type, strict=False)
        if guessed:
            ext = guessed
    return f"{stem}{ext}"


def _render_doc_row(doc: Document) -> str:
    # Renders a tiny HTML fragment suitable for hx-swap="beforeend"
    title = getattr(doc, "title", "") or "Untitled"
    mime = getattr(doc, "mime_type", "") or ""
    size = getattr(doc, "size_bytes", 0) or 0
    checksum = getattr(doc, "checksum_sha256", "") or ""
    return (
        f'<div class="doc-row" data-doc-id="{doc.id}">'
        f'<span class="title">{title}</span>'
        f' <span class="meta">{mime}</span>'
        f' <span class="bytes">{size} B</span>'
        f' <code class="checksum">{checksum[:12]}…</code>'
        f"</div>"
    )


router = APIRouter(prefix="/docs")
ingest_router = APIRouter(prefix="/ingest")


@router.post("/upload", response_class=HTMLResponse)
async def upload_file(
    file: UploadFile = File(...),
    title: str | None = Form(None),
    db: Session = Depends(get_session),
) -> HTMLResponse:
    """
    Accepts a single file, dedupes by sha256, writes to data/raw/{doc_id}/, and persists rows.
    Returns a small HTML row fragment for HTMX insertion.
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty upload")

    sha = hashlib.sha256(content).hexdigest()
    size_bytes = len(content)
    mime_type = file.content_type or mimetypes.guess_type(file.filename or "", strict=False)[0] or "application/octet-stream"
    display_title = title or (Path(file.filename).stem if file.filename else "Untitled")

    # Dedupe by checksum
    existing = db.execute(select(Document).where(Document.checksum_sha256 == sha)).scalars().first()
    if existing:
        # Return a tiny "duplicate" fragment for now (we can add 'force new version' later)
        dup_html = (
            f'<div class="doc-row dup" data-doc-id="{existing.id}">'
            f'Duplicate of <span class="title">{existing.title}</span> '
            f'(<code>{sha[:12]}…</code>)</div>'
        )
        return HTMLResponse(dup_html, status_code=200)

    # Create rows
    doc = Document(
        title=display_title,
        source_type="upload",
        source_url=None,
        mime_type=mime_type,
        size_bytes=size_bytes,
        checksum_sha256=sha,
        status="ingested",
    )
    db.add(doc)
    db.flush()  # get id

    ver = DocumentVersion(document_id=doc.id, version_number=1, notes="Initial upload")
    db.add(ver)
    db.flush()
    # Set head
    doc.head_version_id = ver.id

    # Persist file under data/raw/{doc_id}/{filename}
    _ensure_dir(DATA_ROOT / "raw" / str(doc.id))
    filename = _safe_filename(file.filename, mime_type)
    dest = DATA_ROOT / "raw" / str(doc.id) / filename
    dest.write_bytes(content)

    asset = FileAsset(
        document_id=doc.id,
        version_id=ver.id,
        kind="raw",
        path=str(dest.relative_to(PROJECT_ROOT)).replace("\\", "/"),  # store relative path
        mime_type=mime_type,
        size_bytes=size_bytes,
        checksum_sha256=sha,
    )
    db.add(asset)
    db.commit()
    db.refresh(doc)

    return HTMLResponse(_render_doc_row(doc), status_code=200)


@router.get("/list", response_class=HTMLResponse)
def list_recent(db: Session = Depends(get_session), limit: int = 20) -> HTMLResponse:
    """
    Return a small HTML block listing recent documents.
    """
    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()
    if not rows:
        return HTMLResponse('<div class="docs-empty note">No documents yet</div>')
    items = "".join(_render_doc_row(d) for d in rows)
    return HTMLResponse(f'<div id="docs-table">{items}</div>')

@router.get("/grid", response_class=HTMLResponse)
def grid(db: Session = Depends(get_session), limit: int = 50) -> HTMLResponse:
    """
    Render a simple server-side HTML table listing recent documents with key columns.
    Clicking a row loads a normalized Markdown preview into #db-preview via /docs/preview.
    """
    from html import escape
    from pathlib import Path

    def fmt_bytes(n: int) -> str:
        try:
            n = int(n or 0)
        except Exception:
            n = 0
        units = ["B", "KB", "MB", "GB", "TB"]
        i = 0
        f = float(n)
        while f >= 1024 and i < len(units) - 1:
            f /= 1024.0
            i += 1
        return f"{f:.1f} {units[i]}" if i > 0 else f"{n} {units[i]}"

    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()
    if not rows:
        return HTMLResponse('<div class="docs-empty note">No documents yet</div>')

    # Precompute normalized file names and version info similar to /docs/list.json
    def norm_info_for(doc: Document):
        ver = db.get(DocumentVersion, getattr(doc, "head_version_id", None)) if getattr(doc, "head_version_id", None) else None
        norm = None
        norm_name = None
        if ver:
            norm = db.execute(
                select(FileAsset).where(FileAsset.version_id == ver.id, FileAsset.kind == "normalized")
            ).scalars().first()
            if norm and getattr(norm, "path", None):
                try:
                    norm_name = Path(norm.path).name
                except Exception:
                    norm_name = None
        return ver, norm, norm_name

    # Build table
    thead = (
        "<thead><tr>"
        "<th>Title</th>"
        "<th>Category</th>"
        "<th>Author</th>"
        "<th>Pub&nbsp;Date</th>"
        "<th>Source</th>"
        "<th>Filename</th>"
        "<th>MIME</th>"
        "<th>Size</th>"
        "<th>Status</th>"
        "<th>Created</th>"
        "<th>Updated</th>"
        "</tr></thead>"
    )

    body_rows = []
    for d in rows:
        ver, norm, norm_name = norm_info_for(d)
        src = "web" if (d.source_type or "") == "web" else (d.source_type or "")
        title = escape(d.title or "Untitled")
        cat = escape(getattr(d, "category", "") or "")
        auth = escape(getattr(d, "author", "") or "")
        pdate = escape(getattr(d, "pub_date", "") or "")
        fname = escape(norm_name or "")
        mime = escape(d.mime_type or "")
        size = fmt_bytes(d.size_bytes or 0)
        stat = escape(d.status or "")
        created = getattr(d, "created_at", None)
        updated = getattr(d, "updated_at", None)
        created_s = escape(created.isoformat()) if created else ""
        updated_s = escape(updated.isoformat()) if updated else ""
        # Row is clickable: loads preview into #db-preview
        body_rows.append(
            f'<tr class="db-row" '
            f'    hx-get="/docs/preview?id={d.id}" '
            f'    hx-target="#db-preview" hx-swap="innerHTML" '
            f'    style="cursor:pointer">'
            f'  <td>{title}</td>'
            f'  <td>{cat}</td>'
            f'  <td>{auth}</td>'
            f'  <td>{pdate}</td>'
            f'  <td>{escape(src)}</td>'
            f'  <td>{fname}</td>'
            f'  <td>{mime}</td>'
            f  '  <td>' + size + '</td>'
            f'  <td>{stat}</td>'
            f'  <td>{created_s}</td>'
            f'  <td>{updated_s}</td>'
            f'</tr>'
        )

    table = '<table class="db-grid">' + thead + "<tbody>" + "".join(body_rows) + "</tbody></table>"
    return HTMLResponse(table)

@ingest_router.post("/web", response_class=HTMLResponse)
async def ingest_from_web(
    payload: Dict[str, Any] = Body(...),
    db: Session = Depends(get_session),
) -> HTMLResponse:
    """
    Download a file from a URL, dedupe by sha256, persist rows and write under data/raw/{doc_id}/.
    Body: { "url": str, "title"?: str }
    """
    url = payload.get("url")
    title = payload.get("title")
    if not url or not isinstance(url, str):
        raise HTTPException(status_code=400, detail="Missing url")

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(status_code=400, detail="Only http/https URLs are allowed")

    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as ac:
        resp = await ac.get(url)
    if resp.status_code != 200 or not resp.content:
        raise HTTPException(status_code=400, detail=f"Failed to fetch URL (status {resp.status_code})")

    content = resp.content
    sha = hashlib.sha256(content).hexdigest()
    size_bytes = len(content)

    ctype = resp.headers.get("content-type")
    mime_type = (ctype.split(";")[0].strip() if ctype else None) or mimetypes.guess_type(parsed.path, strict=False)[0] or "application/octet-stream"

    # Dedupe
    existing = db.execute(select(Document).where(Document.checksum_sha256 == sha)).scalars().first()
    if existing:
        dup_html = (
            f'<div class="doc-row dup" data-doc-id="{existing.id}">'
            f'Duplicate of <span class="title">{existing.title}</span> '
            f'(<code>{sha[:12]}…</code>)</div>'
        )
        return HTMLResponse(dup_html, status_code=200)

    # Derive filename from URL path if possible
    suggested_name = Path(parsed.path).name or None
    display_title = title or (Path(suggested_name).stem if suggested_name else "Untitled")
    filename = _safe_filename(suggested_name, mime_type)

    # Create rows
    doc = Document(
        title=display_title,
        source_type="web",
        source_url=url,
        mime_type=mime_type,
        size_bytes=size_bytes,
        checksum_sha256=sha,
        status="ingested",
    )
    db.add(doc)
    db.flush()

    ver = DocumentVersion(document_id=doc.id, version_number=1, notes=f"Fetched from {url}")
    db.add(ver)
    db.flush()
    doc.head_version_id = ver.id

    # Persist file
    _ensure_dir(DATA_ROOT / "raw" / str(doc.id))
    dest = DATA_ROOT / "raw" / str(doc.id) / filename
    dest.write_bytes(content)

    asset = FileAsset(
        document_id=doc.id,
        version_id=ver.id,
        kind="raw",
        path=str(dest.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        mime_type=mime_type,
        size_bytes=size_bytes,
        checksum_sha256=sha,
    )
    db.add(asset)
    db.commit()
    db.refresh(doc)

    return HTMLResponse(_render_doc_row(doc), status_code=200)
@router.get("/list.json")
def list_recent_json(db: Session = Depends(get_session), limit: int = 50):
    """
    JSON dataset for database grid. Returns lightweight doc + latest version + normalized asset info.
    """
    rows = db.execute(select(Document).order_by(Document.created_at.desc()).limit(limit)).scalars().all()

    items = []
    for d in rows:
        ver = db.get(DocumentVersion, d.head_version_id) if getattr(d, "head_version_id", None) else None
        norm = None
        if ver:
            norm = db.execute(
                select(FileAsset).where(
                    FileAsset.version_id == ver.id,
                    FileAsset.kind == "normalized",
                )
            ).scalars().first()

        normalized_path = getattr(norm, "path", None)
        normalized_file_name = None
        if normalized_path:
            try:
                normalized_file_name = Path(normalized_path).name
            except Exception:
                normalized_file_name = None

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
            # Scratch Pad metadata persisted on commit:
            "author": getattr(d, "author", None),
            "category": getattr(d, "category", None),
            "pub_date": getattr(d, "pub_date", None),
            "version": {
                "id": str(ver.id) if ver else None,
                "number": int(getattr(ver, "version_number", 0) or 0) if ver else None,
                "normalized_path": normalized_path,
                "normalized_file_name": normalized_file_name,
            },
            "assets": {
                "normalized": {
                    "path": normalized_path,
                    "file_name": normalized_file_name,
                    "mime_type": getattr(norm, "mime_type", None) if norm else None,
                    "size_bytes": int(getattr(norm, "size_bytes", 0) or 0) if norm else 0,
                    "checksum_sha256_short": (getattr(norm, "checksum_sha256", "")[:12] + "…") if (norm and getattr(norm, "checksum_sha256", None)) else None,
                }
            }
        })

    return {
        "meta": {
            "count": len(items),
            "total_count": len(items),  # refine later with proper pagination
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
    """
    Return a minimal HTML fragment previewing the normalized Markdown for a document's head version.
    """
    from uuid import UUID
    from html import escape

    try:
        doc_id = UUID(id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid id")

    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    ver = db.get(DocumentVersion, getattr(doc, "head_version_id", None)) if getattr(doc, "head_version_id", None) else None
    if not ver:
        return HTMLResponse(f'<div class="note">No version found for <strong>{escape(doc.title or "Untitled")}</strong></div>')

    norm = db.execute(
        select(FileAsset).where(FileAsset.version_id == ver.id, FileAsset.kind == "normalized")
    ).scalars().first()
    if not norm or not getattr(norm, "path", None):
        return HTMLResponse(f'<div class="note">No normalized artifact for <strong>{escape(doc.title or "Untitled")}</strong></div>')

    try:
        p = (PROJECT_ROOT / Path(norm.path)).resolve()
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        text = ""

    snippet = text[: max(0, int(limit_chars))]
    title = escape(doc.title or "Untitled")
    meta = f"{escape(doc.mime_type or '')} · {int(doc.size_bytes or 0)} B"

    html = (
        f'<div class="db-preview">'
        f'  <div class="header"><strong>{title}</strong> <span class="meta">{meta}</span></div>'
        f'  <pre class="content" style="white-space: pre-wrap;">{escape(snippet)}</pre>'
        f'</div>'
    )
    return HTMLResponse(html)

