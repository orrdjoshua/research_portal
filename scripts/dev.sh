#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

# Load environment if present to honor user-provided defaults
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

# Helpers
port_in_use() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltn | awk '{print $4}' | grep -E "[:.]${port}$" >/dev/null 2>&1
    return $?
  elif command -v lsof >/dev/null 2>&1; then
    lsof -iTCP -sTCP:LISTEN -P | grep -E ":${port}\b" >/dev/null 2>&1
    return $?
  elif command -v netstat >/dev/null 2>&1; then
    netstat -ltn | awk '{print $4}' | grep -E "[:.]${port}$" >/dev/null 2>&1
    return $?
  else
    # Fallback: try TCP connect (bash /dev/tcp)
    (echo > /dev/tcp/127.0.0.1/"$port") >/dev/null 2>&1 && return 0 || return 1
  fi
}

choose_port() {
  local want="$1"; local start="$2"; local end="$3"
  if ! port_in_use "$want"; then
    echo "$want"; return 0
  fi
  for p in $(seq "$start" "$end"); do
    if ! port_in_use "$p"; then
      echo "$p"; return 0
    fi
  done
  return 1
}

wait_http() {
  local url="$1"; local name="$2"; local timeout="${3:-20}"
  for i in $(seq 1 "$timeout"); do
    if command -v curl >/dev/null 2>&1 && curl -fsS "$url" >/dev/null 2>&1; then
      echo "[dev] ${name} healthy at ${url}"
      return 0
    fi
    sleep 1
  done
  echo "[dev] WARN: ${name} not responding at ${url} after ${timeout}s (continuing)"
  return 1
}

wait_port() {
  local port="$1"; local name="$2"; local timeout="${3:-20}"
  for i in $(seq 1 "$timeout"); do
    if port_in_use "$port"; then
      echo "[dev] ${name} listening on :${port}"
      return 0
    fi
    sleep 1
  done
  echo "[dev] WARN: ${name} not listening on :${port} after ${timeout}s (continuing)"
  return 1
}

# Decide Qdrant usage: reuse existing (opt-in) or start our own with a free port
START_QDRANT=1
if [ "${REUSE_EXISTING_QDRANT:-}" = "true" ] && port_in_use "11334"; then
  if command -v curl >/dev/null 2>&1 && curl -fsS "http://127.0.0.1:11334/healthz" >/dev/null 2>&1; then
    echo "[dev] Reusing existing Qdrant at :11334 (REUSE_EXISTING_QDRANT=true)"
    export QDRANT_HOST_PORT="11334"
    START_QDRANT=0
  fi
fi

# Pick host ports (robust to collisions) if we're starting Qdrant ourselves
if [ "${START_QDRANT}" -eq 1 ]; then
  QDRANT_HOST_PORT="$(choose_port "${QDRANT_HOST_PORT:-11334}" 11335 11400 || true)"
  if [ -z "${QDRANT_HOST_PORT}" ]; then
    echo "[dev] ERROR: No free port found for Qdrant (tried 11334..11400)."
    exit 1
  fi
fi

REDIS_HOST_PORT="$(choose_port "${REDIS_HOST_PORT:-6379}" 6380 6399 || true)"
if [ -z "${REDIS_HOST_PORT}" ]; then
  echo "[dev] ERROR: No free port found for Redis (tried 6379..6399)."
  exit 1
fi

export QDRANT_HOST_PORT REDIS_HOST_PORT
# Ensure app URLs reflect chosen ports (override any stale values)
export QDRANT_URL="http://localhost:${QDRANT_HOST_PORT}"
export REDIS_URL="redis://localhost:${REDIS_HOST_PORT}/0"

echo "[dev] Using ports → Qdrant: ${QDRANT_HOST_PORT} | Redis: ${REDIS_HOST_PORT}"

echo "[dev] Bringing up services via docker-compose..."
services=(redis)
if [ "${START_QDRANT}" -eq 1 ]; then
  services=(qdrant redis)
fi
docker compose up -d "${services[@]}"

# Light health checks
wait_http "http://127.0.0.1:${QDRANT_HOST_PORT}/healthz" "Qdrant"
wait_port "${REDIS_HOST_PORT}" "Redis"

APP_URL="http://127.0.0.1:8000"
echo "[dev] Starting FastAPI (uvicorn) at ${APP_URL} ..."
# Try to open the browser (best-effort)
if command -v wslview >/dev/null 2>&1; then
  (sleep 1 && wslview "${APP_URL}") >/dev/null 2>&1 &
elif command -v xdg-open >/dev/null 2>&1; then
  (sleep 1 && xdg-open "${APP_URL}") >/dev/null 2>&1 &
fi

python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
