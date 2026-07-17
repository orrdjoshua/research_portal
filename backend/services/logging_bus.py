from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import datetime, timezone
from html import escape
from typing import Deque, Dict, Set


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
        # Copy to avoid set-size change during iteration
        subs = list(self._subscribers)
        try:
            loop = asyncio.get_running_loop()
            # Running in the event loop thread
            for q in subs:
                try:
                    q.put_nowait(event)
                except Exception:
                    # Drop if queue is full or closed; it's dev tooling
                    pass
        except RuntimeError:
            # Probably in a logging thread; schedule on main loop if possible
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
    Idempotently attach our handler to root and uvicorn loggers.
    """
    global _INSTALLED
    if _INSTALLED:
        return
    handler = SSELogHandler()
    handler.setLevel(level)

    # Root
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > level:
        root.setLevel(level)

    # Uvicorn family
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        lg = logging.getLogger(name)
        lg.addHandler(handler)
        if lg.level > level:
            lg.setLevel(level)
        # Let them bubble up too
        lg.propagate = True

    _INSTALLED = True


def _render_log_html(ev: Dict) -> str:
    level = escape(ev.get("level", "info"))
    ts = escape(ev.get("ts", ""))
    logger = escape(ev.get("logger", ""))
    msg = escape(ev.get("message", ""))
    return f'<div class="log {level}">[{ts}] <span class="logger">{logger}</span>: {msg}</div>'


async def sse_logs():
    """
    Async generator for SSE: yields existing ring buffer, then live tail.
    """
    q = _bus.subscribe()
    try:
        while True:
            ev = await q.get()
            html = _render_log_html(ev)
            yield f"event: message\ndata: {html}\n\n"
    finally:
        _bus.unsubscribe(q)
