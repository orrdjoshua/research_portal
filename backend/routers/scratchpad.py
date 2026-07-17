from __future__ import annotations

import json
import logging
import re
from html import escape
from pathlib import Path
from typing import List, Optional, Dict

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from sqlalchemy import select

from ..db import get_session
from ..models.document import Document
from ..models.document_version import DocumentVersion
from ..models.file_asset import FileAsset

from ..services.converter import convert_to_markdown
from ..services.scratchpad import (
    ScratchItem,
    compute_sha256,
    estimate_pages_by_chars,
    get_or_create_sid,
    new_item_id,
    paginate_md,
    store,
)
from ..services.ui_state import get_last_preview, set_last_preview, clear_last_preview_if

logger = logging.getLogger("scratchpad")

router = APIRouter(prefix="/scratchpad")

# Project/data roots
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # chung_mung/
DATA_ROOT = PROJECT_ROOT / "data"


def _ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def _safe_default_title(filename: str, prev_title: Optional[str]) -> str:
    if prev_title:
        return prev_title
    try:
        return Path(filename).stem or filename
    except Exception:
        return filename


def _render_row(item: ScratchItem, sid: str) -> str:
    title_display = escape(item.title or _safe_default_title(item.filename, item.title))
    author = escape(item.author or "")
    pub_date = escape(item.pub_date or "")
    category = escape(item.category or "")
    notes = escape(item.notes or "")
    return (
        f'<div class="sp-row" id="sp-{item.id}" data-sp-id="{item.id}" data-sid="{sid}">'
        f'  <span class="title">'
        f'    <button class="linklike" '
        f'            _="on click toggle .open on #meta-{item.id} then toggle *display of #meta-{item.id} between \'none\' and \'block\'">'
        f'      {title_display}'
        f'    </button>'
        f'  </span>'
        f'  <span class="meta">{escape(item.mime_type)} · {item.size_bytes} B · '
        f'    <code>{escape(item.checksum_sha256[:12])}…</code></span>'
        f'  <button hx-get="/scratchpad/preview?id={item.id}&sid={sid}&page=1" '
        f'          hx-target="#scratchpad-preview" hx-swap="innerHTML">Preview</button>'
        f'  <button class="color1" hx-post="/scratchpad/item/{item.id}/commit" '
        f'          hx-target="#sp-{item.id}" hx-swap="outerHTML">Commit</button>'
        f'  <button class="danger" hx-delete="/scratchpad/item/{item.id}" '
        f'          hx-target="#sp-{item.id}" hx-swap="outerHTML">Remove</button>'
        f'  <div id="meta-{item.id}" class="sp-meta" style="display:none;margin-top:6px;">'
        f'    <form hx-post="/scratchpad/item/{item.id}/meta" '
        f'          hx-target="#sp-{item.id}" hx-swap="outerHTML">'
        f'      <div class="field-row"><label>Title</label>'
        f'        <input type="text" name="title" value="{title_display}" /></div>'
        f'      <div class="field-row"><label>Author</label>'
        f'        <input type="text" name="author" value="{author}" /></div>'
        f'      <div class="field-row"><label>Pub Date</label>'
        f'        <input type="text" name="pub_date" value="{pub_date}" placeholder="YYYY or YYYY-MM-DD" /></div>'
        f'      <div class="field-row"><label>Category</label>'
        f'        <input type="text" name="category" value="{category}" /></div>'
        f'      <div class="field-row"><label>Notes</label>'
        f'        <textarea name="notes" rows="2">{notes}</textarea></div>'
        f'      <div class="actions">'
        f'        <button type="submit" class="color1">Save</button>'
        f'      </div>'
        f'    </form>'
        f'  </div>'
        f'</div>'
    )


def _split_pdf_pages_if_possible(md: str) -> Optional[List[str]]:
    """
    Attempt to split normalized_md produced by converter's PDF path.
    Heuristic: look for headings like '## Page N' as hard boundaries.
    """
    lines = md.splitlines(keepends=True)
    pages: List[List[str]] = []
    current: List[str] = []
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


