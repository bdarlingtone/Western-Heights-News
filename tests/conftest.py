"""Test fixtures: isolated database, live app client and provider doubles."""
from __future__ import annotations

import os

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SECRET_KEY", "t" * 64)
os.environ.setdefault("ENABLE_SCHEDULER", "false")
os.environ.setdefault("DATABASE_URL", "sqlite:///./instance/test.db")
os.environ.setdefault("EMAIL_PROVIDER", "none")
os.environ.setdefault("WHATSAPP_PROVIDER", "none")
os.environ.setdefault("ADMIN_PASSWORD", "TestPassword123")
os.environ.setdefault("ADMIN_EMAIL", "admin@test.local")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

DB_PATH = Path("instance/test.db")


@pytest.fixture(scope="session", autouse=True)
def _fresh_database():
    if DB_PATH.exists():
        DB_PATH.unlink()
    from app.database import init_db
    from app.seed import bootstrap

    init_db()
    from app.database import SessionLocal

    with SessionLocal() as db:
        bootstrap(db)
    yield
    if DB_PATH.exists():
        DB_PATH.unlink()


@pytest.fixture(scope="session")
def client(_fresh_database):
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def login(client: TestClient) -> TestClient:
    response = client.post(
        "/login",
        data={"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return client


@pytest.fixture(scope="session")
def auth_client(client):
    return login(client)


@pytest.fixture(scope="session")
def csrf(auth_client) -> str:
    from app.services.preferences import get_preferences  # noqa: F401
    from app.database import SessionLocal

    with SessionLocal() as db:
        from sqlalchemy import select

        from app.models import SessionRecord

        record = db.scalars(select(SessionRecord).where(SessionRecord.revoked.is_(False))).first()
        from app.security import csrf_token

        return csrf_token(record.id) if record else ""


def make_article(db, **overrides):
    """Insert a realistic article for pipeline tests."""
    from datetime import timedelta

    from app.models import Article
    from app.services.dedupe import fingerprint, url_hash
    from app.utils import utcnow

    defaults = {
        "title": "OpenAI releases new reasoning model for enterprise agents",
        "url": f"https://techcrunch.com/2026/11/28/openai-reasoning-{utcnow().timestamp()}/",
        "category": "ai",
        "summary_raw": (
            "OpenAI announced a new reasoning model aimed at enterprise agents, with improved tool use "
            "and lower inference costs. The company said the model will be available through its API."
        ),
        "published_at": utcnow() - timedelta(hours=2),
        "fetched_at": utcnow(),
        "score": 74.0,
        "priority": "HIGH",
        "enrichment_status": "done",
        "editorial": {
            "headline": "OpenAI ships a lower-cost reasoning model for enterprise agents",
            "summary": "OpenAI released a reasoning model tuned for enterprise agents, with better tool use and lower cost.",
            "why_it_matters": "Cost declines broaden which teams can deploy agentic automation.",
            "implications": "Review vendor pricing and guardrails before adopting it.",
            "mode": "deterministic",
        },
        "verification": {"status": "confirmed", "confidence": 88, "signals": ["Publication date verified"], "risks": []},
        "fingerprint": fingerprint(overrides.get("title", "OpenAI releases new reasoning model for enterprise agents")),
    }
    defaults.update(overrides)
    defaults["url_hash"] = url_hash(defaults["url"])
    article = Article(**defaults)
    db.add(article)
    db.commit()
    db.refresh(article)
    return article
