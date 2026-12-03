"""Shared utilities: timezone handling, text shaping, small helpers."""
from __future__ import annotations

import hashlib
import html
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Iterable

from app.config import settings

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_URL_RE = re.compile(r"https?://[^\s<>\"]+")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“])")


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------
def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def local_now() -> datetime:
    return utcnow().astimezone(settings.tz)


def to_local(value: datetime | None) -> datetime | None:
    value = ensure_utc(value)
    return value.astimezone(settings.tz) if value else None


def slot_datetime(day: datetime, hhmm: str) -> datetime:
    """Convert a local date + 'HH:MM' into an aware UTC datetime."""
    hour, minute = (int(p) for p in hhmm.split(":", 1))
    local = day.astimezone(settings.tz).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return local.astimezone(timezone.utc)


def format_local(value: datetime | None, pattern: str = "%d %B %Y, %H:%M") -> str:
    local = to_local(value)
    return local.strftime(pattern) if local else "—"


def format_local_short(value: datetime | None) -> str:
    return format_local(value, "%d %b %H:%M")


def human_age(value: datetime | None) -> str:
    value = ensure_utc(value)
    if not value:
        return "date unknown"
    delta = utcnow() - value
    seconds = int(delta.total_seconds())
    if seconds < 0:
        return "just now"
    if seconds < 3600:
        return f"{max(seconds // 60, 1)}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def hours_since(value: datetime | None) -> float:
    value = ensure_utc(value)
    if not value:
        return 999.0
    return max((utcnow() - value).total_seconds() / 3600.0, 0.0)


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------
def strip_html(value: str | None) -> str:
    if not value:
        return ""
    text = _TAG_RE.sub(" ", value)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def clamp(value: str, limit: int, suffix: str = "…") -> str:
    value = (value or "").strip()
    if len(value) <= limit:
        return value
    cut = value[: limit - 1].rsplit(" ", 1)[0]
    return (cut or value[: limit - 1]).rstrip(" ,;:") + suffix


def split_sentences(text: str, limit: int = 8) -> list[str]:
    clean = strip_html(text)
    if not clean:
        return []
    parts = [p.strip() for p in _SENTENCE_RE.split(clean) if p.strip()]
    return parts[:limit]


def first_sentences(text: str, count: int = 2, max_chars: int = 460) -> str:
    sentences = split_sentences(text, limit=max(count, 1))
    if not sentences:
        return clamp(strip_html(text), max_chars)
    out = ""
    for sentence in sentences[:count]:
        candidate = f"{out} {sentence}".strip()
        if len(candidate) > max_chars and out:
            break
        out = candidate
    return clamp(out, max_chars)


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")[:80]


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "ignore")).hexdigest()


def extract_urls(text: str) -> list[str]:
    return _URL_RE.findall(text or "")


def chunk_text(text: str, limit: int = 3600, prefix_fmt: str = "") -> list[str]:
    """Split text into chunks <= limit, preferring paragraph boundaries."""
    text = (text or "").strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        window = remaining[:limit]
        cut = window.rfind("\n\n")
        if cut < limit * 0.55:
            cut = window.rfind("\n")
        if cut < limit * 0.55:
            cut = window.rfind(". ")
        if cut < limit * 0.55:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip("\n ")
    if prefix_fmt and len(chunks) > 1:
        total = len(chunks)
        chunks = [prefix_fmt.format(index=i + 1, total=total) + c for i, c in enumerate(chunks)]
    return chunks


def unique_in_order(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = (value or "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(value.strip())
    return out


def normalise_title(value: str) -> str:
    text = strip_html(value).lower()
    text = re.sub(r"^(live|breaking|update|exclusive|opinion|analysis)\s*[:\-–]\s*", "", text)
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return _WS_RE.sub(" ", text).strip()


def safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def safe_float(value, default: float = 0.0) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def pct(part: float, total: float) -> float:
    if not total:
        return 0.0
    return round(100.0 * part / total, 1)


def window_bounds(hours: int) -> tuple[datetime, datetime]:
    end = utcnow()
    return end - timedelta(hours=hours), end