def _render_preview_html(item: ScratchItem, sid: str, page: int, per_chars: int, mode: str) -> tuple[str, int, int]:
    """
    Returns (html, normalized_page, total_pages) for the preview content.
    """
    total_pages = 1
    content = ""

    if mode in ("auto", "pdf"):
        pdf_pages = _split_pdf_pages_if_possible(item.normalized_md)
        if pdf_pages:
            total_pages = max(1, len(pdf_pages))
            page = max(1, min(page, total_pages))
            content = pdf_pages[page - 1]
        elif mode == "pdf":
            # Forced PDF mode but could not split; fall back to chars
            content, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)
        else:
            # auto but not PDF-like content
            content, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)
    else:
        content, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)

    prev_page = max(1, page - 1)
    next_page = min(total_pages, page + 1)
    disabled_prev = "disabled" if page <= 1 else ""
    disabled_next = "disabled" if page >= total_pages else ""

    html = (
        f'<div class="sp-preview" data-sp-id="{item.id}">'
        f'  <div class="nav">'
        f'    <button hx-get="/scratchpad/preview?id={item.id}&sid={sid}&page={prev_page}&per_chars={per_chars}&mode={mode}" '
        f'            hx-target="#scratchpad-preview" hx-swap="innerHTML" {disabled_prev}>Prev</button>'
        f'    <span>Page {page} / {total_pages}</span>'
        f'    <button hx-get="/scratchpad/preview?id={item.id}&sid={sid}&page={next_page}&per_chars={per_chars}&mode={mode}" '
        f'            hx-target="#scratchpad-preview" hx-swap="innerHTML" {disabled_next}>Next</button>'
        f'  </div>'
        f'  <div class="content" style="white-space: pre-wrap;">{escape(content)}</div>'
        f'</div>'
    )
    return html, page, total_pages


def _render_doc_row(doc: Document) -> str:
    """
    Minimal docs row fragment consistent with /docs/upload response shape.
    """
    title = getattr(doc, "title", "") or "Untitled"
    mime = getattr(doc, "mime_type", "") or ""
    size = getattr(doc, "size_bytes", 0) or 0
    checksum = getattr(doc, "checksum_sha256", "") or ""
    return (
        f'<div class="doc-row" data-doc-id="{doc.id}">'
        f'<span class="title">{escape(title)}</span>'
        f' <span class="meta">{escape(mime)}</span>'
        f' <span class="bytes">{size} B</span>'
        f' <code class="checksum">{escape(checksum[:12])}…</code>'
        f"</div>"
    )


@router.post("/local", response_class=HTMLResponse)
async def stage_local_files(
    request: Request,
    response: Response,
    files: List[UploadFile] = File(...),
    title: Optional[str] = None,
) -> HTMLResponse:
    """
    Stage one or more local files into the scratch pad:
    - Validates and attempts conversion to Markdown in-memory.
    - No DB or disk persistence.
    - Returns rows to append to #scratchpad-list plus OOB toast and spinner clear.
    """
    sid = get_or_create_sid(request, response)
    logger.info("scratchpad.submit.start %s", json.dumps({"sid": sid, "file_count": len(files)}))

    rows_html: List[str] = []
    success_files: List[str] = []
    fail_files: List[str] = []

    for uf in files:
        try:
            content = await uf.read()
            if not content:
                fail_files.append(uf.filename or "upload")
                continue
            sha = compute_sha256(content)
            size_bytes = len(content)
            mime_type = uf.content_type or None

            logger.info("scratchpad.convert.start %s", json.dumps({
                "sid": sid, "filename": uf.filename, "size_bytes": size_bytes, "mime_type": mime_type
            }))

            markdown, meta = convert_to_markdown(content, mime_type, uf.filename)
            page_hint = estimate_pages_by_chars(markdown)

            item = ScratchItem(
                id=new_item_id(),
                filename=uf.filename or "upload",
                title=title or None,
                author=None,
                pub_date=None,
                category=None,
                notes=None,
                size_bytes=size_bytes,
                mime_type=(mime_type or meta.get("source") or "application/octet-stream"),
                checksum_sha256=sha,
                normalized_md=markdown,
                created_at="",  # optional
                page_count_hint=page_hint,
            )
            store.add(sid, item)

            logger.info("scratchpad.added %s", json.dumps({
                "sid": sid, "item_id": item.id, "filename": item.filename,
                "size_bytes": size_bytes, "mime_type": item.mime_type,
                "sha_prefix": sha[:12], "source": meta.get("source"),
                "page_hint": page_hint
            }))
            logger.info("scratchpad.convert.done %s", json.dumps({
                "sid": sid, "item_id": item.id
            }))

            rows_html.append(_render_row(item, sid))
            success_files.append(uf.filename or "upload")
        except Exception as e:
            fail_files.append(getattr(uf, 'filename', 'unknown') or 'unknown')
            logger.error("scratchpad.error %s", json.dumps({
                "sid": sid, "filename": getattr(uf, 'filename', 'unknown'), "error": e.__class__.__name__
            }))
            # Continue with other files

    # Build a toast summary (OOB) and clear spinner/status (OOB)
    succ_count = len(success_files)
    fail_count = len(fail_files)
    title_line = f"{succ_count} file{'s' if succ_count != 1 else ''} converted/sent successfully"
    if fail_count:
        title_line += f"; {fail_count} failed"

    parts: List[str] = [f'<div class="toast" style="background:#333;color:#fff;padding:10px 12px;border-radius:6px;box-shadow:0 2px 8px rgba(0,0,0,.3);margin-top:8px;">'
                        f'<strong>Scratch Pad:</strong> {escape(title_line)}']
    if success_files:
        succ_names = ", ".join(escape(n) for n in success_files)
        parts.append(f'<div>Success: {succ_names}</div>')
    if fail_files:
        fail_names = ", ".join(escape(n) for n in fail_files)
        parts.append(f'<div>Failed: {fail_names}</div>')
    parts.append('<div style="margin-top:6px;"><button style="background:#555;color:#fff;border:0;padding:4px 8px;border-radius:4px;cursor:pointer;" '
                 '_="on click remove the closest .toast">Close</button></div></div>')
    toast_html = "".join(parts)

    oob = (
        '<div id="sp-status" hx-swap-oob="innerHTML"></div>'
        f'<div id="toast-container" hx-swap-oob="beforeend">{toast_html}</div>'
    )

    if not rows_html:
        # Keep a light inline note plus the OOBs
        return HTMLResponse('<div class="note">No files staged (empty?)</div>' + oob, status_code=200)

    return HTMLResponse("".join(rows_html) + oob, status_code=200)


