"""HTTP dependencies: sessions, role checks, CSRF and request helpers."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Role, SessionRecord, User
from app.security import (
    SESSION_COOKIE,
    SESSION_TTL,
    client_ip,
    csrf_token,
    csrf_valid,
    ensure_aware,
    new_session_token,
    parse_cookie,
    rate_limiter,
    token_digest,
    utcnow,
)

PUBLIC_PATHS = {"/login", "/logout", "/healthz", "/api/health", "/robots.txt", "/favicon.ico"}


class AuthError(HTTPException):
    def __init__(self, detail: str = "Authentication required", status_code: int = 401):
        super().__init__(status_code=status_code, detail=detail)


def _redirect_login() -> HTTPException:
    return HTTPException(status_code=303, detail="Redirecting to sign-in")


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    raw = request.cookies.get(SESSION_COOKIE)
    parsed = parse_cookie(raw)
    if not parsed:
        return None
    session_id, token = parsed
    record = db.get(SessionRecord, session_id)
    if not record or record.revoked:
        return None
    if ensure_aware(record.expires_at) < datetime.now(timezone.utc):
        return None
    if token_digest(token) != record.token_hash:
        return None
    user = db.get(User, record.user_id)
    if not user or not user.is_active:
        return None
    if user.locked_until and ensure_aware(user.locked_until) > datetime.now(timezone.utc):
        return None
    request.state.session_id = session_id
    request.state.csrf_token = csrf_token(session_id)
    return user


def require_user(request: Request, user: User | None = Depends(get_current_user)) -> User:
    if user is None:
        if request.url.path.startswith("/api/"):
            raise AuthError("Sign in required")
        raise HTTPException(status_code=303, detail="Sign in required", headers={"Location": "/login"})
    return user


def require_editor(user: User = Depends(require_user)) -> User:
    if user.role not in {Role.ADMIN.value, Role.EDITOR.value}:
        raise HTTPException(status_code=403, detail="Editorial or administrator role required")
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    if user.role != Role.ADMIN.value:
        raise HTTPException(status_code=403, detail="Administrator role required")
    return user


def verify_csrf(request: Request, token: str | None) -> None:
    session_id = getattr(request.state, "session_id", None)
    if not session_id or not csrf_valid(session_id, token):
        raise HTTPException(status_code=403, detail="Invalid or expired security token. Reload the page and try again.")


def rate_limit(request: Request, key: str, limit: int, window: int) -> None:
    ip = client_ip(dict(request.headers), request.client.host if request.client else None)
    allowed, retry = rate_limiter.hit(f"{key}:{ip}", limit=limit, window_seconds=window)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Too many requests. Try again in {retry} seconds.",
            headers={"Retry-After": str(retry)},
        )


def create_session(db: Session, user: User, request: Request) -> tuple[str, SessionRecord]:
    session_id, token, cookie_value = new_session_token()
    record = SessionRecord(
        id=session_id,
        user_id=user.id,
        expires_at=utcnow() + SESSION_TTL,
        user_agent=(request.headers.get("user-agent") or "")[:300],
        ip_address=client_ip(dict(request.headers), request.client.host if request.client else None),
    )
    # token_hash is set by the caller via record mutation because the model
    # stores only the digest.
    record.token_hash = token_digest(token)
    db.add(record)
    db.commit()
    return cookie_value, record
