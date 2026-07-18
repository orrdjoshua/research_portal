from __future__ import annotations

import hashlib
import json
import threading
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Request, Response


PAGE_CHARS_DEFAULT = 4000

# Project roots for persistence
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # chung_mung/
SCRATCH_ROOT = PROJECT_ROOT / "data" / "tmp" / "scratchpad"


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
    save_filename: Optional[str] = None  # desired normalized file name, e.g., "my-doc.md"
    committed: bool = False  # after DB commit, keep row but disable commit action


class ScratchpadStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_sid: Dict[str, Dict[str, ScratchItem]] = {}
        self._loaded_from_disk: Dict[str, bool] = {}

    # ---------- Disk persistence helpers ----------

    def _sid_dir(self, sid: str) -> Path:
        return SCRATCH_ROOT / sid

    def _items_dir(self, sid: str) -> Path:
        return self._sid_dir(sid) / "items"

    def _manifest_path(self, sid: str) -> Path:
        return self._sid_dir(sid) / "manifest.json"

    def _ensure_dirs(self, sid: str) -> None:
        self._items_dir(sid).mkdir(parents=True, exist_ok=True)

    def _md_path_for(self, sid: str, item_id: str) -> Path:
        return self._items_dir(sid) / f"{item_id}.md"

    def _save_locked(self, sid: str) -> None:
        """
        Save current SID bucket to disk: manifest.json + per-item md files.
        Call only while holding self._lock.
        """
        bucket = self._by_sid.get(sid, {})
        self._ensure_dirs(sid)
        # Write per-item md files and construct manifest
        manifest_items: List[Dict] = []
        for it in bucket.values():
            md_path = self._md_path_for(sid, it.id)
            md_path.write_text(it.normalized_md, encoding="utf-8")
            # store metadata without normalized_md body
            d = asdict(it)
            d.pop("normalized_md", None)
            d["md_filename"] = md_path.name
            manifest_items.append(d)
        manifest = {"sid": sid, "items": manifest_items}
        self._manifest_path(sid).write_text(json.dumps(manifest, ensure_ascii=False, indent=0), encoding="utf-8")

    def _load_if_needed_locked(self, sid: str) -> None:
        if self._loaded_from_disk.get(sid):
            return
        man = self._manifest_path(sid)
        if not man.exists():
            self._loaded_from_disk[sid] = True
            return
        try:
            data = json.loads(man.read_text(encoding="utf-8"))
            items = {}
            for rec in data.get("items", []):
                md_filename = rec.get("md_filename")
                md_path = self._items_dir(sid) / (md_filename or f"{rec.get('id','')}.md")
                md_text = ""
                try:
                    md_text = md_path.read_text(encoding="utf-8")
                except Exception:
                    md_text = ""
                it = ScratchItem(
                    id=rec["id"],
                    filename=rec.get("filename") or "upload",
                    title=rec.get("title"),
                    author=rec.get("author"),
                    pub_date=rec.get("pub_date"),
                    category=rec.get("category"),
                    notes=rec.get("notes"),
                    size_bytes=int(rec.get("size_bytes") or 0),
                    mime_type=rec.get("mime_type") or "application/octet-stream",
                    checksum_sha256=rec.get("checksum_sha256") or "",
                    normalized_md=md_text,
                    created_at=rec.get("created_at") or "",
                    page_count_hint=int(rec.get("page_count_hint") or 1),
                    save_filename=rec.get("save_filename"),
                    committed=bool(rec.get("committed", False)),
                )
                items[it.id] = it
            self._by_sid[sid] = items
        finally:
            self._loaded_from_disk[sid] = True

    def _delete_disk_sid(self, sid: str) -> None:
        try:
            sd = self._sid_dir(sid)
            if sd.exists():
                # best-effort recursive delete
                for p in sorted(sd.rglob("*"), reverse=True):
                    try:
                        p.unlink()
                    except IsADirectoryError:
                        try:
                            p.rmdir()
                        except Exception:
                            pass
                try:
                    sd.rmdir()
                except Exception:
                    pass
        except Exception:
            pass

    # ---------- API: mutate & query ----------

    def add(self, sid: str, item: ScratchItem) -> None:
        with self._lock:
            self._load_if_needed_locked(sid)
            bucket = self._by_sid.setdefault(sid, {})
            bucket[item.id] = item
            self._save_locked(sid)

    def list_items(self, sid: str) -> List[ScratchItem]:
        with self._lock:
            self._load_if_needed_locked(sid)
            return list(self._by_sid.get(sid, {}).values())

    def any_items(self, sid: str) -> bool:
        with self._lock:
            self._load_if_needed_locked(sid)
            return bool(self._by_sid.get(sid))

    def any_uncommitted(self, sid: str) -> bool:
        with self._lock:
            self._load_if_needed_locked(sid)
            return any(not it.committed for it in self._by_sid.get(sid, {}).values())

    def any_committed(self, sid: str) -> bool:
        with self._lock:
            self._load_if_needed_locked(sid)
            return any(it.committed for it in self._by_sid.get(sid, {}).values())

    def get(self, sid: str, item_id: str) -> Optional[ScratchItem]:
        with self._lock:
            self._load_if_needed_locked(sid)
            return self._by_sid.get(sid, {}).get(item_id)

    def remove(self, sid: str, item_id: str) -> bool:
        with self._lock:
            self._load_if_needed_locked(sid)
            bucket = self._by_sid.get(sid)
            if not bucket or item_id not in bucket:
                return False
            # delete md file too
            try:
                self._md_path_for(sid, item_id).unlink(missing_ok=True)  # type: ignore[arg-type]
            except Exception:
                pass
            del bucket[item_id]
            self._save_locked(sid)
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
        save_filename: Optional[str] = None,
    ) -> Optional[ScratchItem]:
        with self._lock:
            self._load_if_needed_locked(sid)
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
            if save_filename is not None:
                item.save_filename = save_filename
            self._save_locked(sid)
            return item

    def mark_committed(self, sid: str, item_id: str) -> None:
        with self._lock:
            self._load_if_needed_locked(sid)
            it = self._by_sid.get(sid, {}).get(item_id)
            if it:
                it.committed = True
                self._save_locked(sid)

    def clear_committed(self, sid: str) -> int:
        """
        Remove only committed items for the SID (memory + disk).
        Returns count removed.
        """
        with self._lock:
            self._load_if_needed_locked(sid)
            bucket = self._by_sid.get(sid, {})
            to_remove = [iid for iid, it in bucket.items() if it.committed]
            for iid in to_remove:
                try:
                    self._md_path_for(sid, iid).unlink(missing_ok=True)  # type: ignore[arg-type]
                except Exception:
                    pass
                bucket.pop(iid, None)
            self._save_locked(sid)
            return len(to_remove)

    def clear_all(self, sid: str) -> int:
        """
        Remove every scratch item for the SID (memory + disk).
        Returns count removed.
        """
        with self._lock:
            self._load_if_needed_locked(sid)
            count = len(self._by_sid.get(sid, {}))
            self._by_sid.pop(sid, None)
            self._loaded_from_disk.pop(sid, None)
            # delete disk folder
            self._delete_disk_sid(sid)
            return count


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


def sanitize_save_filename(name: Optional[str], fallback_stem: Optional[str] = None) -> str:
    """
    Produce a filesystem-safe basename for the normalized artifact.
    Guarantees a .md extension. Accepts a fallback stem when name is None/blank.
    """
    import re
    stem = (name or fallback_stem or "document").strip()
    # Replace illegal/path-like chars, compress whitespace, and reduce to safe set
    stem = re.sub(r"[\\/:*?\"<>|]+", "-", stem)  # include Windows-reserved
    stem = re.sub(r"\s+", "-", stem)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem)
    stem = stem.strip("._-") or "document"
    if not stem.lower().endswith(".md"):
        stem = f"{stem}.md"
    return stem


def default_save_filename(original_filename: str, title: Optional[str]) -> str:
    """
    Choose a reasonable default normalized filename based on title or original filename's stem.
    """
    base = (title or Path(original_filename or "upload").stem or "upload").strip()
    return sanitize_save_filename(base)
