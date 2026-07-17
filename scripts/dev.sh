#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

# Load environment if present
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

echo "[dev] Bringing up services (Qdrant + Redis) via docker-compose..."
docker compose up -d qdrant redis

APP_URL="http://127.0.0.1:8000"
echo "[dev] Starting FastAPI (uvicorn) at ${APP_URL} ..."
# Try to open the browser (best-effort)
if command -v wslview >/dev/null 2>&1; then
  (sleep 1 && wslview "${APP_URL}") >/dev/null 2>&1 &
elif command -v xdg-open >/dev/null 2>&1; then
  (sleep 1 && xdg-open "${APP_URL}") >/dev/null 2>&1 &
fi

python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
