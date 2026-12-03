"""HTTP routes: server-rendered dashboard and versioned JSON API."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.database import get_db
from app.deps import (
    create_session,
    get_current_user,
    rate_limit,
    require_admin,
    require_editor,
    require_user,
    verify_csrf,
)
from app.models import (
    Article,
    AuditLog,
    Briefing,
    Category,
    Delivery,
    DeliverySlot,
    JobRun,
    Recipient,
    Role,
    SessionRecord,
    Source,
    User,
    WebhookToken,
    utcnow,
)
from app.security import (
    SESSION_COOKIE,
    client_ip,
    ensure_aware,
    hash_password,
    normalise_phone,
    password_problems,
    rate_limiter,
    token_digest,
    validate_email,
    verify_password,
)
from app.services import notify
from app.services.collector import source_health, test_source
from app.services.composer import briefing_summary, story_payload
from app.services.dedupe import find_corroborating_articles
from app.services.extract import enrich_article
from app.services.pipeline import (
    deliver_briefing,
    collect_and_enrich,
    dashboard_stats,
)
from app.services.preferences import (
    PreferenceError,
    active_slots,
    get_preferences,
    next_slots,
    save_preferences,
    slots_for_day,
)
from app.taxonomy import CATEGORIES, CATEGORY_BY_SLUG, PRIORITY_RULES
from app.utils import (
    format_local,
    local_now,
)

logger = logging.getLogger(__name__)

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.globals.update(
    app_name=settings.app_name,
    site_timezone=settings.site_timezone,
    categories=CATEGORIES,
    priority_rules=PRIORITY_RULES,
)

router = APIRouter()
api_router = APIRouter(prefix="/api/v1")


class _NoClose:
    """Wrap an existing session so the context manager does not close it."""

    def __init__(self, session):
        self.session = session

    def __enter__(self):
        return self.session

    def __exit__(self, *exc_info):
        return False


def _null_context(session):
    return _NoClose(session)


def _template(request: Request, name: str, **context) -> HTMLResponse:
    context.setdefault("request", request)
    current = getattr(request.state, "user", None)
    context.setdefault("user", current)
    if "startup_warnings" not in context:
        try:
            from app.main import _startup_errors

            context["startup_warnings"] = list(_startup_errors) if current and current.is_admin else []
        except Exception:  # pragma: no cover - import cycle during boot
            context["startup_warnings"] = []
    context.setdefault("csrf_token", getattr(request.state, "csrf_token", ""))
    session = context.pop("_session", None)
    if not context.get("prefs") or "demo_data_loaded" not in context:
        from app.database import SessionLocal

        with (SessionLocal() if session is None else _null_context(session)) as own_session:
            session_obj = own_session
            if not context.get("prefs"):
                context["prefs"] = get_preferences(session_obj)
            if "demo_data_loaded" not in context:
                context["demo_data_loaded"] = bool(
                    session_obj.scalar(select(func.count(Source.id)).where(Source.feed_url.like("https://demo.local/%")))
                )
    response = templates.TemplateResponse(request, name, context)
    response.headers["Cache-Control"] = "no-store"
    return response


def _audit(db: Session, actor: str, action: str, detail: str = "", request: Request | None = None) -> None:
    ip = ""
    if request and request.client:
        ip = client_ip(dict(request.headers), request.client.host)
    db.add(AuditLog(actor=actor, action=action, detail=detail[:2000], ip_address=ip))
    db.commit()


async def _current(request: Request, db: Session = Depends(get_db)) -> User | None:
    user = get_current_user(request, db)
    request.state.user = user
    return user


# ===========================================================================
# Authentication
# ===========================================================================
@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/dashboard", db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user:
        return RedirectResponse("/dashboard", status_code=303)
    return _template(request, "login.html", next=next, error=None)


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    next: str = Form("/dashboard"),
    db: Session = Depends(get_db),
):
    rate_limit(request, "login", limit=10, window=300)
    email_clean = email.strip().lower()[:255]
    user = db.scalar(select(User).where(User.email == email_clean))
    error = None
    now = datetime.now(timezone.utc)

    if user and user.locked_until and ensure_aware(user.locked_until) > now:
        remaining = int((ensure_aware(user.locked_until) - now).total_seconds() // 60) + 1
        error = f"Account temporarily locked. Try again in {remaining} minute(s)."
    elif not user or not verify_password(password, user.password_hash):
        if user:
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= 5:
                user.locked_until = utcnow() + timedelta(minutes=15)
                user.failed_logins = 0
            db.commit()
        error = "Incorrect email address or password."
    elif not user.is_active:
        error = "This account has been deactivated."
    else:
        cookie_value, _record = create_session(db, user, request)
        user.last_login_at = utcnow()
        user.failed_logins = 0
        user.locked_until = None
        db.commit()
        rate_limiter.reset(f"login:{client_ip(dict(request.headers), request.client.host if request.client else None)}")
        _audit(db, user.email, "login", "Successful sign-in", request)
        target = next if next.startswith("/") and not next.startswith("//") else "/dashboard"
        response = RedirectResponse(target, status_code=303)
        response.set_cookie(
            SESSION_COOKIE,
            cookie_value,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            max_age=7 * 24 * 3600,
            path="/",
        )
        return response

    return _template(request, "login.html", next=next, error=error)


@router.get("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    parsed = request.cookies.get(SESSION_COOKIE)
    if parsed and "." in parsed:
        session_id = parsed.split(".", 1)[0]
        record = db.get(SessionRecord, session_id)
        if record:
            record.revoked = True
            db.commit()
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# ===========================================================================
# Dashboard pages
# ===========================================================================
@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db), user: User | None = Depends(_current)):
    if not user:
        return RedirectResponse("/login?next=/dashboard", status_code=303)
    prefs = get_preferences(db)
    stats = dashboard_stats(db, prefs)
    upcoming = next_slots(prefs, count=5)
    recent_articles = db.scalars(
        select(Article).where(Article.is_duplicate.is_(False)).order_by(Article.fetched_at.desc()).limit(8)
    ).all()
    recent_jobs = db.scalars(select(JobRun).order_by(JobRun.id.desc()).limit(6)).all()
    latest_briefing = db.scalars(select(Briefing).order_by(Briefing.id.desc()).limit(1)).first()
    latest_slot = db.scalars(select(DeliverySlot).order_by(DeliverySlot.id.desc()).limit(1)).first()
    providers = notify.provider_status()
    from app.scheduler import scheduler_status

    return _template(
        request,
        "dashboard.html",
        page="dashboard",
        user=user,
        prefs=prefs,
        stats=stats,
        upcoming=upcoming,
        slots_display=" · ".join(f"{slot} {label}" for slot, label in active_slots(prefs)) if False else " · ".join(slot for slot, _ in active_slots(prefs)),
        recent_articles=recent_articles,
        recent_jobs=recent_jobs,
        latest_briefing=latest_briefing,
        latest_slot=latest_slot,
        providers=providers,
        scheduler=scheduler_status(),
        now=local_now(),
        category_meta={c["slug"]: c for c in CATEGORIES},
        _session=db,
    )


@router.get("/news", response_class=HTMLResponse)
def news_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(_current),
    q: str = "",
    category: str = "",
    priority: str = "",
    page: int = 1,
):
    if not user:
        return RedirectResponse("/login?next=/news", status_code=303)
    page = max(1, page)
    per_page = 25
    query = select(Article).where(Article.is_duplicate.is_(False))
    if q:
        needle = f"%{q.strip()[:120]}%"
        query = query.where(or_(Article.title.ilike(needle), Article.summary_raw.ilike(needle)))
    if category:
        query = query.where(Article.category == category)
    if priority:
        query = query.where(Article.priority == priority)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    articles = db.scalars(
        query.order_by(Article.score.desc(), Article.fetched_at.desc()).offset((page - 1) * per_page).limit(per_page)
    ).all()
    return _template(
        request,
        "news.html",
        page="news",
        user=user,
        articles=articles,
        total=total,
        current_page=page,
        per_page=per_page,
        pages=max(1, (total + per_page - 1) // per_page),
        q=q,
        category=category,
        priority=priority,
        category_meta={c["slug"]: c for c in CATEGORIES},
    )


@router.get("/briefings", response_class=HTMLResponse)
def briefings_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(_current),
    page: int = 1,
):
    if not user:
        return RedirectResponse("/login?next=/briefings", status_code=303)
    page = max(1, page)
    per_page = 20
    total = db.scalar(select(func.count(Briefing.id))) or 0
    briefings = db.scalars(
        select(Briefing).order_by(Briefing.id.desc()).offset((page - 1) * per_page).limit(per_page)
    ).all()
    return _template(
        request,
        "briefings.html",
        page="briefings",
        user=user,
        briefings=briefings,
        total=total,
        current_page=page,
        pages=max(1, (total + per_page - 1) // per_page),
        format_local=format_local,
    )


@router.get("/briefings/{briefing_id}", response_class=HTMLResponse)
def briefing_detail(
    briefing_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(_current),
):
    if not user:
        return RedirectResponse(f"/login?next=/briefings/{briefing_id}", status_code=303)
    briefing = db.get(Briefing, briefing_id)
    if not briefing:
        raise HTTPException(404, "Briefing not found")
    articles = db.scalars(select(Article).where(Article.id.in_(briefing.article_ids or []))).all() if briefing.article_ids else []
    return _template(
        request,
        "briefing_detail.html",
        page="briefings",
        user=user,
        briefing=briefing,
        articles=articles,
        deliveries=briefing.deliveries,
        format_local=format_local,
    )


@router.get("/briefings/{briefing_id}/preview", response_class=HTMLResponse)
def briefing_preview(
    briefing_id: int,
    token: str = "",
    db: Session = Depends(get_db),
):
    """Tokenised read-only HTML preview (used by email 'view in browser')."""
    briefing = db.get(Briefing, briefing_id)
    if not briefing:
        raise HTTPException(404, "Briefing not found")
    from hashlib import sha256

    expected = sha256(f"{briefing.reference}:{settings.effective_secret_key}".encode()).hexdigest()[:32]
    if token != expected:
        raise HTTPException(404, "Briefing preview not available")
    return HTMLResponse(briefing.html_body)


@router.get("/sources", response_class=HTMLResponse)
def sources_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(_current),
    q: str = "",
    region: str = "",
    country: str = "",
):
    if not user:
        return RedirectResponse("/login?next=/sources", status_code=303)
    query = select(Source)
    if q:
        query = query.where(Source.name.ilike(f"%{q[:80]}%"))
    if region:
        query = query.where(Source.region == region)
    if country:
        query = query.where(Source.country == country[:60])
    sources = db.scalars(query.order_by(Source.region.desc(), Source.name.asc())).all()
    return _template(
        request,
        "sources.html",
        page="sources",
        user=user,
        sources=sources,
        health={s.id: source_health(s) for s in sources},
        q=q,
        region=region,
        country=country,
        countries=sorted({row for row in db.scalars(select(Source.country).distinct()) if row}),
        format_local=format_local,
    )


@router.get("/categories", response_class=HTMLResponse)
def categories_page(request: Request, db: Session = Depends(get_db), user: User | None = Depends(_current)):
    if not user:
        return RedirectResponse("/login?next=/categories", status_code=303)
    categories = db.scalars(select(Category).order_by(Category.sort_order)).all()
    counts = dict(
        db.execute(
            select(Article.category, func.count(Article.id))
            .where(Article.fetched_at >= utcnow() - timedelta(days=7))
            .group_by(Article.category)
        ).all()
    )
    return _template(request, "categories.html", page="categories", user=user, categories=categories, counts=counts)


@router.get("/deliveries", response_class=HTMLResponse)
def deliveries_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(_current),
    status: str = "",
    channel: str = "",
    page: int = 1,
):
    if not user:
        return RedirectResponse("/login?next=/deliveries", status_code=303)
    page = max(1, page)
    per_page = 30
    query = select(Delivery)
    if status:
        query = query.where(Delivery.status == status)
    if channel:
        query = query.where(Delivery.channel == channel)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    deliveries = db.scalars(query.order_by(Delivery.id.desc()).offset((page - 1) * per_page).limit(per_page)).all()
    briefings = {b.id: b for b in db.scalars(select(Briefing).where(Briefing.id.in_([d.briefing_id for d in deliveries]))).all()}
    return _template(
        request,
        "deliveries.html",
        page="deliveries",
        user=user,
        deliveries=deliveries,
        briefings=briefings,
        total=total,
        current_page=page,
        pages=max(1, (total + per_page - 1) // per_page),
        status=status,
        channel=channel,
        format_local=format_local,
    )


@router.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request, db: Session = Depends(get_db), user: User | None = Depends(_current), job: str = "", page: int = 1):
    if not user:
        return RedirectResponse("/login?next=/logs", status_code=303)
    page = max(1, page)
    per_page = 40
    query = select(JobRun)
    if job:
        query = query.where(JobRun.job == job)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    runs = db.scalars(query.order_by(JobRun.id.desc()).offset((page - 1) * per_page).limit(per_page)).all()
    audits = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(15)).all()
    return _template(
        request,
        "logs.html",
        page="logs",
        user=user,
        runs=runs,
        audits=audits,
        total=total,
        current_page=page,
        pages=max(1, (total + per_page - 1) // per_page),
        job=job,
        format_local=format_local,
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db), user: User | None = Depends(_current)):
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)
    prefs = get_preferences(db)
    recipients = db.scalars(select(Recipient).order_by(Recipient.id)).all()
    users = db.scalars(select(User).order_by(User.id)).all() if user.is_admin else []
    tokens = db.scalars(select(WebhookToken).order_by(WebhookToken.id.desc())).all() if user.is_admin else []
    return _template(
        request,
        "settings.html",
        page="settings",
        user=user,
        prefs=prefs,
        recipients=recipients,
        users=users,
        tokens=tokens,
        providers=notify.provider_status(),
        env_summary=_env_summary(),
        env_map={item["name"]: item for item in _env_summary()},
        slots=active_slots(prefs),
    )


def _env_summary() -> list[dict]:
    def state(value: bool, label_on: str, label_off: str) -> dict:
        return {"ok": value, "label": label_on if value else label_off}

    return [
        {"name": "Secret key", "ok": bool(settings.secret_key and len(settings.secret_key) >= 32),
         "label": "Persistent" if settings.secret_key and len(settings.secret_key) >= 32 else "Ephemeral (set SECRET_KEY)"},
        {"name": "Email delivery", "ok": notify.email_configured(),
         "label": "Configured" if notify.email_configured() else "Not configured"},
        {"name": "WhatsApp Cloud API", "ok": notify.whatsapp_configured(),
         "label": "Configured" if notify.whatsapp_configured() else "Not configured"},
        {"name": "WhatsApp opt-in", "ok": settings.whatsapp_opt_in_confirmed,
         "label": "Confirmed" if settings.whatsapp_opt_in_confirmed else "Not confirmed"},
        {"name": "AI summarisation", "ok": bool(settings.ai_provider and settings.ai_provider != "none" and settings.ai_api_key),
         "label": f"{settings.ai_provider} · {settings.ai_model}" if settings.ai_api_key else "Deterministic writer"},
        {"name": "Database", "ok": not settings.effective_database_url.startswith("sqlite"),
         "label": "PostgreSQL" if not settings.effective_database_url.startswith("sqlite") else "SQLite"},
        {"name": "Session cookies", "ok": settings.cookie_secure,
         "label": "Secure" if settings.cookie_secure else "HTTP only (dev)"},
    ]


# ===========================================================================
# Dashboard actions (HTML forms) — all require CSRF + editor role
# ===========================================================================
def _form_response(request: Request, message: str, ok: bool = True, redirect: str = "/dashboard"):
    """Small redirect-with-flash helper (avoids relying on JS)."""
    sep = "&" if "?" in redirect else "?"
    status = "ok" if ok else "error"
    from urllib.parse import quote

    return RedirectResponse(f"{redirect}{sep}flash={status}&msg={quote(message[:220])}", status_code=303)


@router.post("/actions/collect")
async def action_collect(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    redirect: str = Form("/dashboard"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    rate_limit(request, "action-collect", limit=6, window=300)
    result = await collect_and_enrich(trigger=f"manual:{user.email}")
    if result.get("ok") is False:
        return _form_response(request, f"Collection failed: {result.get('error', 'unknown error')}", ok=False, redirect=redirect)
    return _form_response(
        request,
        f"Collection complete: {result.get('new', 0)} new, {result.get('enriched', 0)} enriched, {result.get('failed_sources', 0)} feeds unavailable.",
        redirect=redirect,
    )


@router.post("/actions/deliver")
async def action_deliver(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    redirect: str = Form("/dashboard"),
    channels: str = Form("email,whatsapp"),
    slot_label: str = Form("On-Demand Intelligence Briefing"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    rate_limit(request, "action-deliver", limit=4, window=600)
    channel_list = [c.strip() for c in channels.split(",") if c.strip() in {"email", "whatsapp"}]
    result = await deliver_briefing(
        trigger=f"manual:{user.email}",
        slot_key="manual",
        slot_label=slot_label,
        channels=channel_list or None,
        force=True,
    )
    if result.get("skipped"):
        return _form_response(request, f"Briefing not sent: {result.get('reason')}", ok=False, redirect=redirect)
    email_status = (result.get("email") or {}).get("status", "n/a")
    wa_status = (result.get("whatsapp") or {}).get("status", "n/a")
    detail = (result.get("email") or {}).get("detail") or (result.get("whatsapp") or {}).get("detail") or ""
    ok = bool(result.get("ok"))
    message = f"Briefing {result.get('reference', '')} created ({result.get('story_count', 0)} stories). Email: {email_status}. WhatsApp: {wa_status}."
    if not ok and detail:
        message += f" {detail}"
    return _form_response(request, message, ok=ok, redirect=redirect)


@router.post("/actions/pause")
def action_pause(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    paused: str = Form("true"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    value = paused.lower() == "true"
    save_preferences(db, {"automation_paused": value})
    _audit(db, user.email, "automation_pause" if value else "automation_resume", f"paused={value}", request)
    return _form_response(
        request,
        "Automation paused. Scheduled briefings will be skipped until you resume." if value else "Automation resumed.",
        redirect="/dashboard",
    )


@router.post("/actions/preferences")
def action_preferences(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
    schedule_mode: str = Form("five"),
    min_score: str = Form("35"),
    max_stories: str = Form("8"),
    lookback_hours: str = Form("18"),
    collect_interval_minutes: str = Form("60"),
    email_recipient: str = Form(""),
    whatsapp_recipient: str = Form(""),
    recipient_name: str = Form(""),
    email_enabled: str = Form("off"),
    whatsapp_enabled: str = Form("off"),
    africa_boost: str = Form("off"),
    categories: list[str] = Form(default=[]),
    regions: list[str] = Form(default=[]),
    five_slots: str = Form(""),
    three_slots: str = Form(""),
):
    verify_csrf(request, csrf_token_value)
    updates: dict[str, Any] = {
        "schedule_mode": schedule_mode,
        "min_score": min_score,
        "max_stories": max_stories,
        "lookback_hours": lookback_hours,
        "collect_interval_minutes": collect_interval_minutes,
        "email_enabled": email_enabled == "on",
        "whatsapp_enabled": whatsapp_enabled == "on",
        "africa_boost": africa_boost == "on",
        "categories": categories,
        "regions": regions or ["Global", "Africa"],
    }
    if recipient_name:
        updates["recipient_name"] = recipient_name
    if email_recipient:
        updates["email_recipient"] = email_recipient
    if whatsapp_recipient:
        updates["whatsapp_recipient"] = whatsapp_recipient
    if five_slots:
        updates["five_slots"] = [s.strip() for s in five_slots.split(",") if s.strip()]
    if three_slots:
        updates["three_slots"] = [s.strip() for s in three_slots.split(",") if s.strip()]
    try:
        prefs = save_preferences(db, updates)
    except PreferenceError as exc:
        return _form_response(request, f"Settings not saved: {exc}", ok=False, redirect="/settings")
    _audit(db, user.email, "preferences_update", json.dumps({k: v for k, v in updates.items() if k != "csrf_token_value"}), request)
    from app.scheduler import reschedule_collection

    reschedule_collection(prefs.get("collect_interval_minutes", 60))
    return _form_response(request, "Settings saved and the schedule has been recalculated.", redirect="/settings")


@router.post("/actions/source")
def action_source(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
    action: str = Form("save"),
    source_id: str = Form(""),
    name: str = Form(""),
    feed_url: str = Form(""),
    website_url: str = Form(""),
    category: str = Form("business"),
    region: str = Form("Global"),
    credibility: str = Form("75"),
):
    verify_csrf(request, csrf_token_value)
    redirect = "/sources"

    if action == "toggle" and source_id:
        source = db.get(Source, int(source_id)) if source_id.isdigit() else None
        if not source:
            return _form_response(request, "Source not found", ok=False, redirect=redirect)
        source.enabled = not source.enabled
        db.commit()
        _audit(db, user.email, "source_toggle", f"{source.name} -> {source.enabled}", request)
        return _form_response(request, f"{source.name} {'enabled' if source.enabled else 'disabled'}.", redirect=redirect)

    if action == "delete" and source_id:
        source = db.get(Source, int(source_id)) if source_id.isdigit() else None
        if not source:
            return _form_response(request, "Source not found", ok=False, redirect=redirect)
        source.enabled = False
        db.commit()
        _audit(db, user.email, "source_disable", source.name, request)
        return _form_response(request, f"{source.name} disabled (articles retained for history).", redirect=redirect)

    from app.sources_seed import resolve_feed_input

    feed_url = resolve_feed_input(feed_url)
    if not re.match(r"^https?://[^\s]+$", feed_url):
        return _form_response(request, "A valid http(s) feed URL is required", ok=False, redirect=redirect)
    if source_id and source_id.isdigit():
        source = db.get(Source, int(source_id))
        if not source:
            return _form_response(request, "Source not found", ok=False, redirect=redirect)
    else:
        if db.scalar(select(Source).where(Source.feed_url == feed_url)):
            return _form_response(request, "That feed already exists", ok=False, redirect=redirect)
        source = Source(name=name.strip()[:160] or feed_url[:60], feed_url=feed_url)
        db.add(source)
    source.feed_url = feed_url
    source.name = (name.strip() or source.name)[:160]
    source.website_url = website_url.strip()[:600]
    source.category = category if category in CATEGORY_BY_SLUG else "business"
    source.region = region if region in {"Global", "Africa"} else "Global"
    try:
        source.credibility = max(0.0, min(float(credibility), 100.0))
    except ValueError:
        source.credibility = 75.0
    db.commit()
    _audit(db, user.email, "source_save", f"{source.name} <{source.feed_url}>", request)
    return _form_response(request, f"Source '{source.name}' saved.", redirect=redirect)


@router.post("/actions/test-source")
async def action_test_source(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    feed_url: str = Form(""),
    user: User = Depends(require_editor),
):
    verify_csrf(request, csrf_token_value)
    rate_limit(request, "test-source", limit=12, window=300)
    from app.sources_seed import resolve_feed_input

    candidate = resolve_feed_input(feed_url)
    if not re.match(r"^https?://[^\s]+$", candidate):
        return JSONResponse({"ok": False, "error": "Invalid URL"}, status_code=400)
    result = await test_source(candidate[:600])
    result["resolved_url"] = candidate
    return JSONResponse(result)


@router.post("/actions/category")
def action_category(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
    category_id: str = Form(""),
    enabled: str = Form("on"),
):
    verify_csrf(request, csrf_token_value)
    if not category_id.isdigit():
        return _form_response(request, "Invalid category", ok=False, redirect="/categories")
    category = db.get(Category, int(category_id))
    if not category:
        return _form_response(request, "Category not found", ok=False, redirect="/categories")
    category.enabled = enabled == "on"
    db.commit()
    _audit(db, user.email, "category_toggle", f"{category.slug}={category.enabled}", request)
    return _form_response(request, f"{category.name} {'enabled' if category.enabled else 'disabled'}.", redirect="/categories")


@router.post("/actions/recipient")
def action_recipient(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
    recipient_id: str = Form(""),
    name: str = Form(""),
    channel: str = Form("email"),
    address: str = Form(""),
    enabled: str = Form("on"),
):
    verify_csrf(request, csrf_token_value)
    if channel not in {"email", "whatsapp"}:
        return _form_response(request, "Invalid channel", ok=False, redirect="/settings")
    if channel == "email" and not validate_email(address):
        return _form_response(request, "Enter a valid email address", ok=False, redirect="/settings")
    if channel == "whatsapp":
        address = normalise_phone(address)
        if not 8 <= len(address) <= 15:
            return _form_response(request, "Enter a WhatsApp number in international format", ok=False, redirect="/settings")
    if recipient_id.isdigit():
        recipient = db.get(Recipient, int(recipient_id))
        if not recipient:
            return _form_response(request, "Recipient not found", ok=False, redirect="/settings")
    else:
        recipient = Recipient(name=name[:120] or "Recipient", channel=channel, address=address)
        db.add(recipient)
    recipient.name = name[:120] or recipient.name
    recipient.channel = channel
    recipient.address = address
    recipient.enabled = enabled == "on"
    db.commit()
    _audit(db, user.email, "recipient_save", f"{channel}:{notify.mask_recipient(address)}", request)
    return _form_response(request, "Recipient saved.", redirect="/settings")


@router.post("/actions/recipient-delete")
def action_recipient_delete(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    recipient_id: str = Form(""),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    if recipient_id.isdigit():
        recipient = db.get(Recipient, int(recipient_id))
        if recipient:
            db.delete(recipient)
            db.commit()
            _audit(db, user.email, "recipient_delete", recipient.address, request)
    return _form_response(request, "Recipient removed.", redirect="/settings")


@router.post("/actions/test-email")
async def action_test_email(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    to: str = Form(""),
    user: User = Depends(require_editor),
):
    verify_csrf(request, csrf_token_value)
    rate_limit(request, "test-email", limit=5, window=600)
    if not notify.email_configured():
        return JSONResponse({"ok": False, "status": "unconfigured", "detail": notify.provider_status()["email"]["detail"]}, status_code=400)
    recipient = to.strip() or settings.default_email_recipient
    if not validate_email(recipient):
        return JSONResponse({"ok": False, "detail": "Invalid recipient email"}, status_code=400)
    from app.services.composer import render_test_email

    html, text = render_test_email(user.name.split()[0], settings.public_base_url)
    result = await notify.send_email(recipient, "Western Heights News | Delivery test", html, text, attempts=1)
    return JSONResponse(
        {"ok": result.ok, "status": result.status, "provider": result.provider, "message_id": result.message_id, "detail": result.detail},
        status_code=200 if result.ok else 400,
    )


@router.post("/actions/test-whatsapp")
async def action_test_whatsapp(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    to: str = Form(""),
    user: User = Depends(require_editor),
):
    verify_csrf(request, csrf_token_value)
    rate_limit(request, "test-whatsapp", limit=3, window=900)
    if not notify.whatsapp_configured():
        return JSONResponse({"ok": False, "status": "unconfigured", "detail": notify.provider_status()["whatsapp"]["detail"]}, status_code=400)
    if not settings.whatsapp_opt_in_confirmed:
        return JSONResponse(
            {"ok": False, "status": "skipped", "detail": "Set WHATSAPP_OPT_IN_CONFIRMED=true once the recipient has opted in."},
            status_code=400,
        )
    recipient = normalise_phone(to) or settings.default_whatsapp_recipient
    body = (
        "*Western Heights News* — delivery test\n\n"
        "Hello Darlingtone, this is a live WhatsApp delivery test from your Technology & ICT "
        "News Intelligence Agent. If you can read this, the Cloud API channel is working.\n\n"
        f"Sent {format_local(utcnow())} CAT"
    )
    result = await notify.send_whatsapp(recipient, body, recipient_name=user.name.split()[0])
    return JSONResponse(
        {"ok": result.ok, "status": result.status, "provider": result.provider, "message_id": result.message_id, "detail": result.detail},
        status_code=200 if result.ok else 400,
    )


@router.post("/actions/briefing-redeliver")
async def action_briefing_redeliver(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    briefing_id: str = Form(""),
    channel: str = Form("email"),
    user: User = Depends(require_editor),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    rate_limit(request, "redeliver", limit=6, window=600)
    if not briefing_id.isdigit():
        return _form_response(request, "Invalid briefing", ok=False, redirect="/briefings")
    briefing = db.get(Briefing, int(briefing_id))
    if not briefing:
        return _form_response(request, "Briefing not found", ok=False, redirect="/briefings")
    prefs = get_preferences(db)
    delivery = Delivery(briefing_id=briefing.id, channel=channel, recipient="", status="sending")
    db.add(delivery)
    db.commit()
    if channel == "email":
        recipient = prefs.get("email_recipient", settings.default_email_recipient)
        delivery.recipient = recipient
        result = await notify.send_email(recipient, briefing.subject, briefing.html_body, briefing.text_body)
    else:
        recipient = prefs.get("whatsapp_recipient", settings.default_whatsapp_recipient)
        delivery.recipient = recipient
        if not settings.whatsapp_opt_in_confirmed:
            delivery.status = "skipped"
            delivery.error = "WhatsApp opt-in not confirmed"
            db.commit()
            return _form_response(request, "WhatsApp delivery skipped: opt-in not confirmed.", ok=False, redirect=f"/briefings/{briefing.id}")
        result = await notify.send_whatsapp(recipient, briefing.whatsapp_text, recipient_name=prefs.get("recipient_name", ""))
    delivery.attempts = 1
    delivery.provider = result.provider
    delivery.provider_message_id = result.message_id
    delivery.provider_response = result.response or {"detail": result.detail}
    delivery.status = result.status
    delivery.error = "" if result.ok else result.detail[:2000]
    delivery.sent_at = utcnow() if result.ok else None
    db.commit()
    _audit(db, user.email, "briefing_redeliver", f"{briefing.reference} via {channel}: {result.status}", request)
    return _form_response(
        request,
        f"Re-delivery via {channel}: {result.status}. {result.detail}",
        ok=result.ok,
        redirect=f"/briefings/{briefing.id}",
    )


@router.post("/actions/account")
def action_account(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
    name: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    rate_limit(request, "account", limit=6, window=600)
    changed = False
    if new_password:
        problems = password_problems(new_password)
        if problems:
            return _form_response(request, "Password must contain " + ", ".join(problems), ok=False, redirect="/settings")
        if new_password != confirm_password:
            return _form_response(request, "New passwords do not match", ok=False, redirect="/settings")
        if not verify_password(current_password, user.password_hash):
            return _form_response(request, "Current password is incorrect", ok=False, redirect="/settings")
        user.password_hash = hash_password(new_password)
        changed = True
    if name.strip():
        user.name = name.strip()[:120]
    db.commit()
    _audit(db, user.email, "account_update", "password changed" if changed else "profile updated", request)
    return _form_response(request, "Account updated." + (" Password changed." if changed else ""), redirect="/settings")


@router.post("/actions/user")
def action_user(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    user_id: str = Form(""),
    action: str = Form(""),
    role: str = Form(""),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    target = db.get(User, int(user_id)) if user_id.isdigit() else None
    if not target:
        return _form_response(request, "User not found", ok=False, redirect="/settings")
    if action == "deactivate":
        if target.id == admin.id:
            return _form_response(request, "You cannot deactivate your own account", ok=False, redirect="/settings")
        target.is_active = not target.is_active
        db.commit()
        _audit(db, admin.email, "user_toggle", f"{target.email}={target.is_active}", request)
        return _form_response(request, f"{target.email} {'activated' if target.is_active else 'deactivated'}.", redirect="/settings")
    if action == "revoke_sessions":
        db.query(SessionRecord).filter(SessionRecord.user_id == target.id).update({"revoked": True})
        db.commit()
        _audit(db, admin.email, "sessions_revoked", target.email, request)
        return _form_response(request, f"All sessions for {target.email} revoked.", redirect="/settings")
    if action == "role":
        if role not in {r.value for r in Role}:
            return _form_response(request, "Unknown role", ok=False, redirect="/settings")
        if target.id == admin.id:
            return _form_response(request, "You cannot change your own role", ok=False, redirect="/settings")
        previous = target.role
        target.role = role
        db.commit()
        _audit(db, admin.email, "user_role", f"{target.email}: {previous} -> {role}", request)
        return _form_response(request, f"{target.email} is now {role}.", redirect="/settings")
    return _form_response(request, "Unknown action", ok=False, redirect="/settings")


@router.post("/actions/user-create")
def action_user_create(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    role: str = Form("editor"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    if role not in {r.value for r in Role}:
        return _form_response(request, "Invalid role", ok=False, redirect="/settings")
    email_clean = email.strip().lower()
    if not validate_email(email_clean):
        return _form_response(request, "Enter a valid email address", ok=False, redirect="/settings")
    problems = password_problems(password)
    if problems:
        return _form_response(request, "Password must contain " + ", ".join(problems), ok=False, redirect="/settings")
    if db.scalar(select(User).where(User.email == email_clean)):
        return _form_response(request, "That email already has an account", ok=False, redirect="/settings")
    db.add(User(name=name.strip()[:120] or "Team member", email=email_clean, password_hash=hash_password(password), role=role, is_active=True))
    db.commit()
    _audit(db, admin.email, "user_create", f"{email_clean} as {role}", request)
    return _form_response(request, f"Account created for {email_clean}.", redirect="/settings")


@router.post("/actions/token")
def action_token(
    request: Request,
    csrf_token_value: str = Form("", alias="csrf_token"),
    action: str = Form("create"),
    token_id: str = Form(""),
    label: str = Form("External scheduler"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf_token_value)
    if action == "revoke" and token_id.isdigit():
        record = db.get(WebhookToken, int(token_id))
        if record:
            record.active = False
            db.commit()
            _audit(db, admin.email, "webhook_token_revoke", record.label, request)
        return _form_response(request, "Automation token revoked.", redirect="/settings")
    record = WebhookToken(label=label[:120] or "External scheduler", token=secrets.token_urlsafe(32))
    record.token_hash = token_digest(record.token)
    db.add(record)
    db.commit()
    _audit(db, admin.email, "webhook_token_create", record.label, request)
    return _form_response(
        request,
        f"Automation token created — copy it now, it is shown only once: {record.token}",
        redirect="/settings",
    )


@router.get("/exports/briefings.csv")
def export_briefings(db: Session = Depends(get_db), user: User = Depends(require_editor)):
    import csv

    rows = db.scalars(select(Briefing).order_by(Briefing.id.desc()).limit(500)).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["reference", "subject", "kind", "status", "stories", "created_at_utc"])
    for briefing in rows:
        writer.writerow([briefing.reference, briefing.subject, briefing.kind, briefing.status, briefing.story_count, briefing.created_at.isoformat()])
    return Response(
        buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=briefings.csv"},
    )


@router.get("/exports/deliveries.csv")
def export_deliveries(db: Session = Depends(get_db), user: User = Depends(require_editor)):
    import csv

    rows = db.scalars(select(Delivery).order_by(Delivery.id.desc()).limit(1000)).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "briefing_id", "channel", "recipient_masked", "status", "provider", "message_id", "attempts", "error", "sent_at_utc"])
    for delivery in rows:
        writer.writerow([
            delivery.id,
            delivery.briefing_id,
            delivery.channel,
            notify.mask_recipient(delivery.recipient),
            delivery.status,
            delivery.provider,
            delivery.provider_message_id,
            delivery.attempts,
            delivery.error[:300],
            delivery.sent_at.isoformat() if delivery.sent_at else "",
        ])
    return Response(
        buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=deliveries.csv"},
    )


# ===========================================================================
# JSON API (session-authenticated; used by the dashboard)
# ===========================================================================
def _article_json(article: Article, *, include_body: bool = False) -> dict:
    payload = story_payload(article)
    payload["fetched_at"] = article.fetched_at.isoformat() if article.fetched_at else None
    payload["score_breakdown"] = article.score_breakdown or {}
    payload["verification"] = article.verification or {}
    payload["used_count"] = article.used_count
    payload["last_used_at"] = article.last_used_at.isoformat() if article.last_used_at else None
    payload["is_african"] = article.is_african
    if include_body:
        payload["summary_raw"] = article.summary_raw
        payload["content_excerpt"] = article.content_excerpt
        payload["author"] = article.author
    return payload


@api_router.get("/me")
def api_me(user: User = Depends(require_user)):
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "can_edit": user.can_edit}


@api_router.get("/summary")
def api_summary(db: Session = Depends(get_db), user: User = Depends(require_user)):
    prefs = get_preferences(db)
    stats = dashboard_stats(db, prefs)
    return {
        "totals": stats["totals"],
        "by_category": [
            {"slug": row["slug"], "name": CATEGORY_BY_SLUG.get(row["slug"], {}).get("name", row["slug"]), "count": row["count"]}
            for row in stats["by_category"]
        ],
        "delivery_series": stats["delivery_series"],
        "collection_series": stats["collection_series"],
        "upcoming": [
            {"slot": s["slot"], "label": s["label"], "local": s["local_datetime"].strftime("%a %d %b %H:%M"), "utc": s["utc_datetime"].isoformat()}
            for s in next_slots(prefs, count=5)
        ],
        "preferences": {
            "schedule_mode": prefs["schedule_mode"],
            "automation_paused": prefs["automation_paused"],
            "email_enabled": prefs["email_enabled"],
            "whatsapp_enabled": prefs["whatsapp_enabled"],
        },
    }


@api_router.get("/articles")
def api_articles(
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
    q: str = "",
    category: str = "",
    priority: str = "",
    africa: bool | None = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    query = select(Article).where(Article.is_duplicate.is_(False))
    if q:
        needle = f"%{q[:120]}%"
        query = query.where(or_(Article.title.ilike(needle), Article.summary_raw.ilike(needle)))
    if category:
        query = query.where(Article.category == category)
    if priority:
        query = query.where(Article.priority == priority)
    ids = [s.id for s in db.scalars(select(Source)).all() if africa is not None and (s.region == "Africa") == africa]
    if africa is not None:
        query = query.where(Article.source_id.in_(ids or [-1]))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    articles = db.scalars(query.order_by(Article.score.desc(), Article.fetched_at.desc()).offset(offset).limit(limit)).all()
    return {"total": total, "items": [_article_json(a) for a in articles]}


@api_router.get("/articles/{article_id}")
def api_article(article_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(404, "Article not found")
    data = _article_json(article, include_body=True)
    corroborating = find_corroborating_articles(db, title=article.title, url=article.url, exclude_id=article.id)
    data["related"] = [{"title": c.title, "url": c.url, "source": c.source.name if c.source else ""} for c in corroborating]
    return data


@api_router.post("/articles/{article_id}/enrich")
async def api_article_enrich(article_id: int, db: Session = Depends(get_db), user: User = Depends(require_editor)):
    article = db.get(Article, article_id)
    if not article:
        raise HTTPException(404, "Article not found")
    await enrich_article(db, article)
    db.commit()
    return {"ok": True, "article": _article_json(article, include_body=True)}


@api_router.get("/briefings")
def api_briefings(db: Session = Depends(get_db), user: User = Depends(require_user), limit: int = Query(20, ge=1, le=100), offset: int = 0):
    total = db.scalar(select(func.count(Briefing.id))) or 0
    briefings = db.scalars(select(Briefing).order_by(Briefing.id.desc()).offset(offset).limit(limit)).all()
    return {"total": total, "items": [briefing_summary(b) for b in briefings]}


@api_router.get("/briefings/{briefing_id}")
def api_briefing(briefing_id: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    briefing = db.get(Briefing, briefing_id)
    if not briefing:
        raise HTTPException(404, "Briefing not found")
    data = briefing_summary(briefing)
    data["whatsapp_text"] = briefing.whatsapp_text
    data["text_body"] = briefing.text_body
    return data


@api_router.post("/collect")
async def api_collect(request: Request, user: User = Depends(require_editor)):
    rate_limit(request, "api-collect", limit=6, window=300)
    result = await collect_and_enrich(trigger=f"api:{user.email}")
    return result


@api_router.post("/deliver")
async def api_deliver(request: Request, user: User = Depends(require_editor)):
    rate_limit(request, "api-deliver", limit=4, window=600)
    payload = {}
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    channels = payload.get("channels")
    if channels is not None and (not isinstance(channels, list) or not set(channels) <= {"email", "whatsapp"}):
        raise HTTPException(400, "channels must be a subset of ['email','whatsapp']")
    result = await deliver_briefing(
        trigger=f"api:{user.email}",
        slot_key="manual",
        slot_label=str(payload.get("label", "On-Demand Intelligence Briefing"))[:80],
        channels=channels,
        max_stories=int(payload["max_stories"]) if str(payload.get("max_stories", "")).isdigit() else None,
        min_score=float(payload["min_score"]) if isinstance(payload.get("min_score"), (int, float)) else None,
        force=True,
    )
    return result


@api_router.get("/sources")
def api_sources(db: Session = Depends(get_db), user: User = Depends(require_user)):
    sources = db.scalars(select(Source).order_by(Source.name)).all()
    return {
        "items": [
            {
                "id": s.id,
                "name": s.name,
                "feed_url": s.feed_url,
                "website_url": s.website_url,
                "category": s.category,
                "region": s.region,
                "credibility": s.credibility,
                "enabled": s.enabled,
                "health": source_health(s),
                "last_success_at": s.last_success_at.isoformat() if s.last_success_at else None,
                "last_error": s.last_error,
                "total_fetched": s.total_fetched,
            }
            for s in sources
        ]
    }


@api_router.post("/sources/{source_id}/toggle")
def api_source_toggle(source_id: int, db: Session = Depends(get_db), user: User = Depends(require_editor)):
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(404, "Source not found")
    source.enabled = not source.enabled
    db.commit()
    return {"ok": True, "enabled": source.enabled}


@api_router.get("/deliveries")
def api_deliveries(
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
    status: str = "",
    channel: str = "",
    limit: int = Query(50, ge=1, le=200),
):
    query = select(Delivery)
    if status:
        query = query.where(Delivery.status == status)
    if channel:
        query = query.where(Delivery.channel == channel)
    rows = db.scalars(query.order_by(Delivery.id.desc()).limit(limit)).all()
    return {
        "items": [
            {
                "id": d.id,
                "briefing_id": d.briefing_id,
                "channel": d.channel,
                "recipient": notify.mask_recipient(d.recipient),
                "status": d.status,
                "provider": d.provider,
                "message_id": d.provider_message_id,
                "attempts": d.attempts,
                "error": d.error,
                "created_at": d.created_at.isoformat(),
                "sent_at": d.sent_at.isoformat() if d.sent_at else None,
            }
            for d in rows
        ]
    }


@api_router.get("/jobs")
def api_jobs(db: Session = Depends(get_db), user: User = Depends(require_user), limit: int = Query(40, ge=1, le=200)):
    jobs = db.scalars(select(JobRun).order_by(JobRun.id.desc()).limit(limit)).all()
    return {
        "items": [
            {
                "id": j.id,
                "job": j.job,
                "trigger": j.trigger,
                "status": j.status,
                "detail": j.detail,
                "stats": j.stats,
                "started_at": j.started_at.isoformat(),
                "duration_ms": j.duration_ms,
            }
            for j in jobs
        ]
    }


@api_router.post("/preferences")
def api_preferences(payload: dict = Body(...), db: Session = Depends(get_db), user: User = Depends(require_editor)):
    try:
        prefs = save_preferences(db, payload)
    except PreferenceError as exc:
        raise HTTPException(400, str(exc))
    from app.scheduler import reschedule_collection

    reschedule_collection(prefs.get("collect_interval_minutes", 60))
    _audit(db, user.email, "preferences_api", json.dumps(payload)[:1000])
    return prefs


@api_router.get("/schedule")
def api_schedule(db: Session = Depends(get_db), user: User = Depends(require_user)):
    prefs = get_preferences(db)
    from app.scheduler import scheduler_status

    return {
        "timezone": settings.site_timezone,
        "mode": prefs["schedule_mode"],
        "slots": active_slots(prefs),
        "upcoming": [
            {"slot": s["slot"], "label": s["label"], "local": s["local_datetime"].strftime("%a %d %b %H:%M"), "utc": s["utc_datetime"].isoformat()}
            for s in next_slots(prefs, count=8)
        ],
        "today": [
            {"slot": s["slot"], "label": s["label"], "local": s["local_datetime"].strftime("%H:%M"), "utc": s["utc_datetime"].isoformat()}
            for s in slots_for_day(prefs, local_now())
        ],
        "scheduler": scheduler_status(),
    }


@api_router.get("/slots")
def api_slots(db: Session = Depends(get_db), user: User = Depends(require_user), limit: int = Query(30, ge=1, le=100)):
    slots = db.scalars(select(DeliverySlot).order_by(DeliverySlot.id.desc()).limit(limit)).all()
    return {
        "items": [
            {
                "id": s.id,
                "slot_key": s.slot_key,
                "label": s.label,
                "status": s.status,
                "briefing_id": s.briefing_id,
                "error": s.error,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "finished_at": s.finished_at.isoformat() if s.finished_at else None,
            }
            for s in slots
        ]
    }


@api_router.get("/providers")
def api_providers(user: User = Depends(require_user)):
    return notify.provider_status()


class DeliverRequestBody(BaseModel):
    label: str = "On-Demand Intelligence Briefing"
    channels: list[Literal["email", "whatsapp"]] | None = None
    max_stories: int | None = Field(default=None, ge=1, le=20)
    min_score: float | None = Field(default=None, ge=0, le=100)


# ===========================================================================
# External scheduler webhook (bearer token) — for Render/cron fallbacks
# ===========================================================================
_WEBHOOK_TASKS: dict[str, asyncio.Task] = {}


def _webhook_running() -> list[str]:
    return [name for name, task in _WEBHOOK_TASKS.items() if not task.done()]


async def _start_background_trigger(action: str) -> dict:
    """Start a trigger cycle without blocking the HTTP caller."""
    running = _webhook_running()
    if running:
        return {"ok": True, "accepted": False, "running": running, "detail": "A cycle is already running."}
    if action == "collect":
        coro = collect_and_enrich(trigger="webhook-background")
    elif action == "deliver":
        coro = deliver_briefing(trigger="webhook-background", slot_key="manual", force=True)
    elif action == "slot":
        from app.services.pipeline import check_and_run_due_slots

        coro = check_and_run_due_slots(trigger="webhook-background")
    else:
        async def _both() -> dict:
            await collect_and_enrich(trigger="webhook-background")
            return await deliver_briefing(trigger="webhook-background", slot_key="manual", force=True)

        coro = _both()

    def _log_failure(task: asyncio.Task) -> None:
        _WEBHOOK_TASKS.pop(action, None)
        if task.cancelled():
            return
        exc = task.exception()
        if exc:
            logging.getLogger("whn").error("Background webhook %s failed: %s", action, exc)

    task = asyncio.create_task(coro, name=f"webhook-{action}")
    _WEBHOOK_TASKS[action] = task
    task.add_done_callback(_log_failure)
    return {"ok": True, "accepted": True, "action": action, "detail": "Cycle started; check the dashboard for results."}


@api_router.post("/trigger/{action}")
async def api_trigger(action: str, request: Request, db: Session = Depends(get_db)):
    """Machine-to-machine trigger used when the internal scheduler is off.

    Authenticate with ``Authorization: Bearer <automation token>`` created in
    Settings, or with ``HEALTH_TOKEN``. Idempotent for the ``slot`` action.
    """
    allowed_actions = {"collect_deliver", "collect", "deliver", "slot"}
    if action not in allowed_actions:
        raise HTTPException(404, "Unknown action")
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "Bearer token required")
    token = header.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(401, "Bearer token required")

    valid = False
    if settings.health_token and secrets.compare_digest(token, settings.health_token):
        valid = True
    else:
        for record in db.scalars(select(WebhookToken).where(WebhookToken.active.is_(True))).all():
            if secrets.compare_digest(token, record.token):
                if not record.token_hash:
                    record.token_hash = token_digest(record.token)
                record.last_used_at = utcnow()
                db.commit()
                valid = True
                break
    if not valid:
        raise HTTPException(401, "Invalid automation token")

    # Background mode: acknowledge immediately and run the cycle in-process.
    # A cron caller therefore never holds a connection open long enough to hit
    # its own timeout; the work is still logged and visible on the dashboard.
    if request.query_params.get("mode", "").lower() == "background":
        accepted = await _start_background_trigger(action)
        return JSONResponse(accepted, status_code=202)

    prefs = get_preferences(db)
    if action == "collect":
        return await collect_and_enrich(trigger="webhook")
    if action == "deliver":
        return await deliver_briefing(trigger="webhook", slot_key="manual", slot_label="Scheduled Intelligence Briefing", force=True)
    if action == "slot":
        from app.services.pipeline import check_and_run_due_slots

        outcomes = await check_and_run_due_slots(trigger="webhook")
        return {"ok": True, "outcomes": outcomes, "mode": prefs.get("schedule_mode")}
    # collect_deliver
    collect_result = await collect_and_enrich(trigger="webhook")
    deliver_result = await deliver_briefing(trigger="webhook", slot_key="manual", slot_label="Scheduled Intelligence Briefing", force=True)
    return {"ok": deliver_result.get("ok", False), "collect": collect_result, "deliver": deliver_result}
