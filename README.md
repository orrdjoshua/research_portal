# Research Portal — Planning Phase

Status
- This repository is in Planning gate. No backend code will be scaffolded until the Acceptance Reply JSON is provided and confirmed.
- Safe helpers are included (entry.html, .env.example, docker-compose.yml) to speed up local environment checks.

Project Root
- Directory: chung_mung/
- Notable files:
  - entry.html — basic static page (for simple smoke in a browser)
  - .env.example — template for your environment variables
  - docker-compose.yml — Redis + Qdrant for local dev
  - requirements.txt — Python dependencies (runtime + tooling) for MVP

Quickstart (Dev Environment)
1) Prerequisites
   - Python 3.11+ recommended
   - Docker + Docker Compose v2
   - Local Postgres accessible (127.0.0.1:5432) or your chosen host/port

2) Copy environment template and set values
   - Copy .env.example to .env
   - Set strong secrets and passwords:
     - SECRET_KEY: long random value (e.g., generate with: python -c "import secrets; print(secrets.token_hex(64))")
     - DATABASE_URL: e.g., postgresql+psycopg://research_portal:REPLACE@127.0.0.1:5432/research_portal
     - REDIS_URL: e.g., redis://127.0.0.1:6379/0
     - QDRANT_URL: e.g., http://127.0.0.1:6333
     - ADMIN_EMAIL / ADMIN_PASSWORD: temporary bootstrap values (rotate later)

3) Start dev services (optional, via Docker Compose)
   - Run: docker compose up -d
   - Services:
     - Redis on 6379
     - Qdrant on 6333 (REST) and 6334 (gRPC)

4) Python virtual environment + dependencies
   - python -m venv .venv
   - source .venv/bin/activate   (Windows: .venv\Scripts\activate)
   - pip install --upgrade pip
   - pip install -r requirements.txt

5) Manual sanity checks
   - Postgres:
     - pg_isready
     - psql "postgresql://USER:PASS@HOST:5432/DB" -c "select version();"
   - Redis:
     - redis-cli -h 127.0.0.1 -p 6379 ping    (expect: PONG)
   - Qdrant:
     - curl -s http://127.0.0.1:6333/healthz  (expect: {"status":"ok"})

What Happens After Acceptance
- Once you paste the Acceptance Reply JSON in chat and we confirm:
  - We will scaffold the FastAPI backend skeleton (no business logic) exactly per the “Backend Skeleton Outline — FastAPI + HTMX”.
  - We will stage the first Alembic init migration for ERD v2 for your review (no apply until approved).

Notes
- Do not place real secrets in version control.
- entry.html is a simple static check—no server is required to view it.
- If your local ports are busy, adjust docker-compose.yml and .env accordingly.

References
- Environment Variables & Secrets — Research Portal
- Manual Test Suite — Environment & DB Connectivity
- Dev Services — Docker Compose (Redis + Qdrant)
- Backend Skeleton Outline — FastAPI + HTMX (planning document)
