from pathlib import Path
import asyncio
import httpx
import uuid
import redis.asyncio as redis
from fastapi import FastAPI, Response, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .settings import settings
from .db import engine
from .services.logging_bus import install_sse_logging, sse_logs
from .routers.docs import router as docs_router, ingest_router as ingest_router
from .routers.scratchpad import router as scratchpad_router
from .routers.urls import router as urls_router
from .services.housekeeping import start_scratchpad_ttl_gc

APP_ROOT = Path(__file__).resolve().parents[1]  # chung_mung/
ENTRY_HTML = APP_ROOT / "entry.html"
STATIC_DIR = APP_ROOT / "static"

app = FastAPI(title="Research Portal Backend", version="0.2.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Routers
app.include_router(docs_router)
app.include_router(ingest_router)
app.include_router(scratchpad_router)
app.include_router(urls_router)


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """
    Serve entry.html and ensure a stable rp_sid cookie exists for Scratch Pad persistence.
    """
    if ENTRY_HTML.exists():
        resp = FileResponse(ENTRY_HTML)
        if "rp_sid" not in request.cookies:
            resp.set_cookie(
                key="rp_sid",
                value=str(uuid.uuid4()),
                path="/",
                httponly=False,
                samesite="Lax",
            )
        return resp
    return HTMLResponse("<h1>entry.html not found</h1>", status_code=404)


@app.on_event("startup")
async def _setup_logging_bus():
    install_sse_logging()


@app.on_event("startup")
async def _start_housekeeping():
    # TTL GC for scratchpad tmp dirs
    app.state.scratchpad_gc_task = start_scratchpad_ttl_gc(
        ttl_hours=getattr(settings, "SCRATCHPAD_TTL_HOURS", 72),
        sweep_sec=getattr(settings, "HOUSEKEEPING_SWEEP_SEC", 900),
    )


@app.on_event("shutdown")
async def _stop_housekeeping():
    # Gracefully cancel GC loop if running
    task = getattr(app.state, "scratchpad_gc_task", None)
    if task:
        task.cancel()
        try:
            await task
        except Exception:
            pass


@app.get("/api/ping", response_class=HTMLResponse)
async def ping():
    return HTMLResponse("<div>pong from FastAPI</div>")


@app.get("/dev/heartbeat")
async def dev_heartbeat():
    return Response(status_code=204)


@app.get("/dev/logs/stream")
async def logs_stream(contains: str | None = None, logger: str | None = None, level: str | None = None):
    headers = {"Cache-Control": "no-cache", "Connection": "keep-alive"}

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
