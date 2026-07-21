from __future__ import annotations

import json
import logging
from html import escape
from pathlib import Path
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from sqlalchemy import select, func

from backend.services.templating import render_to_string

from ..db import get_session
from ..models.document import Document
from ..services.doc_presenters import document_to_grid_row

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

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # chung_mung/


def _with_sid_cookie(resp: HTMLResponse, sid: str) -> HTMLResponse:
    resp.set_cookie(key="rp_sid", value=sid, path="/", httponly=False, samesite="Lax")
    return resp


def _safe_default_title(filename: str, prev_title: Optional[str]) -> str:
    if prev_title:
        return prev_title
    try:
        return Path(filename).stem or filename
    except Exception:
        return filename


def _render_full_list_html(sid: str) -> str:
    from ..services.templating import render_to_string
    items = store.list_items(sid)
    return render_to_string("partials/scratchpad/list.html", {"items": items, "sid": sid})


def _render_preview_html(item: ScratchItem, sid: str, page: int, per_chars: int, mode: str) -> tuple[str, int, int]:
    from ..services.templating import render_to_string
    total_pages = 1
    content = ""

    if mode in ("auto", "pdf"):
        pdf_pages = _split_pdf_pages_if_possible(item.normalized_md)
        if pdf_pages:
            total_pages = max(1, len(pdf_pages))
            page = max(1, min(page, total_pages))
            content = pdf_pages[page - 1]
        elif mode == "pdf":
            content, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)
        else:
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


def _split_pdf_pages_if_possible(md: str) -> Optional[List[str]]:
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


def _toast_html(lines: List[str]) -> str:
    from ..services.templating import render_to_string
    return render_to_string("partials/toast.html", {"lines": lines})

@router.post("/local", response_class=HTMLResponse)
async def stage_local_files(
    request: Request,
    response: Response,
    files: List[UploadFile] = File(...),
    title: Optional[str] = None,
) -> HTMLResponse:
    from ..services.scratchpad import default_save_filename
    from ..services.templating import render_to_string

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
                mime_type=(mime_type or meta.get("mime_inferred") or "application/octet-stream"),
                checksum_sha256=sha,
                normalized_md=markdown,
                created_at="",
                page_count_hint=page_hint,
                save_filename=save_name,
                committed=False,
                convert_meta=meta,
            )
            store.add(sid, item)
            rows_added += 1
            success_files.append(uf.filename or "upload")

            logger.info("scratchpad.added %s", json.dumps({
                "sid": sid, "item_id": item.id, "filename": item.filename,
                "size_bytes": size_bytes, "mime_type": item.mime_type,
                "sha_prefix": sha[:12], "source": meta.get("source"),
                "page_hint": page_hint, "save_filename": save_name, "strategy": meta.get("strategy")
            }))
            logger.info("scratchpad.convert.done %s", json.dumps({"sid": sid, "item_id": item.id}))
        except Exception as e:
            fail_files.append(getattr(uf, 'filename', 'unknown') or 'unknown')
            logger.error("scratchpad.error %s", json.dumps({
                "sid": sid, "filename": getattr(uf, 'filename', 'unknown'), "error": e.__class__.__name__
            }))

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

    items = store.list_items(sid)
    any_items = bool(items)
    any_uncommitted = store.any_uncommitted(sid)
    any_committed = store.any_committed(sid)

    html = render_to_string("partials/scratchpad/responses/local_result.html", {
        "sid": sid,
        "items": items,
        "any_items": any_items,
        "any_uncommitted": any_uncommitted,
        "any_committed": any_committed,
        "toast_lines": lines,
    })
    resp = HTMLResponse(html, status_code=200)
    return _with_sid_cookie(resp, sid)


