"""Populate a *clearly labelled* demonstration dataset.

This exists so the dashboard can be evaluated (and screenshotted) without
outbound internet access to news feeds. Every summary is prefixed with
"Demo data —" and verification is marked ``demo``. It never pretends to be
real reporting.

Usage:
    python -m scripts.seed_demo          # add demo articles + briefings
    python -m scripts.seed_demo --wipe   # remove demo data only

Real deployments should skip this entirely.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Article, Briefing, Delivery, JobRun, Source  # noqa: E402
from app.seed import bootstrap  # noqa: E402
from app.services.composer import compose_briefing, mark_articles_used  # noqa: E402
from app.services.dedupe import fingerprint, url_hash  # noqa: E402
from app.services.preferences import get_preferences  # noqa: E402
from app.services.scoring import classify, score_article  # noqa: E402
from app.utils import utcnow  # noqa: E402

PREFIX = "Demo data — "

DEMO_STORIES = [
    {
        "source": "OpenAI News",
        "title": "OpenAI introduces a smaller reasoning model tuned for enterprise agents",
        "url": "https://openai.com/news/",
        "age_hours": 2,
        "summary": "OpenAI released a lighter reasoning model aimed at agentic workloads, claiming lower latency and cheaper inference for tool-heavy tasks. The company said the model is available through its API with expanded rate limits for enterprise customers.",
        "why": "Cheaper reasoning broadens the set of workflows that can be automated end to end.",
        "implication": "Engineering teams should re-benchmark agent cost profiles and revisit guardrails.",
        "mode": "ai:openai",
    },
    {
        "source": "BleepingComputer",
        "title": "Critical zero-day in enterprise VPN appliances exploited in the wild",
        "url": "https://www.bleepingcomputer.com/",
        "age_hours": 3,
        "summary": "Attackers are exploiting an authentication bypass in widely deployed VPN appliances, security researchers warned. Vendors issued an emergency patch after reports of intrusions at several organisations across Europe and Asia.",
        "why": "Internet-facing edge appliances give attackers a direct route into corporate networks.",
        "implication": "Patch immediately, hunt for indicators and review authentication logs for anomalies.",
        "mode": "ai:openai",
    },
    {
        "source": "TechCabal",
        "title": "Malawi expands national digital skills programme to 20,000 young people",
        "url": "https://techcabal.com/",
        "age_hours": 5,
        "summary": "Malawi's ICT ministry said it will train 20,000 young people in cloud, data and cybersecurity skills through a partnership with private providers. The programme targets districts outside Lilongwe and Blantyre, where digital employment opportunities remain limited.",
        "why": "Skills shortages remain a binding constraint on Malawi's digital economy.",
        "implication": "Employers gain a larger local talent pipeline over the next two years.",
        "mode": "deterministic",
    },
    {
        "source": "GitHub Blog",
        "title": "GitHub adds repository-level AI code review to general availability",
        "url": "https://github.blog/",
        "age_hours": 6,
        "summary": "GitHub made AI-assisted code review available to all repositories, including private projects. The feature comments on pull requests and flags potential security issues, with administrators able to restrict which models process source code.",
        "why": "Review automation changes how quickly defects and unsafe patterns are caught.",
        "implication": "Teams should confirm data-retention settings before enabling it on sensitive repositories.",
        "mode": "deterministic",
    },
    {
        "source": "Cloud Blog (Google)",
        "title": "Cloud provider opens a Johannesburg region, cutting latency for Southern Africa",
        "url": "https://cloud.google.com/blog/",
        "age_hours": 8,
        "summary": "A new hyperscale cloud region in Johannesburg reduces round-trip latency for customers in Malawi, Zambia and Mozambique. The provider also announced local data-residency commitments and expanded partner support.",
        "why": "Regional infrastructure lowers latency and supports residency requirements.",
        "implication": "Review hosting cost, migration effort and residency obligations before relocating workloads.",
        "mode": "deterministic",
    },
    {
        "source": "Light Reading",
        "title": "Operators pledge faster 5G rollout after spectrum release in Southern Africa",
        "url": "https://www.lightreading.com/",
        "age_hours": 9,
        "summary": "Several mobile operators outlined accelerated 5G deployment plans after regulators released additional mid-band spectrum. Analysts expect fixed-wireless access to grow fastest in areas without fibre.",
        "why": "Access technology economics decide how quickly broadband reaches underserved districts.",
        "implication": "Enterprises should reassess WAN and backup-connectivity options.",
        "mode": "deterministic",
    },
    {
        "source": "Ars Technica",
        "title": "Quantum error-correction experiment reports sustained logical-qubit stability",
        "url": "https://arstechnica.com/",
        "age_hours": 11,
        "summary": "A research group reported maintaining a logical qubit with reduced error rates for longer than previously demonstrated. Independent researchers described the result as incremental but meaningful for error-correction roadmaps.",
        "why": "Error correction, not raw qubit count, is the practical gate for useful quantum machines.",
        "implication": "Security teams should keep post-quantum migration planning on the roadmap.",
        "mode": "deterministic",
    },
    {
        "source": "Semiconductor Engineering",
        "title": "Chipmaker unveils data-centre GPU aimed at inference efficiency",
        "url": "https://semiengineering.com/",
        "age_hours": 13,
        "summary": "A chipmaker announced a data-centre accelerator focused on inference throughput per watt, targeting the growing cost of serving large models. Availability is expected next quarter with limited initial supply.",
        "why": "Inference cost is now the dominant operating expense for AI services.",
        "implication": "Capacity planners should model workload mix before committing to new hardware.",
        "mode": "deterministic",
    },
    {
        "source": "Krebs on Security",
        "title": "Ransomware crew shifts to exploiting unpatched backup servers",
        "url": "https://krebsonsecurity.com/",
        "age_hours": 15,
        "summary": "An established ransomware group is targeting backup infrastructure that lacks recent patches, according to incident responders. Encrypted backups have left several victims unable to restore without paying.",
        "why": "Backup systems are the recovery plan of last resort and are now a primary target.",
        "implication": "Verify offline backups and test restoration paths this week.",
        "mode": "deterministic",
    },
    {
        "source": "TechCrunch",
        "title": "African fintech platform raises funding to expand into Malawi and Zambia",
        "url": "https://techcrunch.com/",
        "age_hours": 17,
        "summary": "A payments platform operating in East Africa raised new funding to enter Malawi and Zambia. The company said it will integrate with local mobile-money operators and hire in-country compliance staff.",
        "why": "Cross-border payments friction is a persistent cost for regional businesses.",
        "implication": "Merchants should assess fees and settlement times against current providers.",
        "mode": "deterministic",
    },
    {
        "source": "The Hacker News",
        "title": "Supply-chain attack compromises a popular developer package",
        "url": "https://thehackernews.com/",
        "age_hours": 19,
        "summary": "A widely used open-source package was compromised after a maintainer account was taken over, researchers said. Malicious versions attempted to exfiltrate environment variables during installation.",
        "why": "Developer tooling is an efficient path to thousands of downstream systems.",
        "implication": "Audit lockfiles, pin versions and rotate any secrets exposed on affected CI runners.",
        "mode": "deterministic",
    },
    {
        "source": "ITWeb Africa",
        "title": "Southern African data-centre capacity expands amid cloud demand",
        "url": "https://itweb.africa/",
        "age_hours": 21,
        "summary": "New colocation capacity is coming online in South Africa and Zambia as enterprise cloud adoption accelerates. Operators cited demand from financial services and government digitisation programmes.",
        "why": "Local capacity affects cost, latency and resilience for regional enterprises.",
        "implication": "Procurement teams should revisit multi-site resilience assumptions.",
        "mode": "deterministic",
    },
    {
        "source": "The Verge",
        "title": "Smartphone makers push on-device AI features at the mid-range",
        "url": "https://www.theverge.com/",
        "age_hours": 23,
        "summary": "Several manufacturers are shipping on-device AI features in mid-range handsets, enabled by more capable neural processors. Analysts said the shift could accelerate adoption in price-sensitive markets.",
        "why": "On-device processing changes privacy and connectivity trade-offs for mainstream users.",
        "implication": "App teams should test AI features on lower-cost hardware.",
        "mode": "deterministic",
    },
    {
        "source": "CISA News",
        "title": "Agency publishes guidance on securing operational technology networks",
        "url": "https://www.cisa.gov/news-events",
        "age_hours": 26,
        "summary": "A cybersecurity agency published updated guidance for securing industrial control systems, emphasising network segmentation and continuous asset inventory. The guidance is voluntary but widely referenced by regulators.",
        "why": "Operational technology incidents carry physical, not just digital, consequences.",
        "implication": "Asset owners should map exposure and validate segmentation controls.",
        "mode": "deterministic",
    },
]


def seed_articles(db) -> list[Article]:
    now = utcnow()
    created: list[Article] = []
    demo_sources: dict[str, Source] = {}
    for item in DEMO_STORIES:
        source = demo_sources.get(item["source"])
        if not source:
            source = Source(
                name=f"{item['source']} (demo)",
                feed_url=f"https://demo.local/{item['source'].lower().replace(' ', '-')}",
                website_url=item["url"],
                category="africa" if item["source"] in {"TechCabal", "ITWeb Africa"} else "business",
                region="Africa" if item["source"] in {"TechCabal", "ITWeb Africa"} else "Global",
                credibility=88,
                is_builtin=False,
                enabled=False,
            )
            db.add(source)
            db.commit()
            demo_sources[item["source"]] = source
        published = now - timedelta(hours=item["age_hours"])
        category, _ = classify(item["title"], item["summary"], source.category)
        scored = score_article(
            title=item["title"],
            summary=item["summary"],
            source_credibility=source.credibility,
            source_category=source.category,
            source_region=source.region,
            published_at=published,
            fetched_at=now,
            category=category,
        )
        exists = db.scalar(
            select(Article).where(
                Article.summary_raw.like(f"{PREFIX}%"), Article.title == item["title"]
            )
        )
        if exists:
            continue
        article = Article(
            source_id=source.id,
            category=scored["category"],
            title=item["title"],
            url=item["url"],
            url_hash=url_hash(item["url"] + item["title"]),
            canonical_url=item["url"] + "#" + str(abs(hash(item["title"])) % 10000),
            summary_raw=PREFIX + item["summary"],
            published_at=published,
            fetched_at=now,
            score=scored["score"],
            priority=scored["priority"],
            score_breakdown=scored["breakdown"],
            fingerprint=fingerprint(item["title"]),
            enrichment_status="done",
            editorial={
                "headline": item["title"],
                "summary": PREFIX + item["summary"],
                "why_it_matters": item["why"],
                "implications": item["implication"],
                "claims": [],
                "unconfirmed": False,
                "mode": item["mode"],
            },
            verification={
                "status": "demo",
                "confidence": 0,
                "signals": ["Demonstration record — not live reporting"],
                "risks": ["Demo dataset"],
                "corroborating_sources": [],
            },
        )
        db.add(article)
        db.commit()
        db.refresh(article)
        created.append(article)
    return created


async def compose_demo_briefings(db) -> None:
    prefs = get_preferences(db)
    plans = [
        ("Morning Technology Briefing", "06:30", 8, 0),
        ("Global ICT & Cybersecurity News", "12:30", 6, 4),
    ]
    for label, slot, max_stories, backdate_days in plans:
        briefing = await compose_briefing(
            db,
            prefs={**prefs, "lookback_hours": 48},
            slot_label=label,
            slot_key=f"demo-{slot}",
            max_stories=max_stories,
            min_score=0,
            allow_repeats=True,
            use_ai=False,
        )
        if backdate_days:
            briefing.created_at = utcnow() - timedelta(days=backdate_days)
        # Record representative delivery outcomes without pretending they were sent.
        db.add(Delivery(briefing_id=briefing.id, channel="email", recipient=prefs["email_recipient"],
                        status="unconfigured", provider="none", attempts=1,
                        error="Demo record — email provider not configured in this environment"))
        db.add(Delivery(briefing_id=briefing.id, channel="whatsapp", recipient=prefs["whatsapp_recipient"],
                        status="skipped", provider="none", attempts=0,
                        error="Demo record — WhatsApp opt-in not confirmed"))
        db.commit()
        mark_articles_used(db, briefing)


def add_demo_jobs(db) -> None:
    for index, (job, detail, status) in enumerate(
        [
            ("collect", "Demo dataset: 44 sources polled, 14 articles stored, 2 duplicates filtered", "success"),
            ("deliver", "Demo briefing composed with 8 stories", "success"),
            ("cleanup", "Retention cleanup completed", "success"),
            ("deliver", "Demo record — email provider not configured", "failed"),
        ]
    ):
        started = utcnow() - timedelta(hours=4 - index)
        db.add(
            JobRun(
                job=job,
                trigger="demo-seed",
                status=status,
                detail=detail,
                stats={"demo": True},
                started_at=started,
                finished_at=started + timedelta(seconds=12 + index * 3),
                duration_ms=(12 + index * 3) * 1000,
            )
        )
    db.commit()


def wipe(db) -> None:
    """Delete only demonstration records, however they were created."""
    demo_articles = db.scalars(select(Article).where(Article.summary_raw.like(f"{PREFIX}%"))).all()
    demo_article_ids = [a.id for a in demo_articles]
    if demo_article_ids:
        db.query(Briefing).filter(Briefing.article_ids.isnot(None)).all()  # touch, keeps type hints honest
        for briefing in db.scalars(select(Briefing)).all():
            ids = briefing.article_ids or []
            if ids and set(ids) & set(demo_article_ids):
                db.delete(briefing)
        db.query(Article).filter(Article.id.in_(demo_article_ids)).delete(synchronize_session=False)
    demo_sources = db.scalars(select(Source).where(Source.feed_url.like("https://demo.local/%"))).all()
    for source in demo_sources:
        db.delete(source)
    for briefing in db.scalars(select(Briefing).where(Briefing.subject.like("%[DEMO DATA]%"))).all():
        db.delete(briefing)
    db.query(JobRun).filter(JobRun.trigger == "demo-seed").delete(synchronize_session=False)
    db.commit()
    print("Demo data removed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed or clear the demonstration dataset")
    parser.add_argument("--wipe", action="store_true", help="remove demo data instead of adding it")
    args = parser.parse_args()

    init_db()
    with SessionLocal() as db:
        bootstrap(db)
        if args.wipe:
            wipe(db)
            return
        # Idempotent: clear any previous demo run before recreating it.
        wipe(db)
        articles = seed_articles(db)
        asyncio.run(compose_demo_briefings(db))
        add_demo_jobs(db)
        print(f"Seeded {len(articles)} demo articles and 2 demo briefings.")
        print("Every summary is prefixed with 'Demo data —'. Run with --wipe before going live.")


if __name__ == "__main__":
    main()
