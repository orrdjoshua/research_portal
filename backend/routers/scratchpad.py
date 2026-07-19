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


def _with_sid_cookie(resp: HTMLResponse, sid: str) -> HTMLResponse:
    """
    Ensure rp_sid cookie is set on the actual returned response.
    """
    resp.set_cookie(key="rp_sid", value=sid, path="/", httponly=False, samesite="Lax")
    return resp


def _safe_default_title(filename: str, prev_title: Optional[str]) -> str:
    if prev_title:
        return prev_title
    try:
        return Path(filename).stem or filename
    except Exception:
        return filename
def _render_actions_bar(sid: str) -> str:
    """
    Render the global Scratch Pad actions (Commit All, Remove Committed, Clear All)
    using a Jinja partial instead of assembling HTML in Python.

    We keep the logic that decides button enable/disable on the server,
    and pass a minimal context to the template for clarity.
    """
    from ..services.templating import render_to_string  # local import to avoid global patching
    any_items = store.any_items(sid)
    any_uncommitted = store.any_uncommitted(sid)
    any_committed = store.any_committed(sid)

    ctx = {
        "sid": sid,
        "any_items": any_items,
        "any_uncommitted": any_uncommitted,
        "any_committed": any_committed,
    }
    return render_to_string("partials/scratchpad/actions.html", ctx)
def _render_row(item: ScratchItem, sid: str) -> str:
    """
    Render a single Scratch Pad row using a Jinja partial.
    We compute only display defaults here; all markup lives in HTML.
    """
    from ..services.templating import render_to_string  # local import

    # Display defaults
    commit_disabled = "" if any_uncommitted else "disabled"
    commit_label = "Commit All" if any_uncommitted else "Committed"
    clear_committed_disabled = "" if any_committed else "disabled"
    clear_disabled = "" if any_items else "disabled"
    return (
        f'<div id="sp-actions" class="sp-actions">'
        f'  <button id="sp-commit-all-btn" class="color1{" disabled" if not any_uncommitted else ""}" '
        f'          hx-post="/scratchpad/commit_all" hx-target="#scratchpad-list" hx-swap="none" {commit_disabled}>{commit_label}</button>'
        f'  <button id="sp-clear-committed-btn" class="color1{" disabled" if not any_committed else ""}" '
        f'          hx-delete="/scratchpad/clear_committed" hx-target="#scratchpad-list" hx-swap="innerHTML" {clear_committed_disabled}>Remove committed</button>'
        f'  <button id="sp-clear-all-btn" class="danger{" disabled" if not any_items else ""}" '
        f'          hx-delete="/scratchpad/clear_all" hx-target="#scratchpad-list" hx-swap="innerHTML" {clear_disabled}>Clear</button>'
        f'</div>'
    )
def _render_row(item: ScratchItem, sid: str) -> str:
    title_display = escape(item.title or _safe_default_title(item.filename, item.title))
    author = escape(item.author or "")
    pub_date = escape(item.pub_date or "")
    category = escape(item.category or "")
    notes = escape(item.notes or "")
    # default visible file name suggestion; sanitization enforced server-side on save/commit
    try:
        default_name = (item.title or Path(item.filename).stem or "document") + ".md"
    except Exception:
        default_name = "document.md"

    title_display = item.title or _safe_default_title(item.filename, item.title)
    author = item.author or ""
    pub_date = item.pub_date or ""
    category = item.category or ""
    notes = item.notes or ""
    file_name_display = item.save_filename or default_name

    ctx = {
        "item": item,
        "sid": sid,
        "title_display": title_display,
        "author": author,
        "pub_date": pub_date,
        "category": category,
        "notes": notes,
        "file_name_display": file_name_display,
    }
    return render_to_string("partials/scratchpad/row.html", ctx)
    file_name_display = escape(item.save_filename or default_name)

    committed_class = "btn-commit committed" if item.committed else "btn-commit"
    committed_attr = "disabled" if item.committed else ""
    committed_label = "Committed" if item.committed else "Commit"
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
        f'  <button class="color1 {committed_class}" hx-post="/scratchpad/item/{item.id}/commit?sid={sid}" '
        f'          hx-target="#sp-{item.id}" hx-swap="outerHTML" {committed_attr}>{committed_label}</button>'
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
        f'      <div class="field-row"><label>File name</label>'
        f'        <input type="text" name="save_filename" value="{file_name_display}" disabled />'
        f'        <button type="button" class="color3" '
        f'                _="on click toggle @disabled on the previous <input/> then if previous <input/>[@disabled] '
        f'                   put \'Unlock\' into me else put \'Lock\' into me end">Unlock</button></div>'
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
def _render_full_list_html(sid: str) -> str:
    """
    Render the entire Scratch Pad list using a Jinja partial.
    """
    from ..services.templating import render_to_string  # local import
    items = store.list_items(sid)
    return render_to_string("partials/scratchpad/list.html", {"items": items, "sid": sid})