@router.get("/list", response_class=HTMLResponse)
def list_items(request: Request, response: Response) -> HTMLResponse:
    from ..services.templating import render_to_string

    sid = get_or_create_sid(request, response)
    items = store.list_items(sid)

    any_items = bool(items)
    any_uncommitted = store.any_uncommitted(sid)
    any_committed = store.any_committed(sid)

    lp = get_last_preview(sid)
    preview_html = ""
    if lp:
        item = next((it for it in items if it.id == lp.item_id), None)
        if item:
            preview_html, _, _ = _render_preview_html(
                item=item, sid=sid, page=max(1, lp.page), per_chars=max(500, min(20000, lp.per_chars)), mode=lp.mode if lp.mode in {"auto", "pdf", "chars"} else "auto",
            )

    html = render_to_string("partials/scratchpad/responses/list_response.html", {
        "sid": sid,
        "items": items,
        "any_items": any_items,
        "any_uncommitted": any_uncommitted,
        "any_committed": any_committed,
        "preview_html": preview_html,
    })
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
    from ..services.scratchpad import sanitize_save_filename
    from ..services.templating import render_to_string

    sid = get_or_create_sid(request, response)
    item = store.update_meta(
        sid, item_id, title=title, author=author, pub_date=pub_date, category=category, notes=notes
    )
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    if save_filename is not None:
        try:
            fallback = (title or item.title or Path(item.filename).stem or "document")
        except Exception:
            fallback = "document"
        safe_name = sanitize_save_filename(save_filename, fallback)
        item = store.update_meta(sid, item_id, save_filename=safe_name) or item

    logger.info("scratchpad.meta.updated %s", json.dumps({
        "sid": sid, "item_id": item_id,
        "title": item.title, "author": item.author, "pub_date": item.pub_date,
        "category": item.category, "save_filename": item.save_filename
    }))

    any_items = store.any_items(sid)
    any_uncommitted = store.any_uncommitted(sid)
    any_committed = store.any_committed(sid)

    try:
        default_name = (item.title or Path(item.filename).stem or "document") + ".md"
    except Exception:
        default_name = "document.md"
    ctx = {
        "sid": sid,
        "item": item,
        "title_display": item.title or _safe_default_title(item.filename, item.title),
        "author": item.author or "",
        "pub_date": item.pub_date or "",
        "category": item.category or "",
        "notes": item.notes or "",
        "file_name_display": item.save_filename or default_name,
        "any_items": any_items,
        "any_uncommitted": any_uncommitted,
        "any_committed": any_committed,
        "toast_lines": ["Metadata saved. Use Commit to persist to database."],
    }
    html = render_to_string("partials/scratchpad/responses/update_meta.html", ctx)
    resp = HTMLResponse(html, status_code=200)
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
def _commit_scratch_item_to_db(db: Session, item: ScratchItem, origin: str, source_note: str) -> tuple[Optional[Document], str]:
    """
    Create or reuse a Document row with normalized content and metadata in Postgres, with clear status.

    Dedupe rules:
    - First, dedupe by checksum of normalized MD at document-level.
    - Then, enforce a duplicate normalized filename guard based on provenance.save_filename.
    If another Document already uses the same save_filename, return (None, "dup_name") so callers
    can surface a clear warning without committing. Otherwise return:
        (existing_doc, "reused") if checksum match found
        (new_doc, "created") if a brand new row is inserted
        (existing_doc, "reused") if checksum match found
        (new_doc, "created") if a brand new row is inserted
    """
    from ..services.scratchpad import default_save_filename

    md_bytes = item.normalized_md.encode("utf-8", "replace")
    md_sha = compute_sha256(md_bytes)
    size_bytes = len(md_bytes)
    display_title = _safe_default_title(item.filename, item.title) or "Untitled"

    # 1) Dedupe by normalized content checksum
    existing = db.execute(select(Document).where(Document.checksum_sha256 == md_sha)).scalars().first()
    if existing:
        logger.info("scratchpad.commit.dedupe.reused %s", json.dumps({"doc_id": str(existing.id), "strategy": "checksum"}))
        return existing, "reused"
        return existing, "reused"

    # 2) Duplicate normalized filename guard
    save_name = item.save_filename or default_save_filename(item.filename or "upload", item.title)
    # Use Postgres JSON text extraction to avoid quoted-text comparison issues.
    # json_extract_path_text(meta_json, 'provenance', 'save_filename') == save_name
    existing_by_name = db.execute(select(Document).where(
        func.json_extract_path_text(Document.meta_json, "provenance", "save_filename") == save_name  # type: ignore[arg-type]
    )).scalars().first()
    if existing_by_name:
        logger.info("scratchpad.commit.dedupe.dup_name %s", json.dumps({"save_filename": save_name}))
        # Signal to caller that this item should not be committed yet (duplicate filename)
        return None, "dup_name"
        return None, "dup_name"

    conv_meta: Dict[str, Any] = item.convert_meta or {}
    pages_meta = conv_meta.get("pages") if isinstance(conv_meta, dict) else None

    meta_json: Dict[str, Any] = {
        "origin": origin,
        "provenance": {
            "original_filename": item.filename,
            "save_filename": save_name,
            "source_url": None,
            "notes": item.notes,
        },
        "conversion": conv_meta,
        "checksums": {
            "normalized_md": md_sha,
        },
    }
    if pages_meta:
        # Persist unified page index at top-level for DB preview consumption
        meta_json["pages"] = pages_meta

    doc = Document(
        title=display_title,
        source_type=origin,
        source_url=None,
        mime_type="text/markdown",
        size_bytes=size_bytes,
        checksum_sha256=md_sha,
        status="ingested",
        author=item.author,
        category=item.category,
        pub_date=item.pub_date,
        content_md=item.normalized_md,
        meta_json=meta_json,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    logger.info("scratchpad.commit.created %s", json.dumps({"doc_id": str(doc.id), "save_filename": save_name}))
    return doc, "created"
    return doc, "created"

def _render_db_grid_rows_oob(docs: List[Document]) -> str:
    """
    Return an out-of-band swap wrapper that appends one or more <tr> rows
    into the live DB grid tbody (#db-grid-body) anywhere on the page.

    We deliberately use a harmless <div id="db-grid-body" hx-swap-oob="beforeend">
    wrapper so htmx can locate the live element by id and append our inner
    <tr> nodes into it. Avoid returning a <tbody> wrapper here, because some
    browsers parse a stray <tbody> outside of a <table> poorly, which can
    prevent htmx from detecting hx-swap-oob.
    """
    if not docs:
        return ""
    rows_html = "".join(
        render_to_string("partials/docs/grid_row.html", {"r": document_to_grid_row(doc)})
        for doc in docs
    )
    return f'<table><thead><thead/><tbody id="db-grid-body" hx-swap-oob="beforeend">{rows_html}<tbody/><table/>'

@router.post("/item/{item_id}/commit", response_class=HTMLResponse)
def commit_item(
    item_id: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
    sid: Optional[str] = Query(None),
) -> HTMLResponse:
    from ..services.templating import render_to_string
    from ..services.scratchpad import default_save_filename

    real_sid = sid or get_or_create_sid(request, response)
    item = store.get(real_sid, item_id)
    if not item:
        logger.info("scratchpad.commit.missing %s", json.dumps({"sid": real_sid, "item_id": item_id}))
        raise HTTPException(status_code=404, detail="Item not found")

    any_items = store.any_items(real_sid)
    preview_cleared = False
    headers: Dict[str, str] = {}

    doc, status = _commit_scratch_item_to_db(db, item, origin="local", source_note="Committed from Scratch Pad")
    toast_lines: List[str] = []

    # Compute default name for display / fallback
    try:
        default_name = (item.title or Path(item.filename).stem or "document") + ".md"
    except Exception:
        default_name = "document.md"

    if status == "dup_name":
        # Duplicate filename; keep item uncommitted and surface a clear toast
        save_name = item.save_filename or default_save_filename(item.filename or "upload", item.title)
        toast_lines.append(f"Duplicate filename: {escape(save_name)}. Please rename before committing.")
        db_grid_rows_oob = ""
    elif status == "reused":
        # Successful reuse (content duplicate): mark committed but do NOT append a new grid row
        store.mark_committed(real_sid, item_id)
        if clear_last_preview_if(real_sid, item_id):
            preview_cleared = True
            headers["HX-Trigger"] = json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})
        # Re-fetch latest row state and toast
        item = store.get(real_sid, item_id) or item
        toast_lines.append(f"Already in database; using existing document.")
        db_grid_rows_oob = ""
    else:  # "created"
    elif status == "reused":
        # Successful reuse (content duplicate): mark committed but do NOT append a new grid row
        store.mark_committed(real_sid, item_id)
        if clear_last_preview_if(real_sid, item_id):
            preview_cleared = True
            headers["HX-Trigger"] = json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})
        # Re-fetch latest row state and toast
        item = store.get(real_sid, item_id) or item
        toast_lines.append(f"Already in database; using existing document.")
        db_grid_rows_oob = ""
    else:  # "created"
        # Successful commit (either new or reused by checksum)
        store.mark_committed(real_sid, item_id)
        if clear_last_preview_if(real_sid, item_id):
            preview_cleared = True
            headers["HX-Trigger"] = json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})

        # Re-fetch latest row state
        item = store.get(real_sid, item_id) or item
        toast_lines.append(f"Committed: {escape(item.title or item.filename)}")
        db_grid_rows_oob = _render_db_grid_rows_oob([doc]) if doc else ""
    html = render_to_string("partials/scratchpad/responses/commit_item.html", {
        "sid": real_sid,
        "item": item,
        "title_display": item.title or _safe_default_title(item.filename, item.title),
        "author": item.author or "",
        "pub_date": item.pub_date or "",
        "category": item.category or "",
        "notes": item.notes or "",
        "file_name_display": item.save_filename or default_name,
        "doc": doc,
        "any_items": any_items,
        "any_uncommitted": store.any_uncommitted(real_sid),
        "any_committed": store.any_committed(real_sid),
        "toast_lines": toast_lines,
        "preview_cleared": preview_cleared,
        "db_grid_rows_oob": db_grid_rows_oob,
    })
    resp = HTMLResponse(html, status_code=200, headers=headers)
    return _with_sid_cookie(resp, real_sid)


