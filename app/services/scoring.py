"""Article classification and the news ranking engine.

Scores are fully explainable: every component is stored in
``Article.score_breakdown`` so the dashboard can show *why* a story ranked
where it did. The engine is deterministic and needs no external API, which
keeps the agent reliable when AI services are unavailable.
"""
from __future__ import annotations

import math
import re
from datetime import datetime

from app.taxonomy import (
    CATEGORIES,
    CATEGORY_BY_SLUG,
    CRITICAL_TERMS,
    HIGH_IMPACT_TERMS,
    LOW_SIGNAL_TERMS,
    OPINION_MARKERS,
)
from app.utils import hours_since, normalise_title

# Major companies whose announcements carry more weight.
TIER1_ENTITIES = {
    "openai": 5, "google": 4, "microsoft": 5, "apple": 5, "amazon": 4, "meta": 4,
    "nvidia": 5, "anthropic": 5, "samsung": 4, "intel": 4, "amd": 3, "tsmc": 4,
    "spacex": 4, "starlink": 3, "cloudflare": 3, "aws": 3, "azure": 3, "github": 3,
    "qualcomm": 3, "arm": 3, "broadcom": 3, "salesforce": 3, "oracle": 3,
}

AFRICA_TERMS = {
    "malawi", "lilongwe", "blantyre", "zambia", "zimbabwe", "tanzania", "mozambique",
    "south africa", "kenya", "nigeria", "ghana", "rwanda", "africa", "african",
    "mtn", "safaricom", "airtel", "tnm", "macra", "econet", "vodacom",
}

CYBER_IMPACT_TERMS = {
    "exploited", "breach", "ransomware", "malware", "phishing", "vulnerability",
    "zero-day", "patch", "cve", "attack", "hack", "leak", "fraud",
}


def _keyword_hits(text: str, keywords: list[str]) -> tuple[int, list[str]]:
    hits: list[str] = []
    for keyword in keywords:
        pattern = r"\b" + re.escape(keyword.lower()) + r"\b"
        if re.search(pattern, text):
            hits.append(keyword)
    return len(hits), hits


def classify(title: str, summary: str, source_category: str | None = None) -> tuple[str, float]:
    """Return (category_slug, confidence 0-1) for an article."""
    title_text = normalise_title(title)
    body_text = f"{title_text} {normalise_title(summary)}"
    scores: dict[str, float] = {}
    for category in CATEGORIES:
        title_hits, _ = _keyword_hits(title_text, category["keywords"])
        body_hits, _ = _keyword_hits(body_text, category["keywords"])
        # Title matches are worth roughly double; category weight nudges the result.
        score = (title_hits * 2.0) + body_hits
        score *= category["weight"]
        if source_category == category["slug"]:
            score += 1.5
        if score:
            scores[category["slug"]] = score
    if not scores:
        fallback = source_category if source_category in CATEGORY_BY_SLUG else "business"
        return fallback, 0.25
    best = max(scores, key=scores.get)
    total = sum(scores.values()) or 1.0
    confidence = min(scores[best] / total + min(scores[best], 10) / 40.0, 1.0)
    return best, round(confidence, 2)


def significance_score(text: str) -> tuple[float, list[str]]:
    """0-18 points for how consequential a story appears, plus reasons."""
    reasons: list[str] = []
    points = 0.0
    lower = text.lower()

    critical_hits = [t for t in CRITICAL_TERMS if t in lower]
    if critical_hits:
        points += 10
        reasons.append(f"urgent language: {critical_hits[0]}")
    high_hits = [t for t in HIGH_IMPACT_TERMS if t in lower]
    if high_hits:
        points += min(len(high_hits) * 1.6, 4)
        reasons.append(f"high-impact indicator: {high_hits[0]}")

    entities = [name for name in TIER1_ENTITIES if re.search(rf"\b{re.escape(name)}\b", lower)]
    if entities:
        points += min(max(TIER1_ENTITIES[e] for e in entities), 5)
        reasons.append(f"major company: {entities[0].title()}")

    numbers = re.findall(r"\b\d+(?:\.\d+)?\s?(?:billion|million|bn|m|%|percent)\b", lower)
    if numbers:
        points += min(len(numbers) * 1.0, 3)
        reasons.append(f"material figure: {numbers[0]}")

    return min(points, 18.0), reasons


def recency_score(published_at: datetime | None, fetched_at: datetime | None) -> tuple[float, str]:
    """0-20 points: fresh stories win, old ones are penalised."""
    if published_at:
        age = hours_since(published_at)
        if age <= 1:
            return 20.0, "published within the hour"
        if age <= 3:
            return 18.0, "published in the last 3 hours"
        if age <= 8:
            return 15.0, "published today"
        if age <= 24:
            return 11.0, "published in the last 24 hours"
        if age <= 48:
            return 6.0, "published in the last 2 days"
        if age <= 96:
            return 2.0, "published this week"
        return 0.0, "older than 4 days"
    if fetched_at and hours_since(fetched_at) <= 6:
        return 6.0, "undated, recently collected"
    return 0.0, "publication date unavailable"


