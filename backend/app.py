from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

app = FastAPI(title="Research Portal API")


@app.get("/health")
def health():
    return {"status": "ok", "ts": datetime.now(timezone.utc).isoformat()}


@app.get("/", response_class=HTMLResponse)
def root():
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Research Portal — Backend</title>
  <meta name="viewport" content="width=device-width, initial-scale=1" />
</head>
<body style="font-family: system-ui, -apple-system, Segoe UI, Roboto, Ubuntu, Cantarell, 'Helvetica Neue', Arial, 'Noto Sans', 'Apple Color Emoji', 'Segoe UI Emoji', 'Segoe UI Symbol'">
  <main style="max-width: 720px; margin: 3rem auto; line-height: 1.5;">
    <h1>Research Portal API is running</h1>
    <p>If you can see this page, the backend skeleton is up.</p>
    <ul>
      <li>Health check: <code>/health</code> → JSON status</li>
      <li>Next: add upload + ingest endpoints and HTMX partials</li>
    </ul>
  </main>
</body>
</html>"""
