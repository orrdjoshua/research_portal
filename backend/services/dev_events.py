import asyncio
from datetime import datetime, timezone

async def heartbeat_stream():
    """
    Infinite async generator that yields named SSE heartbeat events.
    Clients using hx-sse v4 should handle `event: heartbeat` with hx-on:heartbeat.
    """
    counter = 0
    while True:
        counter += 1
        ts = datetime.now(timezone.utc).isoformat()
        # SSE v4: named events are dispatched as DOM events (no swap)
        yield f"event: heartbeat\ndata: {ts}\n\n"
        await asyncio.sleep(2)