def _render_preview_html(item: ScratchItem, sid: str, page: int, per_chars: int, mode: str) -> tuple[str, int, int]:
    """
    Compute preview content/page numbers, then render the preview via Jinja.
    Returns (html, normalized_page, total_pages).
    """
    from ..services.templating import render_to_string  # local import

    total_pages = 1
    content = ""

    if mode in ("auto", "pdf"):
        pdf_pages = _split_pdf_pages_if_possible(item.normalized_md)
        if pdf_pages:
            total_pages = max(1, len(pdf_pages))
            page = max(1, min(page, total_pages))
            content = pdf_pages[page - 1]
        elif mode == "pdf":
            # Forced PDF mode but could not split; fall back to char-window paging
            content, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)
        else:
            # auto but not PDF-like content
            content, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)
    else:
        content, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)

    prev_page = max(1, page - 1)
    next_page = min(total_pages, page + 1)
    disabled_prev = page <= 1
    disabled_next = page >= total_pages

    ctx = {
        "item": item,
        "sid": sid,
        "page": page,
        "total_pages": total_pages,
        "per_chars": per_chars,
        "mode": mode,
        "content": content,
        "prev_page": prev_page,
        "next_page": next_page,
        "disabled_prev": disabled_prev,
        "disabled_next": disabled_next,
    }
    html = render_to_string("partials/scratchpad/preview.html", ctx)
    return html, page, total_pages


def _render_doc_row(doc: Document) -> str:
    """
    Minimal docs row fragment consistent with /docs/upload response shape.
    """
    title = getattr(doc, "title", "") or "Untitled"
    mime = getattr(doc, "mime_type", "") or ""
    size = getattr(doc, "size_bytes", 0) or 0
    checksum = getattr(doc, "checksum_sha256", "") or 0
    return (
        f'<div class="doc-row" data-doc-id="{doc.id}">'
        f'<span class="title">{escape(title)}</span>'
        f' <span class="meta">{escape(str(mime))}</span>'
        f' <span class="bytes">{size} B</span>'
        f' <code class="checksum">{escape(str(checksum)[:12])}…</code>'
        f"</div>"
    )
def _toast_html(lines: List[str]) -> str:
    """
    Render a toast using a shared Jinja partial.
    """
    from ..services.templating import render_to_string  # local import
    return render_to_string("partials/toast.html", {"lines": lines})
    body = "".join(f"<div>{escape(line)}</div>" for line in lines)
    return (
        '<div class="toast autodismiss" '
        '_="on animationend remove me '
        '   on mouseenter remove .autodismiss from me then set my style.opacity to 1 '
        '   on mouseleave add .autodismiss to me">'
        f'<div class="title">Scratch Pad</div>{body}'
        '<button class="close" _="on click remove the closest .toast">Close</button>'
        '</div>'
    )
