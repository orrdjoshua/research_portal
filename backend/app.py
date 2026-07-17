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
from .services.logging_bus import install_sse_logging, sse_logs
from .routers.docs import router as docs_router, ingest_router as ingest_router
from .routers.scratchpad import router as scratchpad_router

APP_ROOT = Path(__file__).resolve().parents[1]  # chung_mung/
ENTRY_HTML = APP_ROOT / "entry.html"
STATIC_DIR = APP_ROOT / "static"

app = FastAPI(title="Research Portal Backend", version="0.1.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Routers
app.include_router(docs_router)
app.include_router(ingest_router)
app.include_router(scratchpad_router)


@app.get("/", response_class=HTMLResponse)
async def index():
    """
    Serve the entry.html so HTMX can make same-origin requests to the API.
    """
    if ENTRY_HTML.exists():
        return FileResponse(ENTRY_HTML)
    return HTMLResponse("<h1>entry.html not found</h1>", status_code=404)

@app.on_event("startup")
async def _setup_logging_bus():
    # Attach SSE logging handler to root and uvicorn.* loggers
    install_sse_logging()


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

@app.get("/dev/logs/stream")
async def logs_stream(contains: str | None = None, logger: str | None = None, level: str | None = None):
    """
    SSE stream of live logs with optional filtering:
    - contains: substring match on message
    - logger: exact match on logger name
    - level: exact match on level (info|warn|error|debug)
    """
    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
    }
    def _pred(ev: dict) -> bool:
        if contains and (contains not in (ev.get("message") or "")):
            return False
        if logger and logger != ev.get("logger"):
            return False
        if level and level != ev.get("level"):
            return False
        return True
    return StreamingResponse(sse_logs(_pred if any([contains, logger, level]) else None), media_type="text/event-stream", headers=headers)


@app.get("/healthz")
async def healthz():
    """
    Deep health check for Postgres, Redis, and Qdrant.
    Returns JSON: { status, postgres, redis, qdrant }.
    """
    async def check_pg():
        try:
            def _ping():
                with engine.connect() as conn:
                    conn.exec_driver_sql("SELECT 1")
            await asyncio.to_thread(_ping)
            return "ok"
        except Exception as e:
            return f"error:{e.__class__.__name__}"

    async def check_redis():
        try:
            client = redis.from_url(settings.REDIS_URL)
            pong = await client.ping()
            await client.close()
            return "ok" if pong else "error:no_pong"
        except Exception as e:
            return f"error:{e.__class__.__name__}"

    async def check_qdrant():
        try:
            url = settings.QDRANT_URL.rstrip("/") + "/healthz"
            async with httpx.AsyncClient(timeout=5.0) as ac:
                resp = await ac.get(url)
                if resp.status_code == 200:
                    return "ok"
                return f"error:http_{resp.status_code}"
        except Exception as e:
            return f"error:{e.__class__.__name__}"

    pg, rd, qd = await asyncio.gather(check_pg(), check_redis(), check_qdrant())
    overall = "ok" if all(v == "ok" for v in (pg, rd, qd)) else "degraded"
    return JSONResponse({"status": overall, "postgres": pg, "redis": rd, "qdrant": qd})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app:app", host="127.0.0.1", port=8000, reload=True)
