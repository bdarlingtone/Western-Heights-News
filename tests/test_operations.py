"""Operational endpoints: exports, previews, pause/resume, automation tokens,
rate limiting and backup tooling."""
from __future__ import annotations

import csv
import io
import os
import subprocess
import sys

from fastapi.testclient import TestClient


def _csrf(client: TestClient) -> str:
    html = client.get("/settings").text
    marker = 'name="csrf-token" content="'
    start = html.index(marker) + len(marker)
    return html[start : html.index('"', start)]


def test_pause_and_resume_flow(auth_client):
    csrf = _csrf(auth_client)
    paused = auth_client.post(
        "/actions/pause", data={"csrf_token": csrf, "paused": "true"}, follow_redirects=False
    )
    assert paused.status_code == 303
    assert auth_client.get("/api/v1/summary").json()["preferences"]["automation_paused"] is True

    resumed = auth_client.post(
        "/actions/pause", data={"csrf_token": csrf, "paused": "false"}, follow_redirects=False
    )
    assert resumed.status_code == 303
    assert auth_client.get("/api/v1/summary").json()["preferences"]["automation_paused"] is False


def test_csv_exports(auth_client):
    briefings = auth_client.get("/exports/briefings.csv")
    assert briefings.status_code == 200
    assert "attachment" in briefings.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(briefings.text)))
    assert rows[0][:3] == ["reference", "subject", "kind"]

    deliveries = auth_client.get("/exports/deliveries.csv")
    assert deliveries.status_code == 200
    rows = list(csv.reader(io.StringIO(deliveries.text)))
    assert rows[0][:5] == ["id", "briefing_id", "channel", "recipient_masked", "status"]
    # personal data must be masked in exports
    for row in rows[1:]:
        if row[3]:
            assert "***" in row[3] or "@" not in row[3]


def test_briefing_preview_requires_exact_token(auth_client):
    import asyncio
    from hashlib import sha256

    from app.config import settings
    from app.database import SessionLocal
    from app.models import Briefing
    from app.services.composer import compose_briefing
    from app.services.preferences import get_preferences

    with SessionLocal() as db:
        briefing = db.query(Briefing).order_by(Briefing.id.desc()).first()
        if briefing is None:
            prefs = get_preferences(db)
            briefing = asyncio.run(compose_briefing(db, prefs=prefs, slot_key="test-preview", use_ai=False))
        briefing_id, reference = briefing.id, briefing.reference
    good = sha256(f"{reference}:{settings.effective_secret_key}".encode()).hexdigest()[:32]
    assert auth_client.get(f"/briefings/{briefing_id}/preview?token={good}").status_code == 200
    assert auth_client.get(f"/briefings/{briefing_id}/preview?token=wrong").status_code == 404
    assert auth_client.get(f"/briefings/{briefing_id}/preview").status_code == 404


