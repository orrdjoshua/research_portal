# Research Portal — Dev Setup (Milestone 1)

Quick start (WSL2/Unix-like)
1) cd chung_mung
2) python3 -m venv .venv && source .venv/bin/activate
3) pip install --upgrade pip
4) pip install -r requirements.txt
5) Run the server:
   uvicorn backend.app:app --reload
6) Open:
   - http://127.0.0.1:8000/health  → {"status":"ok", ...}
   - http://127.0.0.1:8000/        → HTML greeting

Troubleshooting
- If uvicorn is not found, ensure your venv is active and re-run pip install.
- If port 8000 is in use, run:
  uvicorn backend.app:app --reload --port 8010

What’s next (Milestone 2)
- Add a minimal file upload form (HTMX) and store uploads in data/raw/
- Convert accepted formats into canonical Markdown under data/normalized/
- Return a preview partial to confirm conversion succeeded
