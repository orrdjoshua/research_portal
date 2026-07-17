import asyncio
from datetime import datetime, timezone

async def heartbeat_stream():
    """
    Infinite async generator that yields SSE 'message' events with a heartbeat.
    HTMX SSE extension listens for 'event: message' lines by default when sse-swap='message'.
    """
    counter = 0
    while True:
        counter += 1
        ts = datetime.now(timezone.utc).isoformat()
        html = f"<div>Heartbeat {counter} — {ts}</div>"
        # SSE v4: unnamed messages are swapped by hx-sse automatically
        yield f"data: {html}\n\n"
        await asyncio.sleep(2)