@router.post("/local", response_class=HTMLResponse)
async def stage_local_files(
    request: Request,
    response: Response,
    files: List[UploadFile] = File(...),
    title: Optional[str] = None,
) -> HTMLResponse:
    """
    Stage files into the scratch pad (persisted to data/tmp/scratchpad per-SID):
    - Validates and converts to Markdown.
    - Persists to disk per-SID for refresh survival.
    - Returns OOB updates (toast, actions, full list refresh) and leaves main target untouched (hx-swap='none').
    """
    from ..services.scratchpad import default_save_filename  # local import to avoid global patch

    sid = get_or_create_sid(request, response)
    logger.info("scratchpad.submit.start %s", json.dumps({"sid": sid, "file_count": len(files)}))

    rows_added = 0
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

            # Default normalized file name (.md), editable later by user
            save_name = default_save_filename(uf.filename or "upload", title)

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
                save_filename=save_name,
                committed=False,
            )
            store.add(sid, item)
            rows_added += 1
            success_files.append(uf.filename or "upload")

            logger.info("scratchpad.added %s", json.dumps({
                "sid": sid, "item_id": item.id, "filename": item.filename,
                "size_bytes": size_bytes, "mime_type": item.mime_type,
                "sha_prefix": sha[:12], "source": meta.get("source"),
                "page_hint": page_hint, "save_filename": save_name
            }))
            logger.info("scratchpad.convert.done %s", json.dumps({"sid": sid, "item_id": item.id}))
        except Exception as e:
            fail_files.append(getattr(uf, 'filename', 'unknown') or 'unknown')
            logger.error("scratchpad.error %s", json.dumps({
                "sid": sid, "filename": getattr(uf, 'filename', 'unknown'), "error": e.__class__.__name__
            }))

    # Toast summary
    succ_count = len(success_files)
    fail_count = len(fail_files)
    title_line = f"{succ_count} file{'s' if succ_count != 1 else ''} staged"
    if fail_count:
        title_line += f"; {fail_count} failed"
    lines = [title_line]
    if success_files:
        lines.append(f"Success: {', '.join(success_files)}")
    if fail_files:
        lines.append(f"Failed: {', '.join(fail_files)}")
    toast_html = _toast_html(lines)

    # OOB updates: clear status, toast, actions bar, and FULL list refresh to avoid race with initial load
    full_list_html = _render_full_list_html(sid)
    oob = (
        '<div id="sp-status" hx-swap-oob="innerHTML"></div>'
        f'<div id="toast-container" hx-swap-oob="beforeend">{toast_html}</div>'
        f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>'
        f'<div id="scratchpad-list" hx-swap-oob="innerHTML">{full_list_html}</div>'
    )

    # Main body: no change to target (we rely on OOB; form uses hx-swap='none')
    resp = HTMLResponse(oob, status_code=200)
    return _with_sid_cookie(resp, sid)


@router.get("/list", response_class=HTMLResponse)
def list_items(request: Request, response: Response) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    html = _render_full_list_html(sid)
    # Always refresh actions via OOB
    html += f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>'
    # Rehydrate last preview (OOB) if still valid
    lp = get_last_preview(sid)
    items = store.list_items(sid)
    if lp:
        item = next((it for it in items if it.id == lp.item_id), None)
        if item:
            preview_html, _, _ = _render_preview_html(
                item=item,
                sid=sid,
                page=max(1, lp.page),
                per_chars=max(500, min(20000, lp.per_chars)),
                mode=lp.mode if lp.mode in {"auto", "pdf", "chars"} else "auto",
            )
            html += f'<div id="scratchpad-preview" hx-swap-oob="innerHTML">{preview_html}</div>'
    resp = HTMLResponse(html)
    return _with_sid_cookie(resp, sid)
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
    save_filename: Optional[str] = Form(None),
) -> HTMLResponse:
    from ..services.scratchpad import sanitize_save_filename  # local import

    sid = get_or_create_sid(request, response)
    # First, update core fields
    item = store.update_meta(
        sid, item_id,
        title=title, author=author, pub_date=pub_date, category=category, notes=notes
    )
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    # Then sanitize/persist save_filename if provided
    if save_filename is not None:
        try:
            fallback = (title or item.title or Path(item.filename).stem or "document")
        except Exception:
            fallback = "document"
        safe_name = sanitize_save_filename(save_filename, fallback)
        # Persist via store.update_meta to keep manifest flush consistent
        item = store.update_meta(sid, item_id, save_filename=safe_name) or item

    logger.info("scratchpad.meta.updated %s", json.dumps({
        "sid": sid, "item_id": item_id,
        "title": item.title, "author": item.author, "pub_date": item.pub_date,
        "category": item.category, "save_filename": item.save_filename
    }))
    row = _render_row(item, sid) + f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>'
    resp = HTMLResponse(row, status_code=200)
    return _with_sid_cookie(resp, sid)