@router.post("/commit_all", response_class=HTMLResponse)
def commit_all(
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
) -> HTMLResponse:
    from ..services.templating import render_to_string
    from ..services.scratchpad import default_save_filename

    sid = get_or_create_sid(request, response)
    items = store.list_items(sid)
    # Commit only items that are not yet marked as committed
    to_commit = [it for it in items if not it.committed]
    if not to_commit:
        html = render_to_string("partials/scratchpad/responses/commit_all.html", {
            "sid": sid,
            "updated_items": [],
            "docs": [],
            "any_items": store.any_items(sid),
            "any_uncommitted": store.any_uncommitted(sid),
            "any_committed": store.any_committed(sid),
            "preview_cleared": False,
            "toast_lines": ["No uncommitted items"],
        })
        resp = HTMLResponse(html, status_code=200)
        return _with_sid_cookie(resp, sid)

    updated_rows: List[ScratchItem] = []
    docs_created: List[Document] = []
    reused_docs: List[Document] = []
    reused_docs: List[Document] = []
    preview_cleared = False
    lp = get_last_preview(sid)
    skipped_names: List[str] = []

    for it in to_commit:
        doc, status = _commit_scratch_item_to_db(db, it, origin="local", source_note="Committed (batch) from Scratch Pad")
        if status == "dup_name":
            # Duplicate filename; skip commit and remember the conflicting name
            name = it.save_filename or default_save_filename(it.filename or "upload", it.title)
            skipped_names.append(name)
            continue
        elif status == "reused":
            # Reuse existing (content duplicate): mark committed, but don't append a new row
            store.mark_committed(sid, it.id)
            reused_docs.append(doc)  # for summary only
            updated_rows.append(store.get(sid, it.id) or it)
            if lp and lp.item_id == it.id:
                preview_cleared = True
            continue
        elif status == "reused":
            # Reuse existing (content duplicate): mark committed, but don't append a new row
            store.mark_committed(sid, it.id)
            reused_docs.append(doc)  # for summary only
            updated_rows.append(store.get(sid, it.id) or it)
            if lp and lp.item_id == it.id:
                preview_cleared = True
            continue

        store.mark_committed(sid, it.id)
        docs_created.append(doc)
        updated_rows.append(store.get(sid, it.id) or it)
        if lp and lp.item_id == it.id:
            preview_cleared = True

    parts: List[str] = []
    if docs_created:
        parts.append(f"Committed {len(docs_created)} item(s)")
    if reused_docs:
        parts.append(f"Reused existing for {len(reused_docs)} duplicate content item(s)")
    if reused_docs:
        parts.append(f"Reused existing for {len(reused_docs)} duplicate content item(s)")
    if skipped_names:
        parts.append(f"Skipped {len(skipped_names)} duplicate filename(s): " + ", ".join(skipped_names))
    if not parts:
        parts = ["No changes"]

    # Only append newly created docs to the grid to avoid duplicate UI rows
    db_grid_rows_oob = _render_db_grid_rows_oob(docs_created)
    db_grid_rows_oob = _render_db_grid_rows_oob(docs_created)

    html = render_to_string("partials/scratchpad/responses/commit_all.html", {
        "sid": sid,
        "updated_items": updated_rows,
        "docs": docs_created,
        "any_items": store.any_items(sid),
        "any_uncommitted": store.any_uncommitted(sid),
        "any_committed": store.any_committed(sid),
        "preview_cleared": preview_cleared,
        "db_grid_rows_oob": db_grid_rows_oob,
        "toast_lines": parts,
    })
    resp = HTMLResponse(html, status_code=200)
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
    cleared_preview = bool(lp and not store.get(sid, lp.item_id))

    html = render_to_string("partials/scratchpad/responses/clear_committed.html", {
        "sid": sid,
        "items": items,
        "any_items": store.any_items(sid),
        "any_uncommitted": store.any_uncommitted(sid),
        "any_committed": store.any_committed(sid),
        "cleared_preview": cleared_preview,
        "toast_lines": [f"Removed {count} committed item(s)"],
    })


    headers: Dict[str, str] = {}
    if cleared_preview and lp:
        headers["HX-Trigger"] = json.dumps({"scratchpad:clearPreview": {"item_id": lp.item_id}})


    resp = HTMLResponse(html, status_code=200, headers=headers)

    return _with_sid_cookie(resp, sid)

