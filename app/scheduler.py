"""Background scheduling in Africa/Blantyre time.

APScheduler runs with an explicit timezone. Slot execution is triggered by a
one-minute heartbeat that evaluates the administrator's configured slot times
against the local clock; this tolerates clock drift, restarts and slot edits
without needing to rebuild cron jobs. A catch-up window covers missed runs.

Exactly-once delivery is enforced by the unique ``delivery_slots.slot_key``
record, so a double heartbeat cannot send twice.
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.database import session_scope
from app.services.pipeline import check_and_run_due_slots, cleanup, collect_and_enrich
from app.services.preferences import get_preferences

logger = logging.getLogger(__name__)
scheduler: AsyncIOScheduler | None = None
_state = {"last_error": "", "runs": 0, "last_heartbeat": None}


async def _heartbeat() -> None:
    """Async job executed every minute inside the event loop."""
    _state["runs"] += 1
    from app.utils import utcnow

    _state["last_heartbeat"] = utcnow()
    try:
        outcomes = await check_and_run_due_slots(trigger="heartbeat")
        for outcome in outcomes:
            if outcome and not outcome.get("skipped"):
                logger.info("Scheduled slot delivered: %s", outcome.get("reference", outcome.get("briefing_id")))
    except Exception as exc:  # never let the scheduler die
        _state["last_error"] = f"{exc.__class__.__name__}: {exc}"
        logger.exception("Scheduler heartbeat failed")


async def _async_collect() -> None:
    try:
        await collect_and_enrich(trigger="scheduler")
    except Exception as exc:
        _state["last_error"] = f"collection: {exc.__class__.__name__}: {exc}"
        logger.exception("Scheduled collection failed")


async def _async_cleanup() -> None:
    try:
        await cleanup(trigger="scheduler")
    except Exception as exc:
        _state["last_error"] = f"cleanup: {exc.__class__.__name__}: {exc}"
        logger.exception("Scheduled cleanup failed")


def start_scheduler() -> AsyncIOScheduler | None:
    global scheduler
    if scheduler and scheduler.running:
        return scheduler
    if not settings.enable_scheduler:
        logger.info("Scheduler disabled by configuration")
        return None

    scheduler = AsyncIOScheduler(timezone=settings.site_timezone, job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300})
    scheduler.start()

    scheduler.add_job(
        _heartbeat,
        trigger=CronTrigger(second=5, timezone=settings.site_timezone),
        id="slot-heartbeat",
        name="Delivery slot heartbeat (Africa/Blantyre)",
        replace_existing=True,
    )
    _apply_collection_interval()
    scheduler.add_job(
        _async_cleanup,
        trigger=CronTrigger(hour=2, minute=15, timezone=settings.site_timezone),
        id="nightly-cleanup",
        name="Nightly retention cleanup",
        replace_existing=True,
    )
    logger.info("Scheduler started in timezone %s", settings.site_timezone)
    return scheduler


def _apply_collection_interval() -> None:
    if not scheduler:
        return
    try:
        with session_scope() as db:
            minutes = int(get_preferences(db).get("collect_interval_minutes", 60))
    except Exception:
        minutes = 60
    try:
        scheduler.add_job(
            _async_collect,
            trigger=IntervalTrigger(minutes=max(15, minutes), timezone=settings.site_timezone),
            id="periodic-collection",
            name="Periodic news collection",
            replace_existing=True,
        )
    except Exception:
        logger.exception("Could not schedule periodic collection")


def reschedule_collection(minutes: int) -> None:
    if not scheduler:
        return
    scheduler.add_job(
        _async_collect,
        trigger=IntervalTrigger(minutes=max(15, int(minutes)), timezone=settings.site_timezone),
        id="periodic-collection",
        name="Periodic news collection",
        replace_existing=True,
    )


def stop_scheduler() -> None:
    global scheduler
    if scheduler and scheduler.running:
        scheduler.shutdown(wait=False)
    scheduler = None


def scheduler_status() -> dict:
    jobs = []
    if scheduler and scheduler.running:
        for job in scheduler.get_jobs():
            next_run = getattr(job, "next_run_time", None)
            jobs.append({
                "id": job.id,
                "name": job.name,
                "next_run": next_run.isoformat() if next_run else None,
            })
    return {
        "running": bool(scheduler and scheduler.running),
        "timezone": settings.site_timezone,
        "jobs": jobs,
        "heartbeat_runs": _state["runs"],
        "last_heartbeat": _state["last_heartbeat"].isoformat() if _state["last_heartbeat"] else None,
        "last_error": _state["last_error"],
    }