@router.get("/list", response_class=HTMLResponse)
def list_items(request: Request, response: Response) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    items = store.list_items(sid)

    if not items:
        base = '<div class="sp-empty note">Scratch pad is empty</div>'
        return HTMLResponse(base)

    rows = "".join(_render_row(it, sid) for it in items)

    # Rehydrate last preview (OOB innerHTML swap) if we have state and the item still exists
    lp = get_last_preview(sid)
    if lp:
        item = store.get(sid, lp.item_id)
        if item:
            preview_html, _, _ = _render_preview_html(
                item=item,
                sid=sid,
                page=max(1, lp.page),
                per_chars=max(500, min(20000, lp.per_chars)),
                mode=lp.mode if lp.mode in {"auto", "pdf", "chars"} else "auto",
            )
            # OOB swap to #scratchpad-preview without disturbing the main target (#scratchpad-list)
            rows += f'<div id="scratchpad-preview" hx-swap-oob="innerHTML">{preview_html}</div>'

    return HTMLResponse(rows)


@router.post("/item/{item_id}/meta", response_class=HTMLResponse)
def update_meta(
    item_id: str,
    request: Request,
    response: Response,
    title: Optional[str] = Form(None),
    author: Optional[str] = Form(None),
    pub_date: Optional[str] = Form(None),
    category: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    item = store.update_meta(
        sid, item_id,
        title=title, author=author, pub_date=pub_date, category=category, notes=notes
    )
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    logger.info("scratchpad.meta.updated %s", json.dumps({
        "sid": sid, "item_id": item_id,
        "title": item.title, "author": item.author, "pub_date": item.pub_date, "category": item.category
    }))
    return HTMLResponse(_render_row(item, sid), status_code=200)


@router.get("/preview", response_class=HTMLResponse)
def preview(
    request: Request,
    response: Response,
    id: str = Query(..., description="Scratch item id"),
    page: int = Query(1, ge=1),
    per_chars: int = Query(4000, ge=500, le=20000),
    sid: Optional[str] = Query(None, description="Override session id to avoid cookie issues"),
    mode: str = Query("auto", description="auto|pdf|chars"),
) -> HTMLResponse:
    real_sid = sid or get_or_create_sid(request, response)
    item = store.get(real_sid, id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    preview_html, page_norm, total_pages = _render_preview_html(
        item=item,
        sid=real_sid,
        page=page,
        per_chars=per_chars,
        mode=mode,
    )

    # Record last preview state for refresh restoration
    set_last_preview(real_sid, item_id=id, page=page_norm, per_chars=per_chars, mode=mode)

    logger.info("scratchpad.preview %s", json.dumps({
        "sid": real_sid, "item_id": id, "page": page_norm, "total_pages": total_pages, "mode": mode, "per_chars": per_chars
    }))
    return HTMLResponse(preview_html, status_code=200)


@router.delete("/item/{item_id}", response_class=HTMLResponse)
def remove_item(item_id: str, request: Request, response: Response) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    ok = store.remove(sid, item_id)
    # Clear last preview if we just removed the currently previewed item
    cleared = clear_last_preview_if(sid, item_id)

    logger.info("scratchpad.removed %s", json.dumps({"sid": sid, "item_id": item_id, "removed": bool(ok), "cleared_preview": cleared}))
    headers: Dict[str, str] = {"HX-Trigger": json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})}
    # Return empty body with 200 so hx-swap='outerHTML' removes only that row (localized update)
    return HTMLResponse("", status_code=200, headers=headers)


