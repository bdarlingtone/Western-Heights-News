"""Duplicate and near-duplicate detection.

Three layers:
1. Exact canonical-URL hash (database unique constraint).
2. Normalised title fingerprint (catches syndicated copies).
3. Fuzzy title similarity within a recency window (catches lightly
   reworded rewrites of the same wire story).
"""
from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Article
from app.utils import ensure_utc, normalise_title, sha256_hex, utcnow

TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "ref", "cmpid", "ito", "at_")
STRIP_QUERY_KEYS = {"output", "amp", "ref_src", "ref_url", "source", "campaign"}


def canonical_url(url: str) -> str:
    """Normalise a URL for deduplication (keeps meaningful query params only)."""
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return url or ""
    scheme = "https" if parsed.scheme in {"http", "https", ""} else parsed.scheme
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/(amp|index\.html?)/?$", "", parsed.path or "/")
    path = re.sub(r"/{2,}", "/", path)
    path = re.sub(r"/+$", "", path) or ""
    if not path:
        path = "/"
    query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith(TRACKING_PREFIXES) and k.lower() not in STRIP_QUERY_KEYS
    ]
    path = path or "/"
    return urlunparse((scheme, host, path, "", urlencode(query), ""))


def url_hash(url: str) -> str:
    return sha256_hex(canonical_url(url))


def fingerprint(title: str) -> str:
    words = [w for w in normalise_title(title).split() if len(w) > 2]
    # Drop common news filler so "Google launches X" and "Google unveils X" match.
    filler = {"the", "and", "for", "with", "from", "that", "this", "will", "has", "have", "its", "into", "after", "over", "new"}
    meaningful = [w for w in words if w not in filler][:10]
    return sha256_hex(" ".join(sorted(meaningful)))[:40] if meaningful else sha256_hex(title)[:40]


def title_signature(title: str) -> str:
    return normalise_title(title)[:180]


def find_duplicate(db: Session, *, title: str, url: str, within_hours: int = 96) -> Article | None:
    """Return an existing article that duplicates the candidate, if any."""
    hashed = url_hash(url)
    existing = db.scalar(select(Article).where(Article.url_hash == hashed).limit(1))
    if existing:
        return existing

    canonical = canonical_url(url)
    existing = db.scalar(
        select(Article)
        .where(Article.canonical_url == canonical)
        .order_by(Article.id.desc())
        .limit(1)
    )
    if existing:
        return existing

    since = utcnow() - timedelta(hours=within_hours)
    signature = sha256_hex(title_signature(title))[:40]
    candidates = db.scalars(
        select(Article)
        .where(Article.fetched_at >= since)
        .order_by(Article.id.desc())
        .limit(400)
    ).all()
    clean_title = normalise_title(title)
    for candidate in candidates:
        if candidate.fingerprint == signature:
            return candidate
        similarity = fuzz.token_set_ratio(clean_title, normalise_title(candidate.title))
        if similarity >= 93:
            return candidate
        # Guard against near-identical titles from the same domain only when
        # they are extremely close — different outlets often report the same
        # event with distinct framing, which is corroboration, not duplication.
        if similarity >= 88 and _same_domain(url, candidate.url):
            return candidate
    return None


def _same_domain(a: str, b: str) -> bool:
    try:
        return (urlparse(a).hostname or "").replace("www.", "") == (urlparse(b).hostname or "").replace("www.", "")
    except ValueError:
        return False


def find_corroborating_articles(
    db: Session, *, title: str, url: str, exclude_id: int | None = None, within_hours: int = 96
) -> list[Article]:
    """Independent outlets reporting the same development (used for verification)."""
    since = utcnow() - timedelta(hours=within_hours)
    candidates = db.scalars(
        select(Article).where(Article.fetched_at >= since, Article.is_duplicate.is_(False)).order_by(Article.id.desc()).limit(600)
    ).all()
    clean = normalise_title(title)
    source_domain = urlparse(url).hostname or ""
    matches: list[Article] = []
    for candidate in candidates:
        if exclude_id is not None and candidate.id == exclude_id:
            continue
        if candidate.url == url:
            continue
        candidate_domain = urlparse(candidate.url).hostname or ""
        if candidate_domain == source_domain:
            continue
        similarity = fuzz.token_set_ratio(clean, normalise_title(candidate.title))
        if similarity >= 72:
            age_gap = abs(((ensure_utc(candidate.published_at) or candidate.fetched_at) - utcnow()).total_seconds())
            if age_gap <= within_hours * 3600 + 86400:
                matches.append(candidate)
        if len(matches) >= 5:
            break
    return matches
