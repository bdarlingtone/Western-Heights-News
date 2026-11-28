"""Feed discovery and collection.

Runs asynchronously with a bounded concurrency pool, records per-source
health, normalises entries, classifies and scores them, then stores new
articles. Failures on one feed never abort a collection run.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import feedparser
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Article, Source
from app.services.dedupe import canonical_url, find_duplicate, fingerprint, url_hash
from app.services.scoring import classify, score_article
from app.utils import clamp, ensure_utc, strip_html, utcnow

logger = logging.getLogger(__name__)

FETCH_TIMEOUT = 20.0
MAX_CONCURRENCY = 8
MAX_ENTRIES_PER_FEED = 40
USER_AGENT = (
    "Mozilla/5.0 (compatible; WesternHeightsNewsBot/1.0; +https://github.com/bdarlingtone/"
    "Western-Heights-News) FeedReader"
)


def _parse_date(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        value = entry.get(key)
        if value:
            try:
                return datetime(*value[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pass
    for key in ("published", "updated", "created"):
        raw = entry.get(key)
        if raw:
            try:
                parsed = parsedate_to_datetime(raw)
                if parsed:
                    return ensure_utc(parsed)
            except (TypeError, ValueError, IndexError):
                continue
            try:
                parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                return ensure_utc(parsed)
            except ValueError:
                continue
    return None


def _entry_summary(entry) -> str:
    for key in ("summary", "description", "subtitle"):
        value = entry.get(key)
        if value:
            text = strip_html(value)
            if text:
                return clamp(text, 1500)
    content = entry.get("content") or []
    if content and isinstance(content, list):
        return clamp(strip_html(content[0].get("value", "")), 1500)
    return ""


def _entry_image(entry) -> str:
    media = entry.get("media_content") or entry.get("media_thumbnail") or []
    for item in media:
        url = item.get("url") if isinstance(item, dict) else None
        if url:
            return url[:1200]
    for link in entry.get("links") or []:
        if link.get("rel") == "enclosure" and str(link.get("type", "")).startswith("image"):
            return (link.get("href") or "")[:1200]
    return ""


def _entry_url(entry) -> str:
    link = entry.get("link") or ""
    if not link:
        links = entry.get("links") or []
        for candidate in links:
            if candidate.get("href"):
                link = candidate["href"]
                break
    return (link or "").strip()[:1200]


async def fetch_feed(source: Source) -> tuple[bool, str, list[dict]]:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}
    try:
        async with httpx.AsyncClient(timeout=FETCH_TIMEOUT, follow_redirects=True) as client:
            response = await client.get(source.feed_url, headers=headers)
    except httpx.HTTPError as exc:
        return False, f"network error: {exc.__class__.__name__}", []

    if response.status_code >= 400:
        return False, f"HTTP {response.status_code}", []

    parsed = feedparser.parse(response.content)
    if parsed.bozo and not parsed.entries:
        return False, f"feed parse error: {clamp(str(parsed.bozo_exception), 120)}", []

    entries: list[dict] = []
    for entry in parsed.entries[:MAX_ENTRIES_PER_FEED]:
        url = _entry_url(entry)
        title = strip_html(entry.get("title", ""))
        if not url or not title:
            continue
        entries.append(
            {
                "title": title[:600],
                "url": url,
                "summary": _entry_summary(entry),
                "published_at": _parse_date(entry),
                "author": strip_html(entry.get("author", ""))[:200],
                "image_url": _entry_image(entry),
            }
        )
    return True, "", entries


def store_entries(db: Session, source: Source, entries: list[dict]) -> dict:
    """Persist new entries. Returns counters for logging."""
    stats = {"new": 0, "duplicates": 0, "invalid": 0, "errors": 0}
    for entry in entries:
        try:
            duplicate = find_duplicate(db, title=entry["title"], url=entry["url"])
            fetched_at = utcnow()
            if duplicate:
                duplicate.fetched_at = max(duplicate.fetched_at or fetched_at, fetched_at)
                stats["duplicates"] += 1
                db.commit()
                continue

            category, _confidence = classify(entry["title"], entry["summary"], source.category)
            scored = score_article(
                title=entry["title"],
                summary=entry["summary"],
                source_credibility=source.credibility,
                source_category=source.category,
                source_region=source.region,
                published_at=entry["published_at"],
                fetched_at=fetched_at,
                category=category,
            )
            article = Article(
                source_id=source.id,
                category=scored["category"],
                title=entry["title"],
                url=entry["url"],
                url_hash=url_hash(entry["url"]),
                canonical_url=canonical_url(entry["url"]),
                author=entry.get("author", "")[:200],
                summary_raw=entry.get("summary", "")[:4000],
                image_url=entry.get("image_url", "")[:1200],
                published_at=ensure_utc(entry["published_at"]),
                fetched_at=fetched_at,
                score=scored["score"],
                priority=scored["priority"],
                score_breakdown=scored["breakdown"],
                fingerprint=fingerprint(entry["title"]),
                enrichment_status="pending",
            )
            db.add(article)
            db.commit()
            stats["new"] += 1
        except Exception as exc:  # keep the run alive on a single bad entry
            db.rollback()
            logger.warning("Failed to store entry from %s: %s", source.name, exc)
            stats["errors"] += 1
    return stats


async def collect_source(db: Session, source: Source, semaphore: asyncio.Semaphore) -> dict:
    async with semaphore:
        ok, error, entries = await fetch_feed(source)
        source.last_fetch_at = utcnow()
        if ok:
            source.last_success_at = utcnow()
            source.last_error = ""
            source.consecutive_failures = 0
            stats = store_entries(db, source, entries)
            source.total_fetched = (source.total_fetched or 0) + stats["new"]
            db.commit()
            return {"source": source.name, "ok": True, **stats}
        source.last_error = error[:500]
        source.consecutive_failures = (source.consecutive_failures or 0) + 1
        db.commit()
        return {"source": source.name, "ok": False, "error": error, "new": 0, "duplicates": 0}


async def run_collection(db: Session, *, source_ids: list[int] | None = None, include_disabled: bool = False) -> dict:
    """Collect every enabled source. Safe to call concurrently with delivery."""
    query = select(Source)
    if not include_disabled:
        query = query.where(Source.enabled.is_(True))
    if source_ids:
        query = query.where(Source.id.in_(source_ids))
    sources = db.scalars(query.order_by(Source.credibility.desc())).all()
    if not sources:
        return {"sources": 0, "new": 0, "duplicates": 0, "failed": 0, "results": []}

    semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    started = utcnow()
    results = await asyncio.gather(*(collect_source(db, source, semaphore) for source in sources))

    new_total = sum(r.get("new", 0) for r in results)
    duplicates = sum(r.get("duplicates", 0) for r in results)
    failed = [r for r in results if not r.get("ok")]
    duration = (utcnow() - started).total_seconds()

    return {
        "sources": len(sources),
        "new": new_total,
        "duplicates": duplicates,
        "failed": len(failed),
        "duration_seconds": round(duration, 1),
        "failures": [{"source": r["source"], "error": r.get("error", "")} for r in failed][:12],
        "results": results,
    }


async def test_source(feed_url: str) -> dict:
    """Validate a feed URL before an administrator saves it."""
    probe = Source(name="probe", feed_url=feed_url, credibility=50)
    ok, error, entries = await fetch_feed(probe)
    return {
        "ok": ok,
        "error": error,
        "entries": len(entries),
        "sample": [{"title": e["title"], "url": e["url"]} for e in entries[:3]],
    }


def seed_sources(db: Session, builtin: list[dict]) -> int:
    """Insert missing built-in sources and refresh metadata on existing ones."""
    created = 0
    updated = 0
    for item in builtin:
        exists = db.scalar(select(Source).where(Source.feed_url == item["feed_url"]))
        if exists:
            # Operators may edit names/credibility, so only fill in metadata that
            # the curated seed knows and the row is missing (never overwrite).
            changed = False
            country = item.get("country", "")
            if country and not exists.country:
                exists.country = country
                changed = True
            if changed:
                updated += 1
            continue
        db.add(
            Source(
                name=item["name"],
                feed_url=item["feed_url"],
                website_url=item.get("website_url", ""),
                category=item.get("category", "General"),
                region=item.get("region", "Global"),
                country=item.get("country", ""),
                credibility=float(item.get("credibility", 75)),
                enabled=True,
                is_builtin=True,
            )
        )
        created += 1
    if created or updated:
        db.commit()
    return created


def source_health(source: Source) -> str:
    if not source.enabled:
        return "disabled"
    if source.consecutive_failures >= 5:
        return "down"
    if source.consecutive_failures >= 2:
        return "degraded"
    if source.last_success_at is None:
        return "unknown"
    hours = (utcnow() - ensure_utc(source.last_success_at)).total_seconds() / 3600
    return "stale" if hours > 48 else "healthy"
