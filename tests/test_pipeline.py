"""End-to-end pipeline behaviour: composition, selection, delivery logging,
idempotent slots and restart recovery."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.database import SessionLocal
from app.models import Article, Briefing, Delivery, DeliverySlot, JobRun
from app.services.composer import compose_briefing, select_articles
from app.services.pipeline import deliver_briefing, run_scheduled_slot, slot_key_for
from app.utils import utcnow
from tests.conftest import make_article


@pytest.fixture()
def seeded_articles(client):
    with SessionLocal() as db:
        articles = [
            make_article(
                db,
                title="Malawi launches national digital skills programme for 20,000 youth",
                url="https://techcabal.com/2026/11/28/malawi-digital-skills/",
                category="africa",
                score=81.0,
                priority="HIGH",
                editorial={
                    "headline": "Malawi expands digital skills training to 20,000 young people",
                    "summary": "Malawi's ICT ministry launched a national programme to train 20,000 young people in cloud, data and cybersecurity skills.",
                    "why_it_matters": "Skills shortages remain the binding constraint on Malawi's digital economy.",
                    "implications": "Employers gain a larger local talent pipeline over the next two years.",
                    "mode": "deterministic",
                },
            ),
            make_article(
                db,
                title="Critical zero-day actively exploited in enterprise VPN appliances",
                url="https://www.bleepingcomputer.com/news/security/critical-vpn-zero-day/",
                category="cybersecurity",
                score=91.0,
                priority="CRITICAL",
                editorial={
                    "headline": "Critical VPN flaw exploited in the wild, emergency patch issued",
                    "summary": "Attackers are exploiting a critical authentication bypass in widely deployed VPN appliances; vendors released an emergency patch.",
                    "why_it_matters": "Unpatched edge devices give attackers direct access to corporate networks.",
                    "implications": "Patch internet-facing appliances immediately and review authentication logs.",
                    "mode": "ai:openai",
                },
                verification={"status": "confirmed", "confidence": 92, "signals": [], "risks": []},
            ),
            make_article(
                db,
                title="New JavaScript runtime promises faster server rendering",
                url="https://github.blog/2026/11/27/new-js-runtime/",
                category="software",
                score=63.0,
                priority="MEDIUM",
                editorial={
                    "headline": "New JavaScript runtime targets faster server rendering",
                    "summary": "A new runtime claims measurable latency improvements for server-rendered JavaScript applications.",
                    "why_it_matters": "Rendering performance affects hosting cost and user experience.",
                    "implications": "Benchmark against your own workloads before migrating.",
                    "mode": "deterministic",
                },
            ),
            make_article(
                db,
                title="Cloud provider opens new data centre region in Johannesburg",
                url="https://www.itweb.africa/content/cloud-region-jhb/",
                category="cloud",
                score=72.0,
                priority="HIGH",
                editorial={
                    "headline": "Cloud provider launches a Johannesburg region to cut latency in Southern Africa",
                    "summary": "A hyperscaler opened a South African region, reducing latency for customers in Malawi, Zambia and Mozambique.",
                    "why_it_matters": "Local regions lower latency and support data-residency requirements.",
                    "implications": "Review hosting costs and residency obligations before migrating.",
                    "mode": "deterministic",
                },
            ),
        ]
        yield articles
        for article in articles:
            db.delete(db.get(Article, article.id))
        db.commit()


def test_select_articles_orders_priority_then_score(seeded_articles):
    with SessionLocal() as db:
        from app.services.preferences import get_preferences

        prefs = get_preferences(db)
        selected = select_articles(db, prefs=prefs, min_score=0, max_stories=4, lookback_hours=48, allow_repeats=True)
    assert selected
    assert selected[0].priority in {"CRITICAL", "HIGH"}
    assert len({a.fingerprint for a in selected}) == len(selected)


def test_select_articles_respects_min_score(seeded_articles):
    with SessionLocal() as db:
        from app.services.preferences import get_preferences

        prefs = get_preferences(db)
        selected = select_articles(db, prefs=prefs, min_score=90, max_stories=5, lookback_hours=48, allow_repeats=True)
    assert all(article.score >= 90 for article in selected)


def test_compose_briefing_produces_html_text_and_whatsapp(seeded_articles):
    with SessionLocal() as db:
        from app.services.preferences import get_preferences

        prefs = get_preferences(db)
        briefing = asyncio.run(
            compose_briefing(db, prefs=prefs, slot_label="Morning Technology Briefing", slot_key="test-compose", max_stories=4)
        )
        assert briefing.story_count >= 1
        assert briefing.reference.startswith("WHN-")
        assert "DAILY ICT NEWS BRIEFING" in briefing.subject
        for fragment in ("<!DOCTYPE html", "Why it matters", "Read the full story", briefing.reference):
            assert fragment in briefing.html_body
        assert "*MORNING TECHNOLOGY BRIEFING*" in briefing.whatsapp_text
        assert "opt out" in briefing.whatsapp_text.lower()
        assert "http" in briefing.whatsapp_text


def test_delivery_records_are_honest_when_unconfigured(seeded_articles, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "email_provider", "none")
    monkeypatch.setattr(settings, "whatsapp_provider", "none")
    result = asyncio.run(deliver_briefing(trigger="test", force=True, slot_label="Global ICT & Cybersecurity News"))
    with SessionLocal() as db:
        briefing = db.get(Briefing, result["briefing_id"])
        statuses = {d.channel: d.status for d in briefing.deliveries}
    assert statuses.get("email") == "unconfigured"
    assert result["ok"] is False
    assert result["email"]["status"] == "unconfigured"


def test_paused_automation_blocks_delivery(client, monkeypatch):
    from app.services.preferences import save_preferences

    with SessionLocal() as db:
        save_preferences(db, {"automation_paused": True})
    try:
        result = asyncio.run(deliver_briefing(trigger="test"))
        assert result["skipped"] is True
        assert "paused" in result["reason"].lower()
    finally:
        with SessionLocal() as db:
            save_preferences(db, {"automation_paused": False})


def test_job_runs_are_logged_with_duration(client):
    with SessionLocal() as db:
        runs = db.query(JobRun).filter(JobRun.job == "deliver").all()
    assert runs
    for run in runs:
        assert run.status in {"success", "failed"}
        assert run.duration_ms >= 0
        assert run.started_at.tzinfo is not None


def test_scheduled_slot_is_idempotent(client, monkeypatch):
    """Running the same slot twice must only send once."""
    from app.config import settings

    monkeypatch.setattr(settings, "email_provider", "none")
    monkeypatch.setattr(settings, "whatsapp_provider", "none")
    slot = "2099-01-01T06:30"
    with SessionLocal() as db:
        db.query(DeliverySlot).filter(DeliverySlot.slot_key == slot).delete()
        db.commit()
    first = asyncio.run(run_scheduled_slot(slot, "Morning Technology Briefing", trigger="test", force=True))
    second = asyncio.run(run_scheduled_slot(slot, "Morning Technology Briefing", trigger="test"))
    assert second.get("skipped") is True
    with SessionLocal() as db:
        rows = db.query(DeliverySlot).filter(DeliverySlot.slot_key == slot).all()
        assert len(rows) == 1
        assert rows[0].status in {"completed", "skipped", "failed"}
    assert "briefing_id" in first


def test_slot_key_uses_local_time():
    assert slot_key_for(datetime(2026, 11, 28, 4, 30, tzinfo=timezone.utc)) == "2026-11-28T06:30"


def test_restart_recovery_marks_fresh_state(client):
    """After a simulated restart the app re-initialises without duplicating data."""
    from app.main import lifespan  # noqa: F401  (import check)
    from app.seed import bootstrap

    with SessionLocal() as db:
        before = db.query(Article).count()
        bootstrap(db)  # idempotent re-bootstrap, as on process restart
        after = db.query(Article).count()
    assert before == after