@router.get("/preview", response_class=HTMLResponse)
def preview(
    request: Request,
    response: Response,
    id: str = Query(..., description="Scratch item id"),
    page: int = Query(1, ge=1),
    per_chars: int = Query(4000, ge=500, le=20000),
    sid: Optional[str] = Query(None, description="Override SID to avoid cookie issues"),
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
    resp = HTMLResponse(preview_html, status_code=200)
    return _with_sid_cookie(resp, real_sid)


@router.delete("/item/{item_id}", response_class=HTMLResponse)
def remove_item(item_id: str, request: Request, response: Response) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    ok = store.remove(sid, item_id)
    # Clear last preview if we just removed the currently previewed item
    cleared = clear_last_preview_if(sid, item_id)

    logger.info("scratchpad.removed %s", json.dumps({"sid": sid, "item_id": item_id, "removed": bool(ok), "cleared_preview": cleared}))

    headers: Dict[str, str] = {"HX-Trigger": json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})}
    # OOB refresh actions, and return empty body so hx-swap='outerHTML' removes only that row
    body = f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>'
    if cleared:
        body += '<div id="scratchpad-preview" hx-swap-oob="innerHTML"><div class="note">Select an item to preview</div></div>'
    resp = HTMLResponse(body, status_code=200, headers=headers)
    return _with_sid_cookie(resp, sid)
def _commit_scratch_item_to_db(db: Session, item: ScratchItem, source_note: str) -> Document:
    """Write normalized file, create rows, attach Scratch Pad metadata, and return Document."""
    from ..services.scratchpad import sanitize_save_filename  # local import

    md_bytes = item.normalized_md.encode("utf-8", "replace")
    md_sha = compute_sha256(md_bytes)
    size_bytes = len(md_bytes)
    display_title = _safe_default_title(item.filename, item.title) or "Untitled"

    # Dedupe by checksum of normalized MD
    existing = db.execute(select(Document).where(Document.checksum_sha256 == md_sha)).scalars().first()
    if existing:
        return existing

    # Create new rows with Scratch Pad metadata persisted to DB
    doc = Document(
        title=display_title,
        source_type="scratch",
        source_url=None,
        mime_type="text/markdown",
        size_bytes=size_bytes,
        checksum_sha256=md_sha,
        status="ingested",
        # Persisted metadata from Scratch Pad:
        author=item.author,
        category=item.category,
        pub_date=item.pub_date,
    )
    db.add(doc)
    db.flush()

    # Combine commit source note with user 'notes' if present
    notes = source_note
    if item.notes:
        try:
            notes = f"{source_note}\n\n{item.notes}" if source_note else item.notes
        except Exception:
            notes = source_note or ""

    ver = DocumentVersion(document_id=doc.id, version_number=1, notes=notes)
    db.add(ver)
    db.flush()
    doc.head_version_id = ver.id

    # Determine final normalized filename (enforce .md) and write it
    try:
        fallback_stem = (item.title or Path(item.filename).stem or "document")
    except Exception:
        fallback_stem = "document"
    final_name = sanitize_save_filename(item.save_filename, fallback_stem)

    norm_dir = DATA_ROOT / "normalized" / str(doc.id) / "v0001"
    _ensure_dir(norm_dir)
    dest = norm_dir / final_name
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
    return doc
