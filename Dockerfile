# ---------------------------------------------------------------------------
# Western Heights News — Technology & ICT Intelligence Agent
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Africa/Blantyre

# tzdata is required for zoneinfo("Africa/Blantyre"); curl is used by the
# container healthcheck.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN python -m venv /app/.venv \
    && /app/.venv/bin/pip install --upgrade pip \
    && /app/.venv/bin/pip install -r requirements.txt

COPY . .

RUN chmod +x scripts/entrypoint.sh \
    && mkdir -p instance \
    && useradd --create-home --uid 1000 whn \
    && chown -R whn:whn /app

USER whn

EXPOSE 8000

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/healthz" || exit 1

# Same start command as the Render native runtime (see render.yaml / Procfile):
# the entrypoint resolves uvicorn from .venv or PATH, so one command works for
# Docker, Render's Python runtime and a plain pip install.
CMD ["bash", "scripts/entrypoint.sh"]
