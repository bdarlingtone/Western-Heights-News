"""Authentication, authorisation, CSRF and API surface tests."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.security import hash_password, password_problems, verify_password


def test_password_hashing_roundtrip():
    digest = hash_password("Str0ngPassphrase")
    assert digest.startswith("scrypt$")
    assert verify_password("Str0ngPassphrase", digest)
    assert not verify_password("wrong", digest)
    assert verify_password("x", digest) is False


def test_password_policy():
    assert password_problems("short")
    assert password_problems("alllettersnodigits")
    assert not password_problems("GoodPassw0rd")


def test_protected_pages_redirect_when_anonymous(client):
    for path in ("/dashboard", "/news", "/settings", "/deliveries"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303, path
        assert "/login" in response.headers.get("location", "")


def test_api_requires_session(client):
    response = client.get("/api/v1/summary")
    assert response.status_code == 401


def test_private_preview_requires_token(client):
    assert client.get("/briefings/999/preview").status_code == 404


def test_login_rejects_bad_password(client):
    response = client.post("/login", data={"email": "admin@test.local", "password": "nope"})
    assert response.status_code == 200
    assert "Incorrect email address or password" in response.text


def test_successful_login_and_session_cookie(client):
    response = client.post(
        "/login",
        data={"email": "admin@test.local", "password": "TestPassword123"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard"
    cookie = response.cookies.get("whn_session")
    assert cookie and "." in cookie
    # harden expectations
    set_cookie = " ".join(response.headers.get_list("set-cookie"))
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    client.get("/logout")


def test_login_is_open_redirect_safe(client):
    response = client.post(
        "/login",
        data={"email": "admin@test.local", "password": "TestPassword123", "next": "//evil.example"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/dashboard"
    client.get("/logout")


def test_security_headers_present(client):
    response = client.get("/login")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert "Referrer-Policy" in response.headers


def test_no_store_on_dashboard(auth_client):
    response = auth_client.get("/dashboard")
    assert response.status_code == 200
    assert response.headers.get("Cache-Control") == "no-store"
    assert "Operations overview" in response.text


def test_settings_form_rejects_missing_csrf(auth_client):
    response = auth_client.post(
        "/actions/preferences",
        data={"schedule_mode": "three", "csrf_token": "bogus"},
        follow_redirects=False,
    )
    assert response.status_code == 403


def test_settings_form_updates_schedule(auth_client, csrf):
    response = auth_client.post(
        "/actions/preferences",
        data={
            "csrf_token": csrf,
            "schedule_mode": "three",
            "min_score": "42",
            "max_stories": "6",
            "lookback_hours": "20",
            "collect_interval_minutes": "45",
            "email_recipient": "bdarlingtone@gmail.com",
            "whatsapp_recipient": "265994455265",
            "recipient_name": "Darlingtone Bemah",
            "email_enabled": "on",
            "whatsapp_enabled": "on",
            "regions": ["Global", "Africa"],
            "three_slots": "07:00, 13:00, 19:00",
            "five_slots": "06:30, 09:30, 12:30, 15:30, 19:30",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "flash=ok" in response.headers["location"]

    schedule = auth_client.get("/api/v1/schedule").json()
    assert schedule["mode"] == "three"
    assert [slot for slot, _ in schedule["slots"]] == ["07:00", "13:00", "19:00"]
    summary = auth_client.get("/api/v1/summary").json()
    assert summary["preferences"]["schedule_mode"] == "three"

    # restore the five-a-day default for the rest of the suite
    auth_client.post(
        "/actions/preferences",
        data={
            "csrf_token": csrf,
            "schedule_mode": "five",
            "min_score": "35",
            "max_stories": "8",
            "lookback_hours": "24",
            "collect_interval_minutes": "60",
            "email_enabled": "on",
            "whatsapp_enabled": "on",
            "regions": ["Global", "Africa"],
            "three_slots": "07:00, 13:00, 19:00",
            "five_slots": "06:30, 09:30, 12:30, 15:30, 19:30",
        },
        follow_redirects=False,
    )


def test_invalid_preferences_rejected(auth_client, csrf):
    response = auth_client.post(
        "/actions/preferences",
        data={"csrf_token": csrf, "schedule_mode": "five", "min_score": "99", "max_stories": "50",
              "lookback_hours": "18", "collect_interval_minutes": "60",
              "five_slots": "06:30, 09:30, 12:30, 15:30, 19:30", "three_slots": "07:00, 13:00, 19:00"},
        follow_redirects=False,
    )
    assert "flash=error" in response.headers["location"]


def test_sources_endpoint_lists_seeded_feeds(auth_client):
    payload = auth_client.get("/api/v1/sources").json()
    names = {item["name"] for item in payload["items"]}
    assert {"TechCrunch", "BleepingComputer", "TechCabal", "CISA News"} <= names
    africa = [item for item in payload["items"] if item["region"] == "Africa"]
    assert len(africa) >= 5


def test_article_listing_and_search_empty_is_safe(auth_client):
    payload = auth_client.get("/api/v1/articles?limit=5").json()
    assert payload["total"] >= 0
    assert isinstance(payload["items"], list)
    search = auth_client.get("/api/v1/articles?q=nonexistent-term-xyz").json()
    assert search["total"] == 0


def test_articles_are_never_duplicated_in_listing(auth_client):
    items = auth_client.get("/api/v1/articles?limit=100").json()["items"]
    urls = [item["url"] for item in items]
    assert len(urls) == len(set(urls))


def test_viewer_role_cannot_run_collection(auth_client, csrf):
    # downgrade then restore to prove RBAC is enforced
    from app.database import SessionLocal
    from app.models import User

    with SessionLocal() as db:
        user = db.query(User).filter(User.email == "admin@test.local").first()
        original = user.role
        user.role = "viewer"
        db.commit()
    try:
        response = auth_client.post("/actions/collect", data={"csrf_token": csrf}, follow_redirects=False)
        assert response.status_code == 403
    finally:
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == "admin@test.local").first()
            user.role = original
            db.commit()


def test_automation_trigger_requires_bearer(client):
    response = client.post("/api/v1/trigger/collect")
    assert response.status_code == 401
    response = client.post("/api/v1/trigger/collect", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401
    assert client.post("/api/v1/trigger/unknown", headers={"Authorization": "Bearer x"}).status_code == 404


def test_health_endpoints(client):
    live = client.get("/healthz").json()
    assert live["status"] == "ok" and live["timezone"] == "Africa/Blantyre"
    detail = client.get("/api/health").json()
    assert detail["database"] == "ok"
    assert detail["scheduler"]["timezone"] == "Africa/Blantyre"
    assert "email" in detail["providers"]
