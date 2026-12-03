#!/usr/bin/env bash
# Production entrypoint: normalise common platform variables, prepare the
# instance directory and hand off to uvicorn.
set -euo pipefail

cd "$(dirname "$0")/.."

# Bind to the port the platform provides (Render/Railway assign PORT).
PORT="${PORT:-8000}"
WORKERS="${WEB_CONCURRENCY:-1}"

# Render exposes the external URL; use it for absolute links when unset.
if [ -z "${PUBLIC_BASE_URL:-}" ] && [ -n "${RENDER_EXTERNAL_URL:-}" ]; then
  export PUBLIC_BASE_URL="${RENDER_EXTERNAL_URL}"
fi

# Postgres add-ons provide DATABASE_URL as postgres:// which SQLAlchemy rejects
# for the psycopg3 dialect; normalise it.
if [ -n "${DATABASE_URL:-}" ]; then
  case "$DATABASE_URL" in
    postgres://*) export DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgres://}" ;;
    postgresql://*) export DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgresql://}" ;;
  esac
fi

mkdir -p instance
chmod 700 instance || true

if [ -z "${SECRET_KEY:-}" ]; then
  echo "WARNING: SECRET_KEY is not set — sessions will not survive a restart." >&2
fi

if [ "${WEB_CONCURRENCY:-1}" -gt 1 ]; then
  # Multiple workers must not each run the in-process scheduler.
  echo "INFO: ${WORKERS} workers requested — disabling the in-process scheduler (use the webhook trigger instead)." >&2
  export ENABLE_SCHEDULER=false
fi

# Resolve the uvicorn binary for whichever install this is:
#   * Docker image  — /app/.venv/bin/uvicorn
#   * Render native — /opt/render/project/src/.venv/bin/uvicorn (venv on PATH)
#   * pip install   — /usr/local/bin/uvicorn
# Hard-coding .venv/bin/uvicorn breaks native Python runtimes.
if [ -x ".venv/bin/uvicorn" ]; then
  UVICORN=".venv/bin/uvicorn"
elif command -v uvicorn >/dev/null 2>&1; then
  UVICORN="$(command -v uvicorn)"
else
  echo "ERROR: uvicorn not found. Run 'pip install -r requirements.txt' first." >&2
  exit 1
fi

echo "Starting Western Heights News on port ${PORT} with ${WORKERS} worker(s) using ${UVICORN}" >&2

exec "$UVICORN" app.main:app \
  --host 0.0.0.0 \
  --port "$PORT" \
  --workers "$WORKERS" \
  --proxy-headers \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
  --timeout-keep-alive 65 \
  --access-log
