from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Request, Response
from fastapi.responses import HTMLResponse

from ..services.scratchpad import get_or_create_sid

logger = logging.getLogger("urls")

router = APIRouter(prefix="/urls")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
URL_TANK_ROOT = PROJECT_ROOT / "data" / "tmp" / "WebURLs"


def _ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def _sid_dir(sid: str) -> Path:
    return URL_TANK_ROOT / sid


def _manifest_path(sid: str) -> Path:
    return _sid_dir(sid) / "manifest.json"


def _load_manifest(sid: str) -> Dict[str, Any]:
    mp = _manifest_path(sid)
    if mp.exists():
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"sid": sid, "items": []}


def _save_manifest(sid: str, data: Dict[str, Any]) -> None:
    _ensure_dir(_sid_dir(sid))
    data["last_access"] = datetime.now(timezone.utc).isoformat()
    _manifest_path(sid).write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")


@router.post("/stage", response_class=HTMLResponse)
async def stage_urls(request: Request, response: Response, payload: Dict[str, Any] = Body(...)) -> HTMLResponse:
    """
    Stage one or more URLs into a per-SID holding tank (no download yet).
    Accepts: { "url": "https://...", "title"?: "..." } OR { "urls": ["https://...", ...] }
    Returns a small status line suitable for hx-target='#sp-status'.
    """
    sid = get_or_create_sid(request, response)
    body = payload or {}
    urls: List[str] = []
    if "url" in body and isinstance(body["url"], str):
        urls = [body["url"]]
    elif "urls" in body and isinstance(body["urls"], list):
        urls = [u for u in body["urls"] if isinstance(u, str)]

    if not urls:
        return HTMLResponse("<div class='note'>No valid URL provided.</div>", status_code=400)

    man = _load_manifest(sid)
    items = man.get("items", [])
    added = 0
    for u in urls:
        items.append({"id": len(items) + 1, "url": u, "status": "staged", "title": body.get("title"), "ts": datetime.now(timezone.utc).isoformat()})
        added += 1
    man["items"] = items
    _save_manifest(sid, man)

    logger.info("urls.staged %s", json.dumps({"sid": sid, "count": added}))
    msg = f"Staged {added} URL{'s' if added != 1 else ''}."
    return HTMLResponse(f"<div class='note'>{msg}</div>", status_code=200)