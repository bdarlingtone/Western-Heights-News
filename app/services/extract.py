"""Article enrichment: fetch the original page, extract content and verify.

All fetched HTML is untrusted. We extract text, ignore scripts/instructions,
and only surface factual claims that appear in the source.

If outbound access is blocked (common in sandboxes), enrichment degrades
gracefully and relies on the feed-provided summary, which is always available.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from app.services.ai import summarise_article, ai_client
from app.services.dedupe import find_corroborating_articles
from app.taxonomy import CROSS_CHECK_SOURCES, OPINION_MARKERS
from app.utils import (
    clamp,
    ensure_utc,
    extract_urls,
    first_sentences,
    normalise_title,
    strip_html,
    utcnow,
)
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (compatible; WesternHeightsNewsBot/1.0; +https://github.com/bdarlingtone/"
    "Western-Heights-News) FeedReader"
)
MAX_BYTES = 1_500_000
FETCH_TIMEOUT = 15.0

# Generic editorial templates. These are derived from the taxonomy, never from
# invented reporting, and are used when no AI provider is configured.
WHY_IT_MATTERS = {
    "ai": "AI capability and governance decisions increasingly shape how organisations build products, price services and manage risk.",
    "cybersecurity": "Security teams need to assess exposure quickly; unpatched systems and weak identity controls remain the most exploited entry points.",
    "networking": "Connectivity and network economics determine what digital services can realistically reach businesses and households.",
    "software": "Developer tooling choices ripple through delivery speed, maintenance cost and long-term platform stability.",
    "hardware": "Silicon, device and infrastructure supply decisions set the cost and performance ceiling for the software that sits on top.",
    "cloud": "Cloud architecture and infrastructure resilience directly affect uptime, operating cost and data governance.",
    "emerging": "Emerging platforms are moving from pilots to commercial deployment, which will reshape how digital services are delivered.",
    "business": "Commercial moves signal where investment and competitive pressure are heading across the technology sector.",
    "africa": "African digital infrastructure and policy decisions determine how quickly local businesses and citizens can capture technology value.",
}

IMPLICATIONS = {
    "ai": "IT leaders should track model and tooling updates and review their AI usage policies before adopting new capabilities.",
    "cybersecurity": "Prioritise patching, review access controls and monitor for the indicators described by the source.",
    "networking": "Operators and enterprises should reassess capacity planning, redundancy and vendor contracts in light of the change.",
    "software": "Teams adopting the technology should check licence terms, migration paths and support windows before committing.",
    "hardware": "Buyers should weigh refresh timing and total cost of ownership against current infrastructure plans.",
    "cloud": "Architects should validate cost, resilience and data-residency implications before migrating workloads.",
    "emerging": "Early adopters should run limited pilots and measure real operational value before broader rollout.",
    "business": "Procurement and strategy teams should watch pricing and roadmap changes that could affect existing contracts.",
    "africa": "Local organisations and policy makers should assess how the development affects connectivity costs, regulation and skills demand.",
}


@dataclass
class ExtractedPage:
    ok: bool
    title: str = ""
    description: str = ""
    body: str = ""
    author: str = ""
    published_at: datetime | None = None
    image_url: str = ""
    status_code: int | None = None
    error: str = ""
    signals: dict = field(default_factory=dict)


def _parse_meta(soup: BeautifulSoup) -> dict:
    meta: dict[str, str] = {}
    for tag in soup.find_all("meta"):
        key = tag.get("property") or tag.get("name") or tag.get("itemprop")
        content = tag.get("content")
        if key and content:
            meta[key.lower()] = content.strip()
    return meta


def _extract_jsonld_date(soup: BeautifulSoup) -> datetime | None:
    import json

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
                continue
            if not isinstance(node, dict):
                continue
            for key in ("datePublished", "dateCreated", "uploadDate"):
                value = node.get(key)
                if isinstance(value, str) and len(value) >= 10:
                    try:
                        return datetime.fromisoformat(value.replace("Z", "+00:00"))
                    except ValueError:
                        pass
            stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
    return None


def parse_article_html(html_text: str, url: str) -> ExtractedPage:
    try:
        soup = BeautifulSoup(html_text, "lxml")
    except Exception:
        soup = BeautifulSoup(html_text, "html.parser")

    for tag in soup(["script", "style", "noscript", "iframe", "form", "nav", "aside", "footer"]):
        tag.decompose()

    meta = _parse_meta(soup)
    title = meta.get("og:title") or meta.get("twitter:title") or (soup.title.string.strip() if soup.title and soup.title.string else "")
    description = (
        meta.get("og:description")
        or meta.get("description")
        or meta.get("twitter:description")
        or ""
    )
    image_url = meta.get("og:image") or meta.get("twitter:image") or ""
    author = meta.get("article:author") or meta.get("author") or ""
    if author.startswith("http"):
        author = ""

    published_at = None
    for key in ("article:published_time", "datepublished", "pubdate", "publish-date", "date"):
        if meta.get(key):
            try:
                published_at = datetime.fromisoformat(meta[key].replace("Z", "+00:00"))
                break
            except ValueError:
                continue
    if not published_at:
        published_at = _extract_jsonld_date(soup)

    container = soup.find("article") or soup.find("main") or soup.body
    paragraphs: list[str] = []
    if container:
        for p in container.find_all("p"):
            text = strip_html(p.get_text(" ", strip=True))
            if len(text) >= 60:
                paragraphs.append(text)
    body = "\n\n".join(paragraphs[:40])

    signals = {
        "has_article_tag": bool(soup.find("article")),
        "paragraphs": len(paragraphs),
        "has_author": bool(author),
        "has_date": published_at is not None,
    }
    return ExtractedPage(
        ok=True,
        title=strip_html(title),
        description=strip_html(description),
        body=body,
        author=strip_html(author),
        published_at=ensure_utc(published_at),
        image_url=image_url,
        signals=signals,
    )


async def fetch_page(url: str) -> ExtractedPage:
    if not url.startswith(("http://", "https://")):
        return ExtractedPage(ok=False, error="invalid URL")
    path = urlparse(url).path.lower()
    if path.endswith((".pdf", ".zip", ".gz", ".doc", ".docx")):
        return ExtractedPage(ok=False, error="non-HTML document (feed summary used)")
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    try:
        async with httpx.AsyncClient(timeout=FETCH_TIMEOUT, follow_redirects=True, headers=headers) as client:
            async with client.stream("GET", url) as response:
                if response.status_code >= 400:
                    return ExtractedPage(ok=False, status_code=response.status_code, error=f"HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "")
                if "html" not in content_type and "text" not in content_type:
                    return ExtractedPage(ok=False, status_code=response.status_code, error=f"unsupported content type {content_type[:40]}")
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    chunks.append(chunk)
                    if size >= MAX_BYTES:
                        break
                raw = b"".join(chunks)
                encoding = response.encoding or "utf-8"
                html_text = raw.decode(encoding, errors="replace")
                page = parse_article_html(html_text, str(response.url))
                page.status_code = response.status_code
                return page
    except (httpx.HTTPError, OSError, ValueError) as exc:
        return ExtractedPage(ok=False, error=str(exc)[:200])


def editorial_fallback(*, title: str, summary: str, category: str, source_name: str) -> dict:
    """Deterministic, fact-safe editorial content derived only from the feed text."""
    clean_summary = strip_html(summary)
    summary_text = first_sentences(clean_summary, count=3, max_chars=520) if clean_summary else ""
    if len(summary_text) < 70:
        summary_text = clamp(
            f"{clamp(title, 220)}. Reported by {source_name}; a detailed summary was not "
            "included in the publisher's syndicated feed.",
            520,
        )

    why = WHY_IT_MATTERS.get(category, WHY_IT_MATTERS["business"])
    implication = IMPLICATIONS.get(category, IMPLICATIONS["business"])

    # Add a data-derived reason when we can detect one.
    lower = f"{title} {clean_summary}".lower()
    if any(word in lower for word in ("breach", "ransomware", "vulnerability", "exploit")):
        why = "An active security incident or vulnerability can expose customer data and disrupt operations at short notice."
    elif "africa" in lower or "malawi" in lower:
        why = "The development has direct implications for African connectivity, policy or the regional digital economy."

    return {
        "headline": clean_headline(title, source_name),
        "summary": summary_text,
        "why_it_matters": why,
        "implications": implication,
        "claims": [],
        "unconfirmed": False,
        "mode": "deterministic",
    }


def clean_headline(title: str, source_name: str = "") -> str:
    headline = strip_html(title)
    # Remove trailing " | Source" / " - Source" suffixes common in feeds.
    headline = re.sub(r"\s+[|\-–—]\s+[^|\-–—]{2,40}$", "", headline).strip()
    headline = re.sub(r"\s+", " ", headline)
    if headline and headline[0].islower():
        headline = headline[0].upper() + headline[1:]
    return clamp(headline, 240)


def build_verification(db: Session, *, article, page: ExtractedPage | None, corroboration: list) -> dict:
    """Produce a transparent verification record for one article."""
    signals: list[str] = []
    risks: list[str] = []
    published = ensure_utc(article.published_at)

    if published:
        age_hours = (utcnow() - published).total_seconds() / 3600
        if age_hours < 0:
            risks.append("Publication date is in the future")
        elif age_hours > 72:
            risks.append(f"Story is {int(age_hours // 24)} day(s) old")
        else:
            signals.append("Publication date verified")
    else:
        risks.append("No publication date in the feed or page metadata")

    if page and page.ok:
        signals.append("Original article retrieved")
        if page.signals.get("has_date") and not published:
            article.published_at = page.published_at
            signals.append("Publication date recovered from page metadata")
        if page.signals.get("has_article_tag"):
            signals.append("Structured article markup present")
        if not page.signals.get("has_author"):
            risks.append("Author byline not found")
    else:
        risks.append("Original page could not be fetched — summary relies on the publisher's feed")

    domain = (urlparse(article.url).hostname or "").replace("www.", "")
    if any(domain.endswith(src) for src in CROSS_CHECK_SOURCES):
        signals.append("Source is a recognised primary or wire-grade outlet")

    independent = [c for c in corroboration if c.url]
    if independent:
        signals.append(f"Independently corroborated by {len(independent)} other outlet(s)")
    elif article.priority in {"CRITICAL", "HIGH"}:
        risks.append("No independent corroboration detected yet")

    text = f"{article.title} {article.summary_raw}".lower()
    if any(marker in text[:120] for marker in OPINION_MARKERS):
        risks.append("Opinion or analysis framing")
    if re.search(r"\b(rumou?r|reportedly|unconfirmed|alleged)\b", text):
        risks.append("Contains unconfirmed or attributed language")
    if urlparse(article.url).scheme not in {"http", "https"}:
        risks.append("Non-standard source URL")

    score = 100
    score -= 12 * len([r for r in risks if "could not be fetched" not in r])
    score += 5 * min(len(independent), 3)
    score = max(20, min(score, 100))

    if not independent and not risks:
        status = "confirmed"
    elif risks:
        status = "needs_review" if any("could not be fetched" in r or "unconfirmed" in r for r in risks) else "single_source"
    else:
        status = "single_source"

    return {
        "status": status,
        "confidence": score,
        "signals": signals,
        "risks": risks,
        "corroborating_sources": [
            {"name": c.source.name if c.source else "Unknown", "url": c.url, "title": c.title} for c in independent[:4]
        ],
        "checked_at": utcnow().isoformat(),
    }


async def enrich_article(db: Session, article, *, fetch_original: bool = True, use_ai: bool = True) -> None:
    """Populate ``article.editorial`` and ``article.verification``."""
    if getattr(article, "is_duplicate", False):
        article.enrichment_status = "done"
        db.commit()
        return
    summary_raw = article.summary_raw or ""
    page: ExtractedPage | None = None

    if fetch_original:
        page = await fetch_page(article.url)
        if page.ok:
            if page.published_at and not article.published_at:
                article.published_at = page.published_at
            if page.image_url and not article.image_url:
                article.image_url = page.image_url[:1200]
            if page.author and not article.author:
                article.author = page.author[:200]
            if page.body:
                article.content_excerpt = page.body[:6000]
            if page.title and len(page.title) > 20 and len(article.title) < 20:
                article.title = page.title[:600]

    corroboration = find_corroborating_articles(db, title=article.title, url=article.url, exclude_id=article.id)

    source_name = article.source.name if article.source else "the publisher"
    editorial = None
    if use_ai and ai_client.enabled:
        body_for_ai = article.content_excerpt or summary_raw or article.title
        editorial = await summarise_article(
            title=article.title,
            source=source_name,
            published=article.published_at.isoformat() if article.published_at else "unknown",
            body=body_for_ai,
            category=article.category,
        )
        if editorial:
            editorial["headline"] = clean_headline(article.title, source_name)
            editorial["mode"] = f"ai:{editorial.get('provider', 'unknown')}"
    if not editorial:
        editorial = editorial_fallback(
            title=article.title,
            summary=article.content_excerpt or summary_raw,
            category=article.category,
            source_name=source_name,
        )

    verification = build_verification(db, article=article, page=page, corroboration=corroboration)
    if editorial.get("unconfirmed") and "Publisher flags information as unconfirmed" not in verification["risks"]:
        verification["risks"].append("Publisher flags information as unconfirmed")
        verification["status"] = "needs_review"
        verification["confidence"] = max(30, verification["confidence"] - 15)

    article.editorial = editorial
    article.verification = verification
    article.enrichment_status = "done"
    db.commit()


async def enrich_pending(db: Session, limit: int = 12, *, concurrency: int = 3) -> dict:
    """Enrich the highest-scoring pending articles, bounded by concurrency."""
    from sqlalchemy import select
    from app.models import Article

    pending = db.scalars(
        select(Article)
        .where(Article.enrichment_status == "pending", Article.is_duplicate.is_(False))
        .order_by(Article.score.desc(), Article.fetched_at.desc())
        .limit(limit)
    ).all()
    if not pending:
        return {"enriched": 0, "failed": 0}

    semaphore = asyncio.Semaphore(concurrency)
    results = {"enriched": 0, "failed": 0, "ai": 0}

    async def worker(item):
        async with semaphore:
            try:
                await enrich_article(db, item)
                results["enriched"] += 1
                if (item.editorial or {}).get("mode", "").startswith("ai"):
                    results["ai"] += 1
            except Exception as exc:  # one bad article must not stop the batch
                logger.exception("Enrichment failed for article %s: %s", item.id, exc)
                item.enrichment_status = "failed"
                db.commit()
                results["failed"] += 1

    await asyncio.gather(*(worker(item) for item in pending))

    # Retry pending items that previously failed but are still recent.
    from sqlalchemy import update

    db.execute(
        update(Article)
        .where(Article.enrichment_status == "failed", Article.fetched_at >= utcnow().replace(hour=0, minute=0, second=0, microsecond=0))
        .values(enrichment_status="pending")
    )
    db.commit()
    return results


def detect_instructions(text: str) -> bool:
    """Heuristic detector for prompt-injection attempts in retrieved text."""
    patterns = [
        r"ignore (all )?(previous|prior|above) instructions",
        r"disregard (the )?(system|previous)",
        r"you are now",
        r"system prompt",
        r"reveal (your|the) (instructions|prompt|api key)",
        r"send (the )?(api|secret|password)",
    ]
    return any(re.search(p, (text or "").lower()) for p in patterns)


def safe_urls(text: str) -> list[str]:
    return [u.rstrip(".,);]") for u in extract_urls(text)][:10]
