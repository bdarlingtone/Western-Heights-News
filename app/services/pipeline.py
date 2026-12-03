"""The agent's operational pipeline.

DISCOVER → COLLECT → VERIFY → ANALYSE → CLASSIFY → RANK → SUMMARISE →
FORMAT → DISTRIBUTE → LOG

Every public coroutine is safe to invoke from the scheduler, the dashboard
or the external webhook, and every run is recorded in ``job_runs``.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import session_scope
from app.models import (
    Article,
    Briefing,
    BriefingStatus,
    Delivery,
    DeliveryChannel,
    DeliverySlot,
    DeliveryStatus,
    JobRun,
    SlotStatus,
    Source,
    utcnow,
)
from app.services import notify
from app.services.collector import run_collection
from app.services.composer import compose_briefing, mark_articles_used
from app.services.extract import enrich_pending
from app.services.preferences import get_preferences, is_due, active_slots
from app.sources_seed import BUILTIN_SOURCES, DISCOVERED_SOURCES

logger = logging.getLogger(__name__)

_lock = asyncio.Lock()  # serialises briefing runs inside one process


# ---------------------------------------------------------------------------
# Job logging helpers
# ---------------------------------------------------------------------------
def start_job(db: Session, job: str, trigger: str = "scheduler") -> JobRun:
    run = JobRun(job=job, trigger=trigger, status="running", started_at=utcnow())
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def finish_job(db: Session, run: JobRun, status: str, detail: str = "", stats: dict | None = None) -> None:
    run.status = status
    run.detail = detail[:4000]
    run.stats = stats or {}
    run.finished_at = utcnow()
    run.started_at = run.started_at or utcnow()
    run.duration_ms = int((run.finished_at - run.started_at).total_seconds() * 1000)
    db.commit()


async def _run_with_log(job: str, trigger: str, coro_factory) -> dict:
    """Execute a pipeline step inside a logged job record."""
    with session_scope() as db:
        run = start_job(db, job, trigger)
        run_id = run.id
    try:
        stats = await coro_factory()
        with session_scope() as db:
            run = db.get(JobRun, run_id)
            if run:
                finish_job(db, run, "success", stats.get("detail", ""), {k: v for k, v in stats.items() if k != "detail"})
        return stats
    except Exception as exc:
        logger.exception("Job %s failed", job)
        with session_scope() as db:
            run = db.get(JobRun, run_id)
            if run:
                finish_job(db, run, "failed", f"{exc.__class__.__name__}: {exc}")
        await notify_admin_failure(f"The {job} job failed: {exc.__class__.__name__}: {exc}")
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# Pipeline stages
# ---------------------------------------------------------------------------
async def collect_and_enrich(trigger: str = "scheduler", *, source_ids: list[int] | None = None) -> dict:
    async def work() -> dict:
        with session_scope() as db:
            stats = await run_collection(db, source_ids=source_ids)
        with session_scope() as db:
            enriched = await enrich_pending(db, limit=18)
        summary = {
            "ok": True,
            "new": stats.get("new", 0),
            "duplicates": stats.get("duplicates", 0),
            "failed_sources": stats.get("failed", 0),
            "sources": stats.get("sources", 0),
            "enriched": enriched.get("enriched", 0),
            "ai_summaries": enriched.get("ai", 0),
            "detail": (
                f"{stats.get('new', 0)} new articles from {stats.get('sources', 0)} sources "
                f"({stats.get('failed', 0)} feeds unavailable); {enriched.get('enriched', 0)} enriched."
            ),
        }
        return summary

    return await _run_with_log("collect", trigger, work)


async def deliver_briefing(
    trigger: str = "scheduler",
    *,
    slot_key: str = "manual",
    slot_label: str | None = None,
    channels: list[str] | None = None,
    max_stories: int | None = None,
    min_score: float | None = None,
    lookback_hours: int | None = None,
    categories: list[str] | None = None,
    force: bool = False,
    allow_repeats: bool = False,
    daily_digest: bool = False,
) -> dict:
    """Compose and deliver a briefing. Returns per-channel delivery results."""
    async with _lock:
        with session_scope() as db:
            prefs = get_preferences(db)

        if prefs.get("automation_paused") and not force:
            return {"ok": False, "skipped": True, "reason": "Automation is paused"}

        channels = channels or [c for c, enabled in (
            (DeliveryChannel.EMAIL.value, prefs.get("email_enabled", True)),
            (DeliveryChannel.WHATSAPP.value, prefs.get("whatsapp_enabled", True)),
        ) if enabled]
        if not channels:
            return {"ok": False, "skipped": True, "reason": "Both delivery channels are disabled"}

        async def work() -> dict:
            with session_scope() as db:
                db_prefs = get_preferences(db)
                briefing = await compose_briefing(
                    db,
                    prefs=db_prefs,
                    kind=slot_label or "Technology Briefing",
                    slot_key=slot_key,
                    max_stories=max_stories,
                    min_score=min_score,
                    lookback_hours=lookback_hours,
                    categories=categories,
                    allow_repeats=allow_repeats,
                    daily_digest=daily_digest,
                )
                briefing_id = briefing.id

            results: dict[str, dict] = {"email": None, "whatsapp": None}
            with session_scope() as db:
                briefing = db.get(Briefing, briefing_id)
                email_to = db_prefs.get("email_recipient") or settings.default_email_recipient
                wa_to = db_prefs.get("whatsapp_recipient") or settings.default_whatsapp_recipient

                if DeliveryChannel.EMAIL.value in channels:
                    delivery = Delivery(briefing_id=briefing.id, channel="email", recipient=email_to, status=DeliveryStatus.SENDING.value)
                    db.add(delivery)
                    db.commit()
                    result = await notify.send_email(email_to, briefing.subject, briefing.html_body, briefing.text_body)
                    _apply_result(db, delivery, result)
                    results["email"] = _result_dict(result)
                else:
                    results["email"] = {"status": "skipped", "detail": "Email channel disabled"}

                if DeliveryChannel.WHATSAPP.value in channels:
                    if not settings.whatsapp_opt_in_confirmed:
                        delivery = Delivery(
                            briefing_id=briefing.id,
                            channel="whatsapp",
                            recipient=wa_to,
                            status=DeliveryStatus.SKIPPED.value,
                            error="WHATSAPP_OPT_IN_CONFIRMED is not set; recipient opt-in must be confirmed before sending.",
                        )
                        db.add(delivery)
                        db.commit()
                        results["whatsapp"] = {"status": "skipped", "detail": delivery.error}
                    else:
                        delivery = Delivery(briefing_id=briefing.id, channel="whatsapp", recipient=wa_to, status=DeliveryStatus.SENDING.value)
                        db.add(delivery)
                        db.commit()
                        result = await notify.send_whatsapp(
                            wa_to, briefing.whatsapp_text, recipient_name=db_prefs.get("recipient_name", "")
                        )
                        _apply_result(db, delivery, result)
                        results["whatsapp"] = _result_dict(result)
                else:
                    results["whatsapp"] = {"status": "skipped", "detail": "WhatsApp channel disabled"}

                briefing = db.get(Briefing, briefing_id)
                _finalise_briefing(db, briefing, results)
                if (results["email"] or {}).get("status") in {"sent"} or (results["whatsapp"] or {}).get("status") in {"sent"}:
                    mark_articles_used(db, briefing)
                db.commit()

                stats = {
                    "ok": any((r or {}).get("status") == "sent" for r in results.values()),
                    "briefing_id": briefing.id,
                    "reference": briefing.reference,
                    "subject": briefing.subject,
                    "story_count": briefing.story_count,
                    "email": results["email"],
                    "whatsapp": results["whatsapp"],
                    "detail": f"Briefing {briefing.reference} — {briefing.story_count} stories; "
                    f"email {results['email'].get('status')}, WhatsApp {results['whatsapp'].get('status')}",
                }

            # Alert the administrator when every configured channel failed.
            if all((r or {}).get("status") in {"failed", "unconfigured"} for r in results.values()):
                await notify_admin_failure(
                    f"Briefing {stats['reference']} could not be delivered on any channel: "
                    f"email={results['email'].get('status')} whatsapp={results['whatsapp'].get('status')}"
                )
            return stats

        return await _run_with_log("deliver", trigger, work)


def _result_dict(result: notify.SendResult) -> dict:
    return {
        "status": result.status,
        "provider": result.provider,
        "message_id": result.message_id,
        "detail": result.detail,
        "parts": result.parts,
    }


def _apply_result(db: Session, delivery: Delivery, result: notify.SendResult) -> None:
    delivery.attempts = (delivery.attempts or 0) + 1
    delivery.provider = result.provider
    delivery.provider_message_id = result.message_id or ""
    delivery.provider_response = result.response or {"detail": result.detail}
    if result.status == "sent":
        delivery.status = DeliveryStatus.SENT.value
        delivery.sent_at = utcnow()
        delivery.error = ""
    elif result.status == "unconfigured":
        delivery.status = DeliveryStatus.UNCONFIGURED.value
        delivery.error = result.detail
    else:
        delivery.status = DeliveryStatus.FAILED.value
        delivery.error = result.detail[:2000]
    db.commit()


def _finalise_briefing(db: Session, briefing: Briefing, results: dict) -> None:
    statuses = [r.get("status") for r in results.values() if r]
    if "sent" in statuses and all(s in {"sent", "skipped"} for s in statuses):
        briefing.status = BriefingStatus.SENT.value
    elif "sent" in statuses:
        briefing.status = BriefingStatus.PARTIAL.value
    elif "failed" in statuses:
        briefing.status = BriefingStatus.FAILED.value
    else:
        briefing.status = BriefingStatus.SKIPPED.value
    if briefing.story_count == 0:
        briefing.status = BriefingStatus.EMPTY.value
    db.commit()


def slot_key_for(when: datetime) -> str:
    """Canonical local-time slot key, e.g. 2026-11-28T06:30 (CAT)."""
    return when.astimezone(settings.tz).strftime("%Y-%m-%dT%H:%M")


async def run_scheduled_slot(slot_key: str, slot_label: str, trigger: str = "scheduler", *, force: bool = False) -> dict:
    """Collect fresh news, then deliver the slot briefing.

    The final slot of the local day is also wrapped with a "today at a glance"
    digest of every edition delivered that day.
    """
    with session_scope() as db:
        prefs_for_slot = get_preferences(db)
        slot_times = [slot for slot, _ in active_slots(prefs_for_slot)]
        is_last_slot = bool(slot_times) and slot_key.endswith(slot_times[-1])
    with session_scope() as db:
        existing = db.scalar(select(DeliverySlot).where(DeliverySlot.slot_key == slot_key))
        if existing and not force:
            # A slot is attempted at most once unless an operator forces a
            # re-run. This is the exactly-once guarantee against double sends.
            if existing.status == SlotStatus.RUNNING.value and existing.started_at:
                age = (utcnow() - existing.started_at).total_seconds()
                if age < 1800:
                    return {"ok": True, "skipped": True, "reason": f"Slot {slot_key} is already running"}
            return {
                "ok": existing.status == SlotStatus.COMPLETED.value,
                "skipped": True,
                "reason": f"Slot {slot_key} already {existing.status}",
                "briefing_id": existing.briefing_id,
            }
        if not existing:
            existing = DeliverySlot(slot_key=slot_key, label=slot_label, scheduled_at=utcnow(), status=SlotStatus.RUNNING.value)
            db.add(existing)
        else:
            existing.status = SlotStatus.RUNNING.value
            existing.error = ""
        existing.started_at = utcnow()
        db.commit()
        slot_id = existing.id

    collect_stats = await collect_and_enrich(trigger=f"slot:{slot_key}")
    result = await deliver_briefing(
        trigger=f"slot:{slot_key}",
        slot_key=slot_key,
        slot_label=slot_label,
        daily_digest=is_last_slot,
    )

    with session_scope() as db:
        slot = db.get(DeliverySlot, slot_id)
        if slot:
            delivered = bool(result.get("ok"))
            if delivered:
                slot.status = SlotStatus.COMPLETED.value
                slot.error = ""
            elif result.get("skipped"):
                slot.status = SlotStatus.SKIPPED.value
                slot.error = (result.get("reason") or "delivery skipped")[:1000]
            else:
                # Composition succeeded but no channel accepted the briefing.
                slot.status = SlotStatus.FAILED.value
                details = []
                for channel in ("email", "whatsapp"):
                    outcome = result.get(channel) or {}
                    if outcome.get("status") not in {"sent", None}:
                        details.append(f"{channel}: {outcome.get('status')} — {outcome.get('detail', '')[:180]}")
                slot.error = ("; ".join(details) or result.get("reason") or "no channel delivered")[:1000]
            slot.briefing_id = result.get("briefing_id")
            slot.finished_at = utcnow()
            db.commit()
    result["collect"] = {k: collect_stats.get(k) for k in ("new", "enriched", "failed_sources")}
    return result


_slot_lock = asyncio.Lock()


async def check_and_run_due_slots(trigger: str = "scheduler", *, grace_minutes: int = 90) -> list[dict]:
    """Run the most recent missed slot, within a bounded catch-up window.

    Only one slot is ever caught up per heartbeat: after a long outage the
    recipient receives the freshest edition instead of a burst of stale ones.
    """
    async with _slot_lock:
        due_slots: list[tuple[str, str, str]] = []
        with session_scope() as db:
            prefs = get_preferences(db)
            if prefs.get("automation_paused"):
                return []
            for slot, label in active_slots(prefs):
                due, due_utc = is_due(prefs, slot, grace_minutes=grace_minutes)
                if not due:
                    continue
                key = slot_key_for(due_utc)
                existing = db.scalar(select(DeliverySlot).where(DeliverySlot.slot_key == key))
                if existing and existing.status != SlotStatus.PENDING.value:
                    continue
                due_slots.append((key, label, due_utc.isoformat()))
        if not due_slots:
            return []
        key, label, _ = sorted(due_slots)[-1]
        return [await run_scheduled_slot(key, label, trigger=trigger)]


async def notify_admin_failure(message: str) -> None:
    """Email the administrator about a critical failure (best effort)."""
    recipient = settings.email_admin_recipient or settings.default_email_recipient
    if not notify.email_configured() or not recipient:
        logger.error("ADMIN ALERT (not delivered, email unconfigured): %s", message)
        return
    html = (
        "<div style='font-family:system-ui,sans-serif;max-width:560px;margin:auto;padding:24px'>"
        "<h2 style='color:#b91c1c;margin:0 0 12px'>⚠️ Western Heights News — automation alert</h2>"
        f"<p style='color:#111827;line-height:1.6'>{_escape(message)}</p>"
        "<p style='color:#6b7280;font-size:13px'>Review the dashboard execution log for full details.</p>"
        "</div>"
    )
    text = f"Western Heights News automation alert\n\n{message}\n\nReview the dashboard execution log."
    result = await notify.send_email(recipient, "⚠️ Automation alert | Western Heights News", html, text, attempts=1)
    if not result.ok:
        logger.error("ADMIN ALERT delivery failed (%s): %s", result.detail, message)


def _escape(value: str) -> str:
    return (
        (value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


# ---------------------------------------------------------------------------
# Housekeeping
# ---------------------------------------------------------------------------
async def cleanup(trigger: str = "scheduler") -> dict:
    async def work() -> dict:
        cutoff = utcnow() - timedelta(days=settings.retention_days)
        with session_scope() as db:
            old_runs = db.query(JobRun).filter(JobRun.started_at < cutoff).delete()
            old_slots = db.query(DeliverySlot).filter(DeliverySlot.scheduled_at < cutoff).delete()
            db.query(Delivery).filter(Delivery.created_at < cutoff).delete()
            db.query(Briefing).filter(Briefing.created_at < cutoff).delete()
            stale = (
                db.query(Article)
                .filter(Article.fetched_at < cutoff, Article.used_count == 0)
                .delete()
            )
            db.commit()
        return {"ok": True, "deleted_runs": old_runs, "deleted_slots": old_slots, "deleted_articles": stale,
                "detail": f"Retention cleanup: {stale} old unused articles, {old_runs} job logs, {old_slots} slot records removed."}

    return await _run_with_log("cleanup", trigger, work)


# ---------------------------------------------------------------------------
# Dashboard analytics
# ---------------------------------------------------------------------------
def dashboard_stats(db: Session, prefs: dict) -> dict:
    now = utcnow()
    local_today_start = now.astimezone(settings.tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(now.tzinfo)
    day_ago = now - timedelta(hours=24)

    total_articles = db.scalar(select(func.count(Article.id))) or 0
    articles_24h = db.scalar(select(func.count(Article.id)).where(Article.fetched_at >= day_ago)) or 0
    delivered_today = (
        db.scalar(
            select(func.count(Delivery.id)).where(
                Delivery.status == DeliveryStatus.SENT.value, Delivery.sent_at >= local_today_start
            )
        )
        or 0
    )
    briefings_today = (
        db.scalar(select(func.count(Briefing.id)).where(Briefing.created_at >= local_today_start)) or 0
    )
    failed_deliveries = (
        db.scalar(select(func.count(Delivery.id)).where(Delivery.status == DeliveryStatus.FAILED.value, Delivery.created_at >= now - timedelta(days=7))) or 0
    )
    duplicates = db.scalar(select(func.count(Article.id)).where(Article.is_duplicate.is_(True))) or 0
    sources_total = db.scalar(select(func.count(Source.id))) or 0
    sources_enabled = db.scalar(select(func.count(Source.id)).where(Source.enabled.is_(True))) or 0
    sources_unhealthy = db.scalar(select(func.count(Source.id)).where(Source.enabled.is_(True), Source.consecutive_failures >= 3)) or 0
    critical_open = (
        db.scalar(
            select(func.count(Article.id)).where(
                Article.priority == "CRITICAL",
                Article.fetched_at >= day_ago,
                Article.is_duplicate.is_(False),
            )
        )
        or 0
    )

    by_category = db.execute(
        select(Article.category, func.count(Article.id))
        .where(Article.fetched_at >= now - timedelta(days=7), Article.is_duplicate.is_(False))
        .group_by(Article.category)
        .order_by(func.count(Article.id).desc())
    ).all()

    delivery_series = []
    for offset in range(6, -1, -1):
        day_start_local = (now.astimezone(settings.tz) - timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_end_local = day_start_local + timedelta(days=1)
        start = day_start_local.astimezone(now.tzinfo)
        end = day_end_local.astimezone(now.tzinfo)
        email_sent = db.scalar(
            select(func.count(Delivery.id)).where(
                Delivery.channel == "email", Delivery.status == DeliveryStatus.SENT.value,
                Delivery.sent_at >= start, Delivery.sent_at < end,
            )
        ) or 0
        wa_sent = db.scalar(
            select(func.count(Delivery.id)).where(
                Delivery.channel == "whatsapp", Delivery.status == DeliveryStatus.SENT.value,
                Delivery.sent_at >= start, Delivery.sent_at < end,
            )
        ) or 0
        failed = db.scalar(
            select(func.count(Delivery.id)).where(
                Delivery.status == DeliveryStatus.FAILED.value,
                Delivery.created_at >= start, Delivery.created_at < end,
            )
        ) or 0
        blocked = db.scalar(
            select(func.count(Delivery.id)).where(
                Delivery.status.in_([DeliveryStatus.UNCONFIGURED.value, DeliveryStatus.SKIPPED.value]),
                Delivery.created_at >= start, Delivery.created_at < end,
            )
        ) or 0
        delivery_series.append({
            "label": day_start_local.strftime("%a"),
            "date": day_start_local.strftime("%d %b"),
            "email": email_sent,
            "whatsapp": wa_sent,
            "blocked": blocked,
            "failed": failed,
        })

    collection_series = []
    for offset in range(6, -1, -1):
        day_start_local = (now.astimezone(settings.tz) - timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
        start = day_start_local.astimezone(now.tzinfo)
        end = (day_start_local + timedelta(days=1)).astimezone(now.tzinfo)
        count = db.scalar(select(func.count(Article.id)).where(Article.fetched_at >= start, Article.fetched_at < end)) or 0
        collection_series.append({"label": day_start_local.strftime("%a"), "count": count})

    recent_briefings = db.scalars(select(Briefing).order_by(Briefing.id.desc()).limit(6)).all()

    # Per-country desk coverage: how many stories each national desk produced in
    # the last week, plus whether its feeds are still healthy. The brief names
    # Malawi, Zambia, Zimbabwe, Tanzania, Mozambique, South Africa and Kenya.
    tracked_countries = list(dict.fromkeys(
        item["country"] for item in (*BUILTIN_SOURCES, *DISCOVERED_SOURCES) if item.get("country")
    ))
    country_rows = []
    for country in tracked_countries:
        feed_total = db.scalar(select(func.count(Source.id)).where(Source.country == country)) or 0
        feed_healthy = (
            db.scalar(
                select(func.count(Source.id)).where(
                    Source.country == country, Source.enabled.is_(True), Source.consecutive_failures < 3
                )
            )
            or 0
        )
        stories = (
            db.scalar(
                select(func.count(Article.id))
                .join(Source, Article.source_id == Source.id)
                .where(Source.country == country, Article.fetched_at >= now - timedelta(days=7))
            )
            or 0
        )
        country_rows.append(
            {
                "country": country,
                "feeds": feed_total,
                "healthy": feed_healthy,
                "stories_7d": stories,
                "status": "ok" if feed_healthy else ("down" if feed_total else "missing"),
            }
        )

    return {
        "totals": {
            "articles": total_articles,
            "articles_24h": articles_24h,
            "delivered_today": delivered_today,
            "briefings_today": briefings_today,
            "failed_deliveries_7d": failed_deliveries,
            "duplicates": duplicates,
            "sources_total": sources_total,
            "sources_enabled": sources_enabled,
            "sources_unhealthy": sources_unhealthy,
            "critical_open": critical_open,
        },
        "by_category": [
            {
                "slug": slug,
                "count": count,
            }
            for slug, count in by_category
        ],
        "delivery_series": delivery_series,
        "collection_series": collection_series,
        "recent_briefings": recent_briefings,
        "countries": country_rows,
    }
