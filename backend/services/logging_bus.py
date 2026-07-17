from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import datetime, timezone
from html import escape
from typing import Deque, Dict, Optional, Set, Callable


class _LoggingBus:
    def __init__(self, max_items: int = 500) -> None:
        self._ring: Deque[Dict] = deque(maxlen=max_items)
        self._subscribers: Set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        """
        Create a per-connection queue and prime it with the current ring buffer.
        """
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        for ev in self._ring:
            q.put_nowait(ev)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def _broadcast_threadsafe(self, event: Dict) -> None:
        """
        Attempt to deliver to all subscribers safely from any thread.
        """
        subs = list(self._subscribers)
        try:
            loop = asyncio.get_running_loop()
            for q in subs:
                try:
                    q.put_nowait(event)
                except Exception:
                    pass
        except RuntimeError:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    for q in subs:
                        loop.call_soon_threadsafe(q.put_nowait, event)
            except RuntimeError:
                # No loop; drop (rare in dev). Ring buffer still has the event.
                pass

    def publish(self, event: Dict) -> None:
        self._ring.append(event)
        self._broadcast_threadsafe(event)


_bus = _LoggingBus()
_INSTALLED = False


class SSELogHandler(logging.Handler):
    """
    Logging handler that forwards LogRecord data into the SSE bus.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            event = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "level": record.levelname.lower(),
                "logger": record.name,
                "message": record.getMessage(),
            }
            _bus.publish(event)
        except Exception:
            self.handleError(record)


def install_sse_logging(level: int = logging.INFO) -> None:
    """
    Idempotently attach our handler to the root logger.
    Let uvicorn.* propagate to root to avoid duplicate events.
    """
    global _INSTALLED
    if _INSTALLED:
        return

    handler = SSELogHandler()
    handler.setLevel(level)

    # Root only
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > level:
        root.setLevel(level)

    # Ensure uvicorn loggers propagate up (no direct handlers here -> avoid dupes)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        lg = logging.getLogger(name)
        lg.propagate = True

    _INSTALLED = True


def _render_log_html(ev: Dict) -> str:
    level = escape(ev.get("level", "info"))
    ts = escape(ev.get("ts", ""))
    logger = escape(ev.get("logger", ""))
    msg = escape(ev.get("message", ""))
    return f'<div class="log {level}">[{ts}] <span class="logger">{logger}</span>: {msg}</div>'


async def sse_logs(predicate: Optional[Callable[[Dict], bool]] = None):
    """
    Async generator for SSE: yields existing ring buffer, then live tail.
    If predicate is provided, only events for which predicate(ev) is True are emitted.
    """
    q = _bus.subscribe()
    try:
        # Prime with ring; predicate applied in generator loop
        while True:
            ev = await q.get()
            if predicate is not None and not predicate(ev):
                continue
            html = _render_log_html(ev)
            yield f"data: {html}\n\n"
    finally:
        _bus.unsubscribe(q)