@router.post("/item/{item_id}/commit", response_class=HTMLResponse)
def commit_item(
    item_id: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
    sid: Optional[str] = Query(None, description="Override SID to avoid cookie issues"),
) -> HTMLResponse:
    """
    Commit a single scratchpad item to DB/disk, but keep the row and mark it as committed.
    Also append a Docs row (OOB), refresh actions, and clear preview if it matched.
    """
    from ..services.scratchpad import sanitize_save_filename  # local import

    real_sid = sid or get_or_create_sid(request, response)
    item = store.get(real_sid, item_id)
    if not item:
        logger.info("scratchpad.commit.missing %s", json.dumps({"sid": real_sid, "item_id": item_id}))
        raise HTTPException(status_code=404, detail="Item not found")

    # Compute final name and check for global duplicates among normalized assets
    try:
        fallback_stem = (item.title or Path(item.filename).stem or "document")
    except Exception:
        fallback_stem = "document"
    final_name = sanitize_save_filename(item.save_filename, fallback_stem).lower()

    existing_assets = db.execute(
        select(FileAsset).where(FileAsset.kind == "normalized")
    ).scalars().all()
    dup = any(Path(a.path).name.lower() == final_name for a in existing_assets)
    if dup:
        # Show a toast and skip commit
        toast = _toast_html([f"Duplicate filename: {escape(final_name)} — edit 'File name' and try again"])
        oob = [
            f'<div id="toast-container" hx-swap-oob="beforeend">{toast}</div>',
            f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(real_sid)}</div>',
        ]
        row_html = _render_row(item, real_sid)
        resp = HTMLResponse(row_html + "".join(oob), status_code=200)
        return _with_sid_cookie(resp, real_sid)

    doc = _commit_scratch_item_to_db(db, item, source_note="Committed from Scratch Pad")
    # Mark committed (even if it was a duplicate content-wise, we mark row to avoid re-commit spam)
    store.mark_committed(real_sid, item_id)

    # Clear preview if it referenced this item
    cleared = clear_last_preview_if(real_sid, item_id)
    headers = {"HX-Trigger": json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})}

    # Build OOB updates: docs row, actions, optional preview clear, and a toast
    oob_parts: List[str] = [
        f'<div id="docs-table" hx-swap-oob="beforeend">{_render_doc_row(doc)}</div>',
        f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(real_sid)}</div>',
        f'<div id="toast-container" hx-swap-oob="beforeend">{_toast_html([f"Committed: {escape(item.title or item.filename)}"])}</div>',
    ]
    if cleared:
        oob_parts.append('<div id="scratchpad-preview" hx-swap-oob="innerHTML"><div class="note">Select an item to preview</div></div>')

    # Main body replaces the row to show "Committed"
    row_html = _render_row(store.get(real_sid, item_id), real_sid)
    resp = HTMLResponse(row_html + "".join(oob_parts), status_code=200, headers=headers)
    return _with_sid_cookie(resp, real_sid)
