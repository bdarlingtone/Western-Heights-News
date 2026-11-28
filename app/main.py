"""FastAPI application: dashboard, JSON API and agent bootstrap."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import api_router, router as dashboard_router
from app.config import BASE_DIR, INSTANCE_DIR, settings
from app.database import SessionLocal, init_db
from app.seed import bootstrap
from app.utils import utcnow

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
)
logger = logging.getLogger("whn")

_startup_errors: list[str] = []


def _startup_checks() -> None:
    """Collect configuration problems that the operator must see in the UI."""
    _startup_errors.clear()
    if not settings.secret_key:
        if settings.is_production:
            _startup_errors.append(
                "SECRET_KEY is not set. Sessions are signed with an ephemeral key and will not survive a restart."
            )
    elif len(settings.secret_key) < 32:
        _startup_errors.append("SECRET_KEY is shorter than 32 characters; use a 64-character random value.")
    if settings.is_production and not settings.cookie_secure:
        _startup_errors.append(
            "COOKIE_SECURE is false in production. Session cookies would travel over plain HTTP; serve the app over HTTPS and set COOKIE_SECURE=true."
        )
    password_file = INSTANCE_DIR / "initial-admin-password.txt"
    if password_file.exists() and settings.is_production:
        _startup_errors.append(
            "instance/initial-admin-password.txt still exists. Sign in, change the administrator password, then delete that file."
        )
    if settings.is_production and settings.admin_password and settings.admin_password.lower() in {
        "changeme",
        "password",
        "testpassword123",
        "admin",
        "letmein",
    }:
        _startup_errors.append("ADMIN_PASSWORD looks like a placeholder value. Choose a unique password before going live.")
    if (settings.email_provider or "none") == "none":
        logger.warning("Email provider not configured — deliveries will be recorded as 'unconfigured'.")
    if (settings.whatsapp_provider or "none") == "none":
        logger.warning("WhatsApp provider not configured — deliveries will be recorded as 'unconfigured'.")
    for problem in _startup_errors:
        logger.warning("Configuration: %s", problem)


@asynccontextmanager
async def lifespan(app: FastAPI):
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    init_db()
    with SessionLocal() as db:
        bootstrap(db)
    _startup_checks()
    if settings.enable_scheduler:
        from app.scheduler import start_scheduler
        start_scheduler()
    logger.info("Western Heights News agent online (tz=%s)", settings.site_timezone)
    yield
    from app.scheduler import stop_scheduler
    stop_scheduler()


app = FastAPI(
    title="Western Heights News — Technology & ICT Intelligence Agent",
    description="Autonomous technology news research, verification and delivery platform.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs" if not settings.is_production else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if not settings.is_production else None,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(api_router)
app.include_router(dashboard_router)


# ---------------------------------------------------------------------------
# Root & health
# ---------------------------------------------------------------------------
@app.get("/healthz", include_in_schema=False)
def healthz():
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "time": utcnow().isoformat(),
            "timezone": settings.site_timezone,
            "app": settings.app_name,
        }
    except Exception as exc:  # pragma: no cover
        return JSONResponse({"status": "error", "detail": str(exc)}, status_code=503)


@app.get("/api/health", tags=["system"])
def health_detail():
    from app.scheduler import scheduler_status

    db_ok = True
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    from app.services.notify import provider_status
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "error",
        "scheduler": scheduler_status(),
        "providers": provider_status(),
        "startup_warnings": _startup_errors,
        "time": utcnow().isoformat(),
    }


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/", include_in_schema=False)
def index():
    return RedirectResponse("/dashboard")


@app.get("/robots.txt", include_in_schema=False)
def robots():
    return Response("User-agent: *\nDisallow: /\n", media_type="text/plain")


# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------
@app.middleware("http")
async def request_guard(request: Request, call_next):
    """Bound every request so a stalled provider can never hang a page."""
    path = request.url.path
    if path.startswith(("/api/v1/trigger/", "/actions/")):
        # Collection plus delivery can legitimately run for minutes; these are
        # machine or explicit-operator actions, not page loads.
        timeout = float(os.getenv("LONG_REQUEST_TIMEOUT_SECONDS", "900"))
    elif path.startswith("/api/"):
        timeout = 25.0
    else:
        timeout = 25.0
    try:
        return await asyncio.wait_for(call_next(request), timeout=timeout)
    except asyncio.TimeoutError:
        logger.warning("Request timed out: %s %s", request.method, request.url.path)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "The upstream service did not respond in time. Try again."}, status_code=504)
        return HTMLResponse(
            "<div style='font-family:system-ui;padding:48px;max-width:560px;margin:auto'>"
            "<h1 style='font-size:20px;color:#0f172a'>This action took too long</h1>"
            "<p style='color:#475569'>Feeds or delivery providers did not respond in time. "
            "Nothing was marked as delivered. <a href='/dashboard' style='color:#0f766e'>Return to the dashboard</a>.</p></div>",
            status_code=504,
        )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    )
    if settings.is_production or settings.public_base_url.startswith("https"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith("/api/") or request.url.path in {"/dashboard", "/healthz"}:
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return HTMLResponse(
        f"<html><body style='font-family:system-ui;padding:48px;color:#111827'>"
        f"<h1 style='font-size:22px'>Request could not be completed</h1>"
        f"<p style='color:#6b7280'>{exc.detail}</p>"
        f"<p><a href='/dashboard' style='color:#0f766e'>Return to dashboard</a></p></body></html>",
        status_code=exc.status_code,
    )