def africanness(title: str, summary: str, source_region: str | None) -> tuple[float, list[str]]:
    text = f"{normalise_title(title)} {normalise_title(summary)}"
    hits = [t for t in AFRICA_TERMS if re.search(rf"\b{re.escape(t)}\b", text)]
    points = 0.0
    reasons: list[str] = []
    if source_region == "Africa":
        points += 8
        reasons.append("African newsroom")
    if hits:
        points += min(len(hits) * 2.0, 8)
        reasons.append(f"Africa relevance: {hits[0].title()}")
    return min(points, 14.0), reasons


def cyber_implications(category: str, text: str) -> tuple[float, list[str]]:
    lower = text.lower()
    hits = [t for t in CYBER_IMPACT_TERMS if t in lower]
    points = 0.0
    reasons: list[str] = []
    if category == "cybersecurity":
        points += 4
        reasons.append("core cybersecurity story")
    if hits:
        points += min(len(hits) * 1.2, 5)
        reasons.append(f"security implications: {hits[0]}")
    return min(points, 9.0), reasons


def quality_penalties(title: str, summary: str, has_date: bool) -> tuple[float, list[str]]:
    penalties = 0.0
    reasons: list[str] = []
    text = f"{title} {summary}".lower()
    low_hits = [t for t in LOW_SIGNAL_TERMS if t in text]
    if low_hits:
        penalties += 25
        reasons.append(f"low-signal content: {low_hits[0]}")
    if any(text.startswith(marker) or f" {marker}:" in text[:90] for marker in OPINION_MARKERS):
        penalties += 6
        reasons.append("opinion/analysis piece")
    if len(normalise_title(title)) < 25:
        penalties += 4
        reasons.append("very short headline")
    if not has_date:
        penalties += 6
        reasons.append("no verifiable publication date")
    if len((summary or "").strip()) < 60:
        penalties += 3
        reasons.append("thin summary")
    if re.search(r"\b(rumou?r|reportedly|unconfirmed|alleged)\b", text):
        penalties += 4
        reasons.append("unconfirmed language")
    return penalties, reasons


def score_article(
    *,
    title: str,
    summary: str,
    source_credibility: float,
    source_category: str | None,
    source_region: str | None,
    published_at: datetime | None,
    fetched_at: datetime | None,
    category: str | None = None,
) -> dict:
    """Compute a 0-100 score plus a breakdown and priority label."""
    chosen_category = category or classify(title, summary, source_category)[0]
    text = f"{title}. {summary}"

    credibility = max(0.0, min(source_credibility, 100.0)) * 0.22
    significance, sig_reasons = significance_score(text)
    recency, recency_reason = recency_score(published_at, fetched_at)
    africa, africa_reasons = africanness(title, summary, source_region)
    cyber, cyber_reasons = cyber_implications(chosen_category, text)
    penalties, penalty_reasons = quality_penalties(title, summary, published_at is not None)

    cat_weight = CATEGORY_BY_SLUG.get(chosen_category, {}).get("weight", 1.0)
    relevance = 8.0 * cat_weight

    raw = credibility + significance + recency + africa + cyber + relevance - penalties
    score = max(0.0, min(raw, 100.0))

    # Priority: urgency terms can promote a story, never a low-signal one.
    lower = text.lower()
    has_critical = any(term in lower for term in CRITICAL_TERMS)
    if score >= 82 or (has_critical and score >= 62):
        priority = "CRITICAL"
    elif score >= 66:
        priority = "HIGH"
    elif score >= 46:
        priority = "MEDIUM"
    else:
        priority = "LOW"

    reasons = [recency_reason] + sig_reasons + africa_reasons + cyber_reasons
    if penalty_reasons:
        reasons += [f"penalty — {r}" for r in penalty_reasons]

    return {
        "score": round(score, 1),
        "priority": priority,
        "category": chosen_category,
        "breakdown": {
            "credibility": round(credibility, 1),
            "significance": round(significance, 1),
            "recency": round(recency, 1),
            "africa_relevance": round(africa, 1),
            "security_implications": round(cyber, 1),
            "relevance": round(relevance, 1),
            "penalties": round(penalties, 1),
            "reasons": reasons[:8],
            "formula": "credibility + significance + recency + africa + security + relevance − penalties",
        },
    }


PRIORITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


def priority_rank(priority: str) -> int:
    return PRIORITY_ORDER.get(priority, 4)


def decayed_score(score: float, published_at: datetime | None) -> float:
    """Gently decay older scores so fresh news outranks stale news."""
    if not published_at:
        return score * 0.9
    age = hours_since(published_at)
    if age <= 12:
        return score
    return score * math.exp(-(age - 12) / 72.0)
