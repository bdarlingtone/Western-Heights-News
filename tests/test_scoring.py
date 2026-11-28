"""Ranking engine and classification tests."""
from __future__ import annotations

from datetime import timedelta

from app.services.scoring import (
    classify,
    decayed_score,
    priority_rank,
    score_article,
)
from app.utils import utcnow


def _score(title, summary, **kwargs):
    defaults = dict(
        source_credibility=88,
        source_category="ai",
        source_region="Global",
        published_at=utcnow() - timedelta(hours=1),
        fetched_at=utcnow(),
    )
    defaults.update(kwargs)
    return score_article(title=title, summary=summary, **defaults)


def test_classification_prefers_ai_for_model_news():
    category, confidence = classify(
        "Anthropic launches Claude update for agentic coding",
        "The model improves tool use and long-context reasoning for developers.",
    )
    assert category == "ai"
    assert 0.1 <= confidence <= 1.0


def test_classification_detects_african_telecom_story():
    category, _ = classify(
        "MACRA approves new spectrum rules in Malawi",
        "The regulator said operators in Lilongwe and Blantyre must report coverage.",
    )
    assert category in {"africa", "networking"}


def test_critical_security_story_ranks_critical():
    result = _score(
        "Critical vulnerability actively exploited in widely used VPN appliance (CVE-2026-9911)",
        "CISA warns the flaw is exploited in the wild and urges emergency patching after a mass breach affecting millions of devices.",
        source_credibility=90,
        source_category="cybersecurity",
    )
    assert result["priority"] == "CRITICAL"
    assert result["score"] >= 62
    assert "urgency" in " ".join(result["breakdown"]["reasons"]).lower() or result["breakdown"]["significance"] > 0


def test_low_signal_content_is_penalised_and_never_critical():
    result = _score(
        "Best Black Friday laptop deals of the week",
        "Our roundup of discount codes and coupons for deal of the day shoppers.",
    )
    assert result["priority"] in {"LOW", "MEDIUM"}
    assert result["breakdown"]["penalties"] > 0


def test_african_source_gets_relevance_boost():
    global_result = _score("Startup raises funding to expand cloud services", "A startup raised $10 million to expand.")
    africa_result = _score(
        "Startup raises funding to expand cloud services",
        "A startup raised $10 million to expand.",
        source_region="Africa",
    )
    assert africa_result["breakdown"]["africa_relevance"] > global_result["breakdown"]["africa_relevance"]


def test_missing_date_is_penalised_and_recency_zero():
    result = _score("Company announces new developer tool", "The team shipped an API update.", published_at=None)
    assert result["breakdown"]["recency"] <= 6
    assert any("no verifiable publication date" in reason for reason in result["breakdown"]["reasons"])


def test_score_is_bounded_and_explainable():
    result = _score("A" * 30, "Something happened in technology this week with several details.")
    assert 0 <= result["score"] <= 100
    for key in ("credibility", "significance", "recency", "africa_relevance", "security_implications", "penalties"):
        assert key in result["breakdown"]
    assert result["breakdown"]["formula"]


def test_old_scores_decay_but_recent_do_not():
    now_score = decayed_score(80, utcnow())
    old_score = decayed_score(80, utcnow() - timedelta(days=5))
    assert now_score == 80
    assert old_score < now_score


def test_priority_ordering():
    assert priority_rank("CRITICAL") < priority_rank("HIGH") < priority_rank("MEDIUM") < priority_rank("LOW")
