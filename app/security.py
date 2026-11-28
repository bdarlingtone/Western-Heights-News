"""Authentication, sessions, CSRF and rate-limiting primitives.

Design notes
------------
* Passwords are hashed with scrypt (stdlib) and a per-password random salt.
* Session tokens are split into a public id and a secret; only a SHA-256
  digest of the secret is stored, so a database leak cannot be replayed.
* CSRF tokens are HMAC-derived per session, so no extra storage is required.
* Login throttling combines a persistent per-user counter with an in-memory
  per-IP sliding window.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Iterable

from app.config import settings

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SESSION_COOKIE = "whn_session"
SESSION_TTL = timedelta(days=7)
MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=15)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters long")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(bytes.fromhex(digest_hex)),
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < 10:
        problems.append("at least 10 characters")
    if not re.search(r"[A-Za-z]", password):
        problems.append("one letter")
    if not re.search(r"\d", password):
        problems.append("one digit")
    if password.lower() in {"password", "changeme", "12345678910"}:
        problems.append("a non-common phrase")
    return problems


# ---------------------------------------------------------------------------
# Session tokens
# ---------------------------------------------------------------------------
def new_session_token() -> tuple[str, str, str]:
    """Return (session_id, raw_token, cookie_value)."""
    session_id = secrets.token_hex(16)
    token = secrets.token_urlsafe(32)
    return session_id, token, f"{session_id}.{token}"


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def parse_cookie(value: str | None) -> tuple[str, str] | None:
    if not value or "." not in value:
        return None
    session_id, token = value.split(".", 1)
    if not session_id or not token:
        return None
    return session_id, token


def csrf_token(session_id: str) -> str:
    return hmac.new(
        settings.effective_secret_key.encode("utf-8"),
        f"csrf:{session_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def csrf_valid(session_id: str, candidate: str | None) -> bool:
    if not candidate:
        return False
    return hmac.compare_digest(csrf_token(session_id), candidate)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_aware(value: datetime | None) -> datetime:
    """SQLite returns naive datetimes; normalise them to UTC-aware."""
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# In-memory sliding-window rate limiter (per process)
# ---------------------------------------------------------------------------
class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        """Register a hit. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry = int(bucket[0] + window_seconds - now) + 1
                return False, max(retry, 1)
            bucket.append(now)
            if len(self._hits) > 20_000:  # basic memory guard
                for stale in [k for k, v in self._hits.items() if not v or v[-1] < cutoff]:
                    self._hits.pop(stale, None)
            return True, 0

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


rate_limiter = SlidingWindowLimiter()


def client_ip(headers: dict, peer: str | None) -> str:
    """Resolve the client IP, honouring X-Forwarded-For only for trusted proxies."""
    if peer and settings.proxy_list and peer in settings.proxy_list:
        forwarded = headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        real_ip = headers.get("x-real-ip", "")
        if real_ip:
            return real_ip.strip()
    return peer or "unknown"


def validate_email(value: str) -> bool:
    return bool(_EMAIL_RE.match(value.strip()))


def normalise_phone(value: str) -> str:
    """Normalise a phone number to E.164 digits (no plus) for WhatsApp."""
    digits = re.sub(r"[^\d]", "", value or "")
    return digits


def sanitise_text(value: str, max_len: int = 500) -> str:
    """Strip control characters and clamp length for logs/DB fields."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value or "")
    return cleaned[:max_len].strip()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a or "", b or "")


def unique_tokens(values: Iterable[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return seen
