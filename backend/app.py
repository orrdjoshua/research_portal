from pathlib import Path
import asyncio
import httpx
import redis.asyncio as redis
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .services.dev_events import heartbeat_stream
from .settings import settings
from .db import engine

APP_ROOT = Path(__file__).resolve().parents[1]  # chung_mung/
ENTRY_HTML = APP_ROOT / "entry.html"
STATIC_DIR = APP_ROOT / "static"

app = FastAPI(title="Research Portal Backend", version="0.1.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

@app.get("/", response_class=HTMLResponse)
async def index():
    """
    Serve the entry.html so HTMX can make same-origin requests to the API.
    """
    if ENTRY_HTML.exists():
        return FileResponse(ENTRY_HTML)
    return HTMLResponse("<h1>entry.html not found</h1>", status_code=404)

@app.get("/api/ping", response_class=HTMLResponse)
async def ping():
    """
    Simple HTMX test endpoint that returns a small HTML snippet.
    """
    return HTMLResponse("<div>pong from FastAPI</div>")

@app.get("/dev/events/stream")
async def sse_stream():
    """
    SSE endpoint for the developer window concept.
    Currently emits heartbeat events that the HTMX SSE extension will append.
    """
    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
    }
    return StreamingResponse(heartbeat_stream(), media_type="text/event-stream", headers=headers)

@app.get("/healthz")
async def healthz():
    """
    Lightweight health check. Later: optionally attempt quick connections
    (Postgres, Redis, Qdrant) and report their status here.
    """
    return JSONResponse({"status": "ok"})

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app:app", host="127.0.0.1", port=8000, reload=True)
