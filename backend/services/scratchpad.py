from __future__ import annotations

import hashlib
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from math import ceil
from typing import Dict, List, Optional

from fastapi import Request, Response


PAGE_CHARS_DEFAULT = 4000


@dataclass
class ScratchItem:
    id: str
    filename: str
    title: Optional[str]
    author: Optional[str]
    pub_date: Optional[str]
    category: Optional[str]
    notes: Optional[str]
    size_bytes: int
    mime_type: str
    checksum_sha256: str
    normalized_md: str
    created_at: str  # ISO8601
    page_count_hint: int  # heuristic (chars-based), may differ from true doc page count


class ScratchpadStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_sid: Dict[str, Dict[str, ScratchItem]] = {}

    def add(self, sid: str, item: ScratchItem) -> None:
        with self._lock:
            bucket = self._by_sid.setdefault(sid, {})
            bucket[item.id] = item

    def list_items(self, sid: str) -> List[ScratchItem]:
        with self._lock:
            return list(self._by_sid.get(sid, {}).values())

    def get(self, sid: str, item_id: str) -> Optional[ScratchItem]:
        with self._lock:
            return self._by_sid.get(sid, {}).get(item_id)

    def remove(self, sid: str, item_id: str) -> bool:
        with self._lock:
            bucket = self._by_sid.get(sid)
            if not bucket or item_id not in bucket:
                return False
            del bucket[item_id]
            return True

    def update_meta(
        self,
        sid: str,
        item_id: str,
        *,
        title: Optional[str] = None,
        author: Optional[str] = None,
        pub_date: Optional[str] = None,
        category: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Optional[ScratchItem]:
        with self._lock:
            bucket = self._by_sid.get(sid)
            if not bucket:
                return None
            item = bucket.get(item_id)
            if not item:
                return None
            if title is not None:
                item.title = title
            if author is not None:
                item.author = author
            if pub_date is not None:
                item.pub_date = pub_date
            if category is not None:
                item.category = category
            if notes is not None:
                item.notes = notes
            return item


store = ScratchpadStore()


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_item_id() -> str:
    return str(uuid.uuid4())


def get_or_create_sid(request: Request, response: Response) -> str:
    sid = request.cookies.get("rp_sid")
    if not sid:
        sid = str(uuid.uuid4())
        # Dev-friendly cookie; tighten later under auth
        response.set_cookie(
            key="rp_sid",
            value=sid,
            path="/",
            httponly=False,
            samesite="Lax",
        )
    return sid


def paginate_md(md: str, page: int, page_chars: int = PAGE_CHARS_DEFAULT) -> tuple[str, int]:
    """
    Return (slice_text, total_pages) using a simple char-window pagination.
    """
    total_pages = max(1, ceil(len(md) / page_chars))
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_chars
    end = start + page_chars
    return md[start:end], total_pages


def estimate_pages_by_chars(md: str, page_chars: int = PAGE_CHARS_DEFAULT) -> int:
    return max(1, ceil(len(md) / page_chars))