@router.post("/commit_all", response_class=HTMLResponse)
def commit_all(
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
) -> HTMLResponse:
    """
    Commit all uncommitted items; update rows to 'Committed'; append docs rows OOB; batch toast; refresh actions.
    Skips any items whose normalized filename would duplicate an existing normalized asset (global).
    """
    from ..services.scratchpad import sanitize_save_filename  # local import

    sid = get_or_create_sid(request, response)
    items = store.list_items(sid)
    to_commit = [it for it in items if not it.committed]
    if not to_commit:
        # No-op; still update actions to ensure proper disabled label
        body = f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>'
        body += f'<div id="toast-container" hx-swap-oob="beforeend">{_toast_html(["No uncommitted items"])}</div>'
        resp = HTMLResponse(body, status_code=200)
        return _with_sid_cookie(resp, sid)

    # Build a set of existing normalized basenames (case-insensitive)
    existing_assets = db.execute(
        select(FileAsset).where(FileAsset.kind == "normalized")
    ).scalars().all()
    existing_names = {Path(a.path).name.lower() for a in existing_assets}

    updated_rows: List[str] = []
    docs_rows: List[str] = []
    preview_cleared = False
    lp = get_last_preview(sid)
    skipped: List[str] = []
    committed_count = 0

    for it in to_commit:
        try:
            fallback_stem = (it.title or Path(it.filename).stem or "document")
        except Exception:
            fallback_stem = "document"
        final_name = sanitize_save_filename(it.save_filename, fallback_stem).lower()

        if final_name in existing_names:
            skipped.append(final_name)
            continue

        doc = _commit_scratch_item_to_db(db, it, source_note="Committed (batch) from Scratch Pad")
        store.mark_committed(sid, it.id)
        committed_count += 1
        # Update local set to prevent duplicates within the same batch
        existing_names.add(final_name)

        docs_rows.append(_render_doc_row(doc))
        # Row update OOB via outerHTML
        updated_rows.append(f'<div id="sp-{it.id}" hx-swap-oob="outerHTML">{_render_row(store.get(sid, it.id), sid)}</div>')
        if lp and lp.item_id == it.id:
            preview_cleared = True

    oob = []
    # OOB per-row updates
    oob.extend(updated_rows)
    # OOB docs table append (batch)
    if docs_rows:
        oob.append(f'<div id="docs-table" hx-swap-oob="beforeend">{"".join(docs_rows)}</div>')
    # OOB refresh actions
    oob.append(f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>')
    # OOB preview clear if needed
    if preview_cleared:
        oob.append('<div id="scratchpad-preview" hx-swap-oob="innerHTML"><div class="note">Select an item to preview</div></div>')

    # Batch toast
    parts = [f"Committed {committed_count} item(s)"]
    if skipped:
        parts.append(f"Skipped {len(skipped)} duplicate name(s): {', '.join(escape(s) for s in skipped)}")
    oob.append(f'<div id="toast-container" hx-swap-oob="beforeend">{_toast_html(parts)}</div>')

    resp = HTMLResponse("".join(oob), status_code=200)
    return _with_sid_cookie(resp, sid)


@router.delete("/clear_committed", response_class=HTMLResponse)
def clear_committed(
    request: Request,
    response: Response,
) -> HTMLResponse:
    """
    Remove only committed items (memory + disk), return updated list HTML as main body,
    and OOB updates for preview (if it referenced a now-removed item), actions bar, and a toast.
    """
    sid = get_or_create_sid(request, response)
    # Check whether previewed item will be removed
    lp = get_last_preview(sid)
    # Perform removal
    count = store.clear_committed(sid)
    logger.info("scratchpad.cleared_committed %s", json.dumps({"sid": sid, "count": count}))

    # Main body: updated list
    items = store.list_items(sid)
    if not items:
        body = ['<div class="sp-empty note">Scratch pad is empty</div>']
    else:
        body = [ "".join(_render_row(it, sid) for it in items) ]

    # OOB: preview clear if current preview no longer exists
    cleared_preview = False
    if lp and not store.get(sid, lp.item_id):
        cleared_preview = True
        body.append('<div id="scratchpad-preview" hx-swap-oob="innerHTML"><div class="note">Select an item to preview</div></div>')

    # OOB: refresh actions; toast
    body.append(f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>')
    body.append(f'<div id="toast-container" hx-swap-oob="beforeend">{_toast_html([f"Removed {count} committed item(s)"])}</div>')

    headers: Dict[str, str] = {}
    if cleared_preview and lp:
        headers["HX-Trigger"] = json.dumps({"scratchpad:clearPreview": {"item_id": lp.item_id}})

    resp = HTMLResponse("".join(body), status_code=200, headers=headers)
    return _with_sid_cookie(resp, sid)


@router.delete("/clear_all", response_class=HTMLResponse)
def clear_all(
    request: Request,
    response: Response,
) -> HTMLResponse:
    """
    Clear all scratchpad items for SID (memory + disk), reset preview, and toast.
    """
    sid = get_or_create_sid(request, response)
    count = store.clear_all(sid)
    logger.info("scratchpad.cleared_all %s", json.dumps({"sid": sid, "count": count}))

    body = []
    # Replace list with empty note (main target is #scratchpad-list)
    body.append('<div class="sp-empty note">Scratch pad is empty</div>')
    # OOB: clear preview, refresh actions, toast
    body.append('<div id="scratchpad-preview" hx-swap-oob="innerHTML"><div class="note">Select an item to preview</div></div>')
    body.append(f'<div id="sp-actions" hx-swap-oob="outerHTML">{_render_actions_bar(sid)}</div>')
    body.append(f'<div id="toast-container" hx-swap-oob="beforeend">{_toast_html([f"Cleared {count} item(s)"])}</div>')

    resp = HTMLResponse("".join(body), status_code=200)
    return _with_sid_cookie(resp, sid)