@router.post("/item/{item_id}/commit", response_class=HTMLResponse)
def commit_item(
    item_id: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
) -> HTMLResponse:
    """
    Persist the normalized Markdown of a scratchpad item into Postgres and disk:
    - Create Document (source_type='scratch', mime='text/markdown', checksum of MD content)
    - Create DocumentVersion v1 with normalized_path
    - Write data/normalized/{doc_id}/v0001/source.md
    - Create FileAsset(kind='normalized')
    - Append a Docs row (OOB) and remove the scratchpad row (targeted)
    - Clear preview if it referenced this item
    """
    sid = get_or_create_sid(request, response)
    item = store.get(sid, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    md_bytes = item.normalized_md.encode("utf-8", "replace")
    md_sha = compute_sha256(md_bytes)
    size_bytes = len(md_bytes)
    display_title = (item.title or _safe_default_title(item.filename, item.title) or "Untitled")

    # Dedupe by checksum of normalized MD (separate from raw ingest path)
    existing = db.execute(select(Document).where(Document.checksum_sha256 == md_sha)).scalars().first()
    if existing:
        logger.info("scratchpad.commit.duplicate %s", json.dumps({"sid": sid, "doc_id": str(existing.id)}))
        # Remove scratch entry and clear preview if needed
        store.remove(sid, item_id)
        cleared = clear_last_preview_if(sid, item_id)
        oob = []
        # Append existing doc row OOB
        oob.append(f'<div id="docs-table" hx-swap-oob="beforeend">{_render_doc_row(existing)}</div>')
        if cleared:
            oob.append('<div id="scratchpad-preview" hx-swap-oob="innerHTML"><div class="note">Select an item to preview</div></div>')
        headers = {"HX-Trigger": json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})}
        return HTMLResponse("".join(oob), status_code=200, headers=headers)

    # Create new rows
    doc = Document(
        title=display_title,
        source_type="scratch",
        source_url=None,
        mime_type="text/markdown",
        size_bytes=size_bytes,
        checksum_sha256=md_sha,
        status="ingested",
    )
    db.add(doc)
    db.flush()

    ver = DocumentVersion(document_id=doc.id, version_number=1, notes="Committed from Scratch Pad")
    db.add(ver)
    db.flush()
    doc.head_version_id = ver.id

    # Write normalized file
    norm_dir = DATA_ROOT / "normalized" / str(doc.id) / "v0001"
    _ensure_dir(norm_dir)
    dest = norm_dir / "source.md"
    dest.write_bytes(md_bytes)

    asset = FileAsset(
        document_id=doc.id,
        version_id=ver.id,
        kind="normalized",
        path=str(dest.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        mime_type="text/markdown",
        size_bytes=size_bytes,
        checksum_sha256=md_sha,
    )
    db.add(asset)
    db.commit()
    db.refresh(doc)

    logger.info("scratchpad.committed %s", json.dumps({"sid": sid, "item_id": item_id, "doc_id": str(doc.id)}))

    # Remove from scratch store and clear preview pointer if needed
    store.remove(sid, item_id)
    cleared = clear_last_preview_if(sid, item_id)

    # Build OOB: append docs table row; optionally clear preview
    oob_parts: List[str] = [f'<div id="docs-table" hx-swap-oob="beforeend">{_render_doc_row(doc)}</div>']
    if cleared:
        oob_parts.append('<div id="scratchpad-preview" hx-swap-oob="innerHTML"><div class="note">Select an item to preview</div></div>')

    headers = {"HX-Trigger": json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})}
    # Main target (#sp-<id>) is removed via hx-swap='outerHTML' by returning an empty body
    return HTMLResponse("".join(oob_parts), status_code=200, headers=headers)