@router.delete("/clear_all", response_class=HTMLResponse)
def clear_all(
    request: Request,
    response: Response,
) -> HTMLResponse:
    """
    Clear all scratchpad items for SID (memory + disk), reset preview, and toast.
    """

    from ..services.templating import render_to_string  # local import

    sid = get_or_create_sid(request, response)
    count = store.clear_all(sid)
    logger.info("scratchpad.cleared_all %s", json.dumps({"sid": sid, "count": count}))

    html = render_to_string("partials/scratchpad/responses/clear_all.html", {
        "sid": sid,
        "any_items": False,
        "any_uncommitted": False,
        "any_committed": False,
        "toast_lines": [f"Cleared {count} item(s)"],
    })
    resp = HTMLResponse(html, status_code=200)

    return _with_sid_cookie(resp, sid)


@router.delete("/item/{item_id}", response_class=HTMLResponse)
def remove_item(item_id: str, request: Request, response: Response) -> HTMLResponse:
    from ..services.templating import render_to_string

    sid = get_or_create_sid(request, response)
    ok = store.remove(sid, item_id)
    cleared = clear_last_preview_if(sid, item_id)
    logger.info("scratchpad.removed %s", json.dumps({"sid": sid, "item_id": item_id, "removed": bool(ok), "cleared_preview": cleared}))

    any_items = store.any_items(sid)
    any_uncommitted = store.any_uncommitted(sid)
    any_committed = store.any_committed(sid)

    html = render_to_string("partials/scratchpad/responses/remove_item.html", {
        "sid": sid,
        "any_items": any_items,
        "any_uncommitted": any_uncommitted,
        "any_committed": any_committed,
        "cleared_preview": cleared,
    })

    headers: Dict[str, str] = {}
    if cleared:
        headers["HX-Trigger"] = json.dumps({"scratchpad:clearPreview": {"item_id": item_id}})

    resp = HTMLResponse(html, status_code=200, headers=headers)
    return _with_sid_cookie(resp, sid)