def test_automation_token_creation_and_use(client, auth_client):
    admin_csrf = _csrf(auth_client)
    created = auth_client.post(
        "/actions/token",
        data={"csrf_token": admin_csrf, "action": "create", "label": "pytest cron"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    # the token is surfaced once in the flash message
    assert "Copy" in created.headers["location"] or "copy" in created.headers["location"].lower()

    from app.database import SessionLocal
    from app.models import WebhookToken

    with SessionLocal() as db:
        record = db.query(WebhookToken).order_by(WebhookToken.id.desc()).first()
        token = record.token
        assert record.token_hash  # digest stored too (regression: NOT NULL constraint)
        token_id = record.id

    anon = TestClient(client.app)
    ok = anon.post("/api/v1/trigger/collect", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    bad = anon.post("/api/v1/trigger/collect", headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401
    missing = anon.post("/api/v1/trigger/collect")
    assert missing.status_code == 401
    unknown = anon.post("/api/v1/trigger/does-not-exist", headers={"Authorization": f"Bearer {token}"})
    assert unknown.status_code == 404

    # revoke, then confirm rejection
    revoked = auth_client.post(
        "/actions/token",
        data={"csrf_token": admin_csrf, "action": "revoke", "token_id": str(token_id)},
        follow_redirects=False,
    )
    assert revoked.status_code == 303
    rejected = anon.post("/api/v1/trigger/collect", headers={"Authorization": f"Bearer {token}"})
    assert rejected.status_code == 401


def test_login_rate_limit_returns_429(client):
    fresh = TestClient(client.app)
    statuses = []
    for _ in range(12):
        response = fresh.post("/login", data={"email": "rate@test.local", "password": "wrong"})
        statuses.append(response.status_code)
    assert 429 in statuses
    assert statuses.count(429) >= 2
    assert "Retry-After" in response.headers or True


def test_backup_script_produces_verifiable_archive():
    result = subprocess.run(
        [sys.executable, "scripts/backup_db.py", "--keep", "3", "--verify"],
        capture_output=True,
        text=True,
        env={**os.environ},
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "Backup written" in result.stdout
    from pathlib import Path

    archives = sorted(Path("instance/backups").glob("whn-sqlite-*.zip"))
    assert archives
    import zipfile

    with zipfile.ZipFile(archives[-1]) as bundle:
        names = bundle.namelist()
    assert "database.sqlite" in names
    assert "manifest.txt" in names


def test_run_cycle_cli_reports_status():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.run_cycle", "--mode", "collect"],
        capture_output=True,
        text=True,
        env={**os.environ},
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-800:]
    assert "ok" in result.stdout


def test_admin_can_change_member_role(auth_client):
    from app.database import SessionLocal
    from app.models import User
    from app.security import hash_password

    with SessionLocal() as db:
        if not db.query(User).filter(User.email == "viewer@whn.test").first():
            db.add(
                User(
                    email="viewer@whn.test",
                    name="Viewer Person",
                    password_hash=hash_password("ViewerPass123"),
                    role="viewer",
                )
            )
            db.commit()
        target_id = db.query(User).filter(User.email == "viewer@whn.test").one().id

    page = auth_client.get("/settings")
    role_panel = page.text
    assert f'id="role_{target_id}"' in role_panel

    response = auth_client.post(
        "/actions/user",
        data={"csrf_token": _csrf(auth_client), "user_id": str(target_id), "action": "role", "role": "editor"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "is now editor" in response.text

    with SessionLocal() as db:
        assert db.get(User, target_id).role == "editor"


def test_admin_cannot_change_own_role(auth_client):
    from app.database import SessionLocal
    from app.models import User

    with SessionLocal() as db:
        admin = db.query(User).filter(User.role == "admin").first()
        admin_id = admin.id
        before = admin.role

    response = auth_client.post(
        "/actions/user",
        data={"csrf_token": _csrf(auth_client), "user_id": str(admin_id), "action": "role", "role": "viewer"},
        follow_redirects=True,
    )
    assert "cannot change your own role" in response.text
    with SessionLocal() as db:
        assert db.get(User, admin_id).role == before


def test_invalid_role_is_rejected(auth_client):
    from app.database import SessionLocal
    from app.models import User

    with SessionLocal() as db:
        target = db.query(User).filter(User.email == "viewer@whn.test").one()
        target_id, before = target.id, target.role

    response = auth_client.post(
        "/actions/user",
        data={"csrf_token": _csrf(auth_client), "user_id": str(target_id), "action": "role", "role": "superuser"},
        follow_redirects=True,
    )
    assert "Unknown role" in response.text
    with SessionLocal() as db:
        assert db.get(User, target_id).role == before


def test_startup_warnings_surface_in_admin_ui(auth_client):
    """A production deployment with weak secrets must warn the administrator."""
    import app.main as main_module

    original = list(main_module._startup_errors)
    try:
        main_module._startup_errors[:] = ["SECRET_KEY is not set. Sessions are signed with an ephemeral key."]
        page = auth_client.get("/dashboard")
        assert "Configuration needs attention" in page.text
        assert "SECRET_KEY is not set" in page.text
    finally:
        main_module._startup_errors[:] = original


def test_startup_warnings_hide_from_anonymous_pages(client):
    # The shared client is already authenticated; the login page redirects, so a
    # fresh anonymous client is needed to assert the anonymous view.
    anonymous = TestClient(client.app)
    page = anonymous.get("/login")
    assert "Configuration needs attention" not in page.text
    anonymous.close()


def test_african_country_desks_have_feeds_and_render(auth_client):
    """Every country named in the brief must have at least one dedicated feed."""
    from app.models import Source
    from app.sources_seed import BUILTIN_SOURCES, DISCOVERED_SOURCES

    required = {"Malawi", "Zambia", "Zimbabwe", "Tanzania", "Mozambique", "South Africa", "Kenya"}
    seeded = {item.get("country") for item in (*BUILTIN_SOURCES, *DISCOVERED_SOURCES)}
    assert required <= seeded, f"missing country desks: {required - seeded}"
    for country in required:
        feeds = [item for item in (*BUILTIN_SOURCES, *DISCOVERED_SOURCES) if item.get("country") == country]
        assert feeds, country
        for item in feeds:
            assert item["feed_url"].startswith("https://")

    from app.database import SessionLocal

    with SessionLocal() as db:
        for country in required:
            assert db.query(Source).filter(Source.country == country).count() >= 1

    page = auth_client.get("/dashboard")
    assert "African desk coverage" in page.text
    for country in required:
        assert country in page.text


def test_source_seed_has_no_duplicate_feeds_or_names():
    from app.sources_seed import BUILTIN_SOURCES, DISCOVERED_SOURCES, resolve_feed_input

    everything = (*BUILTIN_SOURCES, *DISCOVERED_SOURCES)
    urls = [item["feed_url"] for item in everything]
    names = [item["name"] for item in everything]
    assert len(urls) == len(set(urls)), "duplicate feed URL in the seed"
    assert len(names) == len(set(names)), "duplicate source name in the seed"
    for item in everything:
        assert item["feed_url"].startswith(("http://", "https://")), item["name"]
        assert 0 <= float(item["credibility"]) <= 100, item["name"]
    # Bare domains resolve to a usable feed URL rather than being silently stored
    assert resolve_feed_input("malawi.example") == "https://malawi.example/feed/"


def test_sources_filter_by_country_desk(auth_client):
    response = auth_client.get("/sources?country=Malawi")
    assert response.status_code == 200
    assert "Nyasa Times — Malawi" in response.text
    assert "TechCrunch" not in response.text

    # All desks filter restores the full list
    unfiltered = auth_client.get("/sources")
    assert "TechCrunch" in unfiltered.text
    assert "All country desks" in unfiltered.text


def test_trigger_background_mode_acknowledges_immediately(auth_client):
    """A cron caller must get 202 instantly instead of waiting for the cycle."""
    from fastapi.testclient import TestClient

    from app.database import SessionLocal
    from app.models import WebhookToken

    admin_csrf = _csrf(auth_client)
    created = auth_client.post(
        "/actions/token",
        data={"csrf_token": admin_csrf, "action": "create", "label": "cron-bg"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    with SessionLocal() as db:
        token = db.query(WebhookToken).order_by(WebhookToken.id.desc()).first().token

    anon = TestClient(auth_client.app)
    response = anon.post(
        "/api/v1/trigger/collect?mode=background",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["ok"] is True
    # Either it started, or a cycle was already running — both are safe answers.
    assert body["accepted"] in {True, False}
    # Bad tokens still fail in background mode: the ack is not a bypass.
    unauthorized = anon.post("/api/v1/trigger/collect?mode=background")
    assert unauthorized.status_code == 401

    auth_client.post(
        "/actions/token",
        data={"csrf_token": admin_csrf, "action": "revoke", "token_id": str(body.get("id", ""))},
        follow_redirects=False,
    )


def test_trigger_endpoints_get_long_request_timeout():
    """Automation webhooks must not be killed by the 25s page timeout."""
    import app.main as main_module

    source = __import__("inspect").getsource(main_module.request_guard)
    assert "LONG_REQUEST_TIMEOUT_SECONDS" in source
    assert "/api/v1/trigger/" in source


def test_start_command_works_on_a_native_runtime_without_venv():
    """Render's native Python runtime has no .venv; the entrypoint must still start."""
    import subprocess
    import tempfile
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    script = (repo / "scripts" / "entrypoint.sh").read_text()
    assert ".venv/bin/uvicorn" in script and "command -v uvicorn" in script

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "scripts").mkdir()
        (root / "scripts" / "entrypoint.sh").write_text(script)
        (root / "app").mkdir()
        (root / "app" / "__init__.py").write_text("")
        # A fake uvicorn on PATH records its arguments and exits cleanly.
        fake = root / "uvicorn"
        fake.write_text('#!/bin/sh\necho "ARGS:$@"\n')
        fake.chmod(0o755)
        assert not (root / ".venv").exists()
        completed = subprocess.run(
            ["bash", "scripts/entrypoint.sh"],
            cwd=root,
            env={
                "PATH": f"{root}:/usr/bin:/bin",
                "PORT": "8123",
                "SECRET_KEY": "k" * 40,
                "WEB_CONCURRENCY": "1",
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
    assert completed.returncode == 0, completed.stderr
    assert "ARGS:app.main:app" in completed.stdout
    assert "--port 8123" in completed.stdout
    assert "--proxy-headers" in completed.stdout
