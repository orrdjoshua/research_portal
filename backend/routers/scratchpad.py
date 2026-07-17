from __future__ import annotations

import json
import logging
from html import escape
from typing import List, Optional

from fastapi import APIRouter, Body, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import HTMLResponse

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

logger = logging.getLogger("scratchpad")

router = APIRouter(prefix="/scratchpad")


def _render_row(item: ScratchItem) -> str:
    return (
        f'<div class="sp-row" id="sp-{item.id}" data-sp-id="{item.id}">'
        f'  <span class="title">{escape(item.filename)}</span>'
        f'  <span class="meta">{escape(item.mime_type)} · {item.size_bytes} B · <code>{escape(item.checksum_sha256[:12])}…</code></span>'
        f'  <button hx-get="/scratchpad/preview?id={item.id}&page=1" '
        f'          hx-target="#scratchpad-preview" hx-swap="innerHTML">Preview</button>'
        f'  <button class="danger" hx-delete="/scratchpad/item/{item.id}" '
        f'          hx-target="#sp-{item.id}" hx-swap="outerHTML">Remove</button>'
        f'</div>'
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
    - Returns rows to append to #scratchpad-list.
    """
    sid = get_or_create_sid(request, response)
    rows_html = []

    for uf in files:
        content = await uf.read()
        if not content:
            continue
        sha = compute_sha256(content)
        size_bytes = len(content)
        mime_type = uf.content_type or None
        markdown, meta = convert_to_markdown(content, mime_type, uf.filename)
        page_hint = estimate_pages_by_chars(markdown)

        item = ScratchItem(
            id=new_item_id(),
            filename=uf.filename or "upload",
            title=title,
            size_bytes=size_bytes,
            mime_type=(mime_type or meta.get("source") or "application/octet-stream"),
            checksum_sha256=sha,
            normalized_md=markdown,
            created_at=store.now_iso() if hasattr(store, "now_iso") else "",  # fallback, not required
            page_count_hint=page_hint,
        )
        store.add(sid, item)

        logger.info("scratchpad.added %s", json.dumps({
            "sid": sid, "item_id": item.id, "filename": item.filename,
            "size_bytes": size_bytes, "mime_type": item.mime_type,
            "sha_prefix": sha[:12], "source": meta.get("source"),
            "page_hint": page_hint
        }))

        rows_html.append(_render_row(item))

    if not rows_html:
        return HTMLResponse('<div class="note">No files staged (empty?)</div>', status_code=200)

    return HTMLResponse("".join(rows_html), status_code=200)


@router.get("/list", response_class=HTMLResponse)
def list_items(request: Request, response: Response) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    items = store.list_items(sid)
    if not items:
        return HTMLResponse('<div class="sp-empty note">Scratch pad is empty</div>')
    return HTMLResponse("".join(_render_row(it) for it in items))


@router.delete("/item/{item_id}", response_class=HTMLResponse)
def remove_item(item_id: str, request: Request, response: Response) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    ok = store.remove(sid, item_id)
    logger.info("scratchpad.removed %s", json.dumps({"sid": sid, "item_id": item_id, "removed": bool(ok)}))
    # Return empty with 204 so HTMX can swap outerHTML to nothing (row removed)
    return HTMLResponse(status_code=204)


@router.get("/preview", response_class=HTMLResponse)
def preview(
    request: Request,
    response: Response,
    id: str = Query(..., description="Scratch item id"),
    page: int = Query(1, ge=1),
    per_chars: int = Query(4000, ge=1000, le=20000),
) -> HTMLResponse:
    sid = get_or_create_sid(request, response)
    item = store.get(sid, id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    slice_text, total_pages = paginate_md(item.normalized_md, page=page, page_chars=per_chars)
    prev_page = max(1, page - 1)
    next_page = min(total_pages, page + 1)
    disabled_prev = "disabled" if page <= 1 else ""
    disabled_next = "disabled" if page >= total_pages else ""

    logger.info("scratchpad.preview %s", json.dumps({
        "sid": sid, "item_id": id, "page": page, "total_pages": total_pages, "per_chars": per_chars
    }))

    html = (
        f'<div class="sp-preview" data-sp-id="{id}">'
        f'  <div class="nav">'
        f'    <button hx-get="/scratchpad/preview?id={id}&page={prev_page}&per_chars={per_chars}" '
        f'            hx-target="#scratchpad-preview" hx-swap="innerHTML" {disabled_prev}>Prev</button>'
        f'    <span>Page {page} / {total_pages}</span>'
        f'    <button hx-get="/scratchpad/preview?id={id}&page={next_page}&per_chars={per_chars}" '
        f'            hx-target="#scratchpad-preview" hx-swap="innerHTML" {disabled_next}>Next</button>'
        f'  </div>'
        f'  <div class="content" style="white-space: pre-wrap;">{escape(slice_text)}</div>'
        f'</div>'
    )
    return HTMLResponse(html, status_code=200)
