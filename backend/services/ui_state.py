from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Dict, Optional


@dataclass
class LastPreview:
    item_id: str
    page: int
    per_chars: int
    mode: str  # auto|pdf|chars


@dataclass
class UIState:
    last_preview: Optional[LastPreview] = None


class UIStateStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_sid: Dict[str, UIState] = {}

    def _get_or_create(self, sid: str) -> UIState:
        with self._lock:
            st = self._by_sid.get(sid)
            if st is None:
                st = UIState()
                self._by_sid[sid] = st
            return st

    def set_last_preview(self, sid: str, item_id: str, page: int, per_chars: int, mode: str) -> None:
        with self._lock:
            st = self._by_sid.get(sid)
            if st is None:
                st = UIState()
                self._by_sid[sid] = st
            st.last_preview = LastPreview(item_id=item_id, page=page, per_chars=per_chars, mode=mode)

    def get_last_preview(self, sid: str) -> Optional[LastPreview]:
        with self._lock:
            st = self._by_sid.get(sid)
            return st.last_preview if st else None

    def clear_last_preview_if(self, sid: str, removed_item_id: str) -> bool:
        with self._lock:
            st = self._by_sid.get(sid)
            if not st or not st.last_preview:
                return False
            if st.last_preview.item_id == removed_item_id:
                st.last_preview = None
                return True
            return False


ui_state = UIStateStore()


# Convenience functions (import-friendly)
def set_last_preview(sid: str, item_id: str, page: int, per_chars: int, mode: str) -> None:
    ui_state.set_last_preview(sid, item_id, page, per_chars, mode)


def get_last_preview(sid: str) -> Optional[LastPreview]:
    return ui_state.get_last_preview(sid)


def clear_last_preview_if(sid: str, removed_item_id: str) -> bool:
    return ui_state.clear_last_preview_if(sid, removed_item_id)
