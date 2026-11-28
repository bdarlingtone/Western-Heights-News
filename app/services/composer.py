"""Briefing construction: story selection, editorial layout and formatting."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.models import Article, Briefing
from app.services.ai import draft_briefing_intro
from app.services.dedupe import find_duplicate
from app.services.preferences import active_slots
from app.services.scoring import decayed_score, priority_rank
from app.taxonomy import CATEGORY_BY_SLUG
from app.utils import (
    clamp,
    format_local,
    format_local_short,
    local_now,
    split_sentences,
    to_local,
    utcnow,
)

TEMPLATES_DIR = BASE_DIR / "templates"
_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)

SECTION_ORDER = ["ai", "cybersecurity", "networking", "software", "hardware", "cloud", "emerging", "business", "africa"]
_PRIORITY_LABEL = {"CRITICAL": "Critical", "HIGH": "High priority", "MEDIUM": "Standard", "LOW": "Brief"}


def new_reference(kind: str = "briefing") -> str:
    now = local_now()
    prefix = {"briefing": "WHN", "alert": "ALERT", "manual": "WHN"}.get(kind, "WHN")
    return f"{prefix}-{now.strftime('%Y%m%d-%H%M')}-{secrets.token_hex(2).upper()}"


def greeting_for(hour: int) -> str:
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


SLOT_GREETING = {
    "Morning Technology Briefing": "Good morning",
    "AI, Software & Developer Updates": "Here are your late-morning developer updates",
    "Global ICT & Cybersecurity News": "Good afternoon",
    "Midday ICT & Cybersecurity Update": "Good afternoon",
    "African Technology & Industry News": "Good afternoon",
    "Evening Technology Intelligence Report": "Good evening",
    "On-Demand Intelligence Briefing": "",
}


def greeting_for_slot(kind_label: str, hour: int) -> str:
    mapped = SLOT_GREETING.get(kind_label)
    return mapped if mapped else greeting_for(hour)


def select_articles(
    db: Session,
    *,
    prefs: dict,
    min_score: float | None = None,
    max_stories: int | None = None,
    lookback_hours: int | None = None,
    category_filter: list[str] | None = None,
    exclude_used_within_hours: int = 20,
    allow_repeats: bool = False,
) -> list[Article]:
    """Pick the best fresh, unused stories for a briefing."""
    min_score = prefs.get("min_score", 35.0) if min_score is None else min_score
    max_stories = prefs.get("max_stories", 8) if max_stories is None else max_stories
    lookback = prefs.get("lookback_hours", 18) if lookback_hours is None else lookback_hours
    desired_categories = set(category_filter if category_filter is not None else (prefs.get("categories") or []))
    allow_regions = set(prefs.get("regions") or {"Global", "Africa"})

    since = utcnow() - timedelta(hours=lookback)
    recency_cut_off = utcnow() - timedelta(hours=max(lookback, 48))
    reuse_cut_off = utcnow() - timedelta(hours=exclude_used_within_hours)

    query = (
        select(Article)
        .where(
            Article.is_duplicate.is_(False),
            Article.score >= min_score,
            Article.fetched_at >= recency_cut_off,
        )
        .order_by(Article.score.desc())
        .limit(400)
    )
    candidates = db.scalars(query).all()

    scored: list[tuple[float, Article]] = []
    for article in candidates:
        published = article.published_at or article.fetched_at
        if published and published < since:
            # Slightly older stories are allowed only if they are outstanding.
            if article.score < 78 or (published < utcnow() - timedelta(hours=96)):
                continue
        if not allow_repeats and article.last_used_at and article.last_used_at >= reuse_cut_off:
            continue
        if desired_categories and article.category not in desired_categories:
            continue
        if allow_regions and article.source and article.source.region not in allow_regions:
            continue
        if (article.verification or {}).get("status") == "needs_review":
            score = article.score - 8
        else:
            score = article.score
        if prefs.get("africa_boost", True) and article.source and article.source.region == "Africa":
            score += 6
        scored.append((decayed_score(score, article.published_at), article))

    scored.sort(key=lambda pair: (priority_rank(pair[1].priority), -pair[0]))
    chosen: list[Article] = []
    seen_categories: dict[str, int] = {}
    seen_fingerprints: set[str] = set()
    max_per_category = 3

    for _score, article in scored:
        if len(chosen) >= max_stories:
            break
        if article.fingerprint in seen_fingerprints:
            continue
        if seen_categories.get(article.category, 0) >= max_per_category:
            continue
        seen_categories[article.category] = seen_categories.get(article.category, 0) + 1
        seen_fingerprints.add(article.fingerprint)
        chosen.append(article)

    # Fill remaining slots if caps were restrictive.
    if len(chosen) < min(max_stories, 4):
        for _score, article in scored:
            if len(chosen) >= max_stories:
                break
            if article in chosen or article.fingerprint in seen_fingerprints:
                continue
            chosen.append(article)
            seen_fingerprints.add(article.fingerprint)

    chosen.sort(key=lambda a: (SECTION_ORDER.index(a.category) if a.category in SECTION_ORDER else 99, priority_rank(a.priority), -a.score))
    return chosen


def is_demo_article(article: Article) -> bool:
    summary = (article.summary_raw or "") + " " + str((article.editorial or {}).get("summary", ""))
    verification = article.verification or {}
    return summary.startswith("Demo data") or verification.get("status") == "demo" or "Demo data —" in summary


def story_payload(article: Article) -> dict:
    editorial = article.editorial or {}
    category = CATEGORY_BY_SLUG.get(article.category, {"name": "Technology", "emoji": "📰"})
    verification = article.verification or {}
    summary = editorial.get("summary") or clamp(article.summary_raw, 480) or "Summary unavailable."
    if not summary:
        summary = "Summary unavailable."
    published_local = to_local(article.published_at)
    corroborating = verification.get("corroborating_sources") or []
    return {
        "id": article.id,
        "headline": article.headline,
        "summary": summary,
        "why_it_matters": editorial.get("why_it_matters") or "",
        "implications": editorial.get("implications") or "",
        "category_slug": article.category,
        "category": category["name"],
        "emoji": category["emoji"],
        "priority": article.priority,
        "priority_label": _PRIORITY_LABEL.get(article.priority, "Standard"),
        "score": round(article.score or 0, 1),
        "source": article.source.name if article.source else "Unknown source",
        "source_region": article.source.region if article.source else "Global",
        "url": article.url,
        "image_url": article.image_url or "",
        "published_at": published_local.isoformat() if published_local else None,
        "published_label": format_local(article.published_at, "%d %b %Y, %H:%M") if article.published_at else "Date not stated",
        "published_short": format_local_short(article.published_at) if article.published_at else "",
        "verification_status": verification.get("status", "unverified"),
        "verification_confidence": verification.get("confidence", 0),
        "corroborating": corroborating,
        "unconfirmed": bool(editorial.get("unconfirmed")) or verification.get("status") == "needs_review",
        "ai_mode": editorial.get("mode", "deterministic"),
        "demo": is_demo_article(article),
    }


def _lead_in(stories: list[dict]) -> str:
    if not stories:
        return "No major new technology developments met the briefing threshold in this window."
    counts: dict[str, int] = {}
    for story in stories:
        counts[story["category"]] = counts.get(story["category"], 0) + 1
    top = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    themes = " and ".join(name for name, _ in top[:2])
    critical = [s for s in stories if s["priority"] == "CRITICAL"]
    africa = [s for s in stories if s["source_region"] == "Africa" or s["category_slug"] == "africa"]
    parts = [f"This edition covers {len(stories)} verified development{'s' if len(stories) != 1 else ''}, led by {themes}."]
    if critical:
        parts.append(f"{len(critical)} stor{'y requires' if len(critical) == 1 else 'ies require'} immediate attention.")
    if africa:
        parts.append(f"{len(africa)} African development{'s are' if len(africa) != 1 else ' is'} included.")
    return " ".join(parts)


DETERMINISTIC_INTRO_TEMPLATES = {
    "Morning Technology Briefing": "A concise start-of-day read on the technology developments that matter, drawn from verified primary sources and independent reporting.",
    "AI, Software & Developer Update": "The day's AI, software engineering and developer-platform movement, with the context engineering teams need.",
    "Global ICT & Cybersecurity News": "Global infrastructure, networking and threat intelligence, filtered for operational relevance.",
    "African Technology & Industry News": "Technology developments across Africa with a focus on Malawi, Southern Africa and the continent's digital economy.",
    "Evening Technology Intelligence Report": "An end-of-day synthesis of the most consequential technology stories and what they mean for the days ahead.",
    "Midday ICT & Cybersecurity Update": "The midday read on security, infrastructure and the global ICT market.",
    "On-Demand Intelligence Briefing": "A fresh scan of verified technology and ICT reporting, assembled on request.",
}


async def compose_briefing(
    db: Session,
    *,
    prefs: dict,
    kind: str = "Technology Briefing",
    slot_key: str = "manual",
    slot_label: str | None = None,
    daily_digest: bool = False,
    max_stories: int | None = None,
    min_score: float | None = None,
    lookback_hours: int | None = None,
    categories: list[str] | None = None,
    allow_repeats: bool = False,
    use_ai: bool = True,
) -> Briefing:
    """Build (but do not send) a briefing."""
    stories_models = select_articles(
        db,
        prefs=prefs,
        min_score=min_score,
        max_stories=max_stories,
        lookback_hours=lookback_hours,
        category_filter=categories,
        allow_repeats=allow_repeats,
    )
    stories = [story_payload(a) for a in stories_models]
    stories_models = [a for a in stories_models if story_payload(a)["summary"]]
    stories = [story_payload(a) for a in stories_models]

    now_local = local_now()
    kind_label = slot_label or kind
    greeting = greeting_for_slot(kind_label, now_local.hour)
    recipient_name = prefs.get("recipient_name", settings.default_recipient_name)
    reference = new_reference("briefing")

    intro = None
    if use_ai and stories:
        intro = await draft_briefing_intro(
            kind=kind_label,
            stories=stories,
            weekday=now_local.strftime("%A"),
            date_label=now_local.strftime("%d %B %Y"),
        )
    if not intro:
        intro = DETERMINISTIC_INTRO_TEMPLATES.get(kind_label, DETERMINISTIC_INTRO_TEMPLATES["On-Demand Intelligence Briefing"])
        lead = _lead_in(stories)
        intro = f"{intro} {lead}"

    subject_date = now_local.strftime("%d %B %Y")
    if kind_label == "Morning Technology Briefing":
        subject = f"DAILY ICT NEWS BRIEFING | {subject_date}"
    elif kind_label.startswith("AI"):
        subject = f"AI & TECHNOLOGY INTELLIGENCE UPDATE | {subject_date}"
    elif "Cybersecurity" in kind_label:
        subject = f"GLOBAL CYBERSECURITY & ICT ALERT | {subject_date}"
    elif kind_label.startswith("African"):
        subject = f"AFRICAN TECHNOLOGY NEWS UPDATE | {subject_date}"
    elif kind_label.startswith("Evening"):
        subject = f"EVENING TECHNOLOGY DIGEST | {subject_date}"
    else:
        subject = f"TECHNOLOGY INTELLIGENCE BRIEFING | {subject_date}"
    if len(stories) and stories[0]["priority"] == "CRITICAL":
        subject = "⚠️ " + subject
    demo_count = sum(1 for s in stories if s.get("demo"))
    if stories and demo_count == len(stories):
        subject = f"{subject} [DEMO DATA]"
    elif not stories:
        subject = f"{subject} — no major developments in this window"

    context = {
        "reference": reference,
        "subject": subject,
        "kind": kind_label,
        "greeting": greeting,
        "recipient_name": recipient_name,
        "intro": intro,
        "stories": stories,
        "story_count": len(stories),
        "date_label": now_local.strftime("%A, %d %B %Y"),
        "time_label": now_local.strftime("%H:%M"),
        "timezone_label": "CAT (Africa/Blantyre)",
        "generated_at": now_local,
        "base_url": settings.public_base_url,
        "app_name": settings.app_name,
        "sections": _section_names(stories),
        "ai_used": any(s["ai_mode"].startswith("ai") for s in stories) or (intro and use_ai),
        "critical_count": sum(1 for s in stories if s["priority"] == "CRITICAL"),
        "african_count": sum(1 for s in stories if s["source_region"] == "Africa"),
        "source_count": len({s["source"] for s in stories}),
        "slot_key": slot_key,
        "demo_count": demo_count,
        "is_demo": bool(stories) and demo_count == len(stories),
        "digest_rows": daily_digest_rows(db, now_local) if daily_digest else [],
        "is_daily_digest": daily_digest,
    }

    html_body = _env.get_template("email/briefing.html").render(**context)
    text_body = _env.get_template("email/briefing.txt").render(**context)
    whatsapp_text = render_whatsapp(context)

    briefing = Briefing(
        reference=reference,
        kind=kind_label,
        subject=subject[:300],
        slot_key=slot_key,
        scheduled_for=utcnow(),
        html_body=html_body,
        text_body=text_body,
        whatsapp_text=whatsapp_text,
        article_ids=[s["id"] for s in stories],
        story_count=len(stories),
        status="draft",
        ai_mode="ai" if context["ai_used"] else "deterministic",
    )
    db.add(briefing)
    db.commit()
    db.refresh(briefing)
    return briefing


def _section_names(stories: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for story in stories:
        group = groups.setdefault(
            story["category_slug"],
            {"slug": story["category_slug"], "name": story["category"], "emoji": story["emoji"], "stories": []},
        )
        group["stories"].append(story)
    ordered = sorted(
        groups.values(),
        key=lambda g: (SECTION_ORDER.index(g["slug"]) if g["slug"] in SECTION_ORDER else 99),
    )
    return ordered


def render_whatsapp(context: dict) -> str:
    """WhatsApp-friendly plain text, sized to the Cloud API text limit."""
    lines = [
        f"*{context['kind'].upper()}*",
        context["date_label"],
        "",
    ]
    if context.get("is_daily_digest") and context.get("digest_rows"):
        lines.append(f"*Today at a glance:* {len(context['digest_rows'])} edition(s) delivered")
        for row in context["digest_rows"]:
            lines.append(f"• {row['time']} {row['kind']} — {row['stories']} stories")
        lines.append("")
    if context.get("is_demo"):
        lines += ["⚠️ _Demonstration dataset — summaries are demo data, not live reporting._", ""]
    lines += [
        (f"{context['greeting']} {context['recipient_name'].split()[0]}," if context['greeting'] else f"Hello {context['recipient_name'].split()[0]},"),
        context["intro"],
        "",
    ]
    if not context["stories"]:
        lines += ["No major verified developments in this window. The next briefing will follow as scheduled.", ""]
    for index, story in enumerate(context["stories"], start=1):
        flag = "🚨 " if story["priority"] == "CRITICAL" else ""
        lines.append(f"{index}. {flag}*{story['headline']}*")
        summary = story["summary"]
        sentences = split_sentences(summary, limit=3)
        short = " ".join(sentences[:2]) if sentences else summary
        lines.append(clamp(short, 360))
        if story["why_it_matters"]:
            lines.append(f"_Why it matters:_ {clamp(story['why_it_matters'], 180)}")
        badge = {"confirmed": "✅ corroborated", "single_source": "☑️ single source", "needs_review": "⚠️ unconfirmed", "unverified": "☑️ source feed"}.get(story["verification_status"], "")
        meta = f"{story['source']} · {story['published_label']}"
        if badge:
            meta += f" · {badge}"
        lines.append(meta)
        lines.append(story["url"])
        lines.append("")
    lines += [
        "—",
        f"Ref: {context['reference']}",
        f"Generated {context['date_label']} at {context['time_label']} {context['timezone_label']}.",
        "You are subscribed to these briefings. To opt out, contact the sender.",
    ]
    return "\n".join(lines)


def mark_articles_used(db: Session, briefing: Briefing) -> None:
    ids = briefing.article_ids or []
    if not ids:
        return
    articles = db.scalars(select(Article).where(Article.id.in_(ids))).all()
    for article in articles:
        article.used_count = (article.used_count or 0) + 1
        article.last_used_at = utcnow()
    db.commit()


def briefing_summary(briefing: Briefing) -> dict:
    return {
        "id": briefing.id,
        "reference": briefing.reference,
        "kind": briefing.kind,
        "subject": briefing.subject,
        "status": briefing.status,
        "story_count": briefing.story_count,
        "created_at": briefing.created_at,
        "deliveries": [
            {
                "channel": d.channel,
                "status": d.status,
                "recipient": d.recipient,
                "attempts": d.attempts,
                "provider": d.provider,
                "error": d.error,
                "sent_at": d.sent_at,
            }
            for d in sorted(briefing.deliveries, key=lambda d: d.id)
        ],
    }


def daily_digest_rows(db: Session, day_local: datetime) -> list[dict]:
    """Editions delivered during one local day, newest first."""
    start = day_local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    briefings = db.scalars(
        select(Briefing)
        .where(Briefing.slot_key != "daily-digest")
        .where(Briefing.created_at >= start.astimezone(utcnow().tzinfo))
        .where(Briefing.created_at < end.astimezone(utcnow().tzinfo))
        .order_by(Briefing.created_at.asc())
    ).all()
    rows = []
    for briefing in briefings:
        rows.append(
            {
                "reference": briefing.reference,
                "kind": briefing.kind,
                "stories": briefing.story_count,
                "status": briefing.status,
                "time": to_local(briefing.created_at).strftime("%H:%M"),
                "headlines": [
                    story_headline(db, article_id) for article_id in (briefing.article_ids or [])[:3]
                ],
            }
        )
    return rows


def story_headline(db: Session, article_id: int) -> str:
    article = db.get(Article, article_id)
    return article.headline if article else "—"


def render_test_email(recipient_name: str = "Darlingtone", base_url: str = "") -> tuple[str, str]:
    """Small template used by the dashboard 'send test email' action."""
    template = _env.get_template("email/test.html")
    html = template.render(
        recipient_name=recipient_name,
        base_url=base_url or settings.public_base_url,
        generated_at=format_local(utcnow()),
    )
    text = (
        f"Western Heights News — delivery test\n\n"
        f"Hello {recipient_name},\n\n"
        "This is a live delivery test from your Technology & ICT News Intelligence Agent. "
        "If you can read this message, the email channel is configured correctly.\n\n"
        f"Generated: {format_local(utcnow())} CAT\n"
        "You can safely ignore this message."
    )
    return html, text
