"""First-run bootstrap: schema content, admin user, sources and categories."""
from __future__ import annotations

import logging
import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import INSTANCE_DIR, settings
from app.models import Category, Recipient, Role, Source, User
from app.security import hash_password
from app.services.collector import seed_sources
from app.sources_seed import BUILTIN_SOURCES, DISCOVERED_SOURCES
from app.taxonomy import CATEGORIES

logger = logging.getLogger(__name__)


def seed_categories(db: Session) -> int:
    created = 0
    for index, item in enumerate(CATEGORIES):
        if db.scalar(select(Category).where(Category.slug == item["slug"])):
            continue
        db.add(
            Category(
                slug=item["slug"],
                name=item["name"],
                emoji=item["emoji"],
                description=item["description"],
                enabled=True,
                sort_order=index,
                keywords=item["keywords"],
                is_builtin=True,
            )
        )
        created += 1
    if created:
        db.commit()
    return created


def ensure_recipients(db: Session) -> None:
    if (db.scalar(select(func.count(Recipient.id))) or 0) > 0:
        return
    db.add(
        Recipient(
            name=settings.default_recipient_name,
            channel="email",
            address=settings.default_email_recipient,
            enabled=True,
            verified=False,
            notes="Primary recipient (bootstrap default)",
        )
    )
    db.add(
        Recipient(
            name=settings.default_recipient_name,
            channel="whatsapp",
            address=settings.default_whatsapp_recipient,
            enabled=True,
            verified=settings.whatsapp_opt_in_confirmed,
            notes="Primary WhatsApp recipient; opt-in must be confirmed with Meta",
        )
    )
    db.commit()


def ensure_admin(db: Session) -> str | None:
    """Create the bootstrap administrator. Returns a generated password, if any."""
    if (db.scalar(select(func.count(User.id))) or 0) > 0:
        return None

    password = settings.admin_password
    generated: str | None = None
    if not password:
        password = secrets.token_urlsafe(9) + "Aa1"
        generated = password
    user = User(
        name=settings.admin_name or "Administrator",
        email=(settings.admin_email or "admin@example.com").lower().strip(),
        password_hash=hash_password(password),
        role=Role.ADMIN.value,
        is_active=True,
    )
    db.add(user)
    db.commit()
    if generated:
        logger.warning(
            "Created administrator %s with a generated password. It is written to "
            "instance/initial-admin-password.txt — change it after first login.",
            user.email,
        )
        try:
            INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
            (INSTANCE_DIR / "initial-admin-password.txt").write_text(
                f"email: {user.email}\npassword: {generated}\n\n"
                "Change this password immediately after your first login, then delete this file.\n",
                encoding="utf-8",
            )
        except OSError:
            logger.warning("Could not write the initial password file; use ADMIN_PASSWORD instead.")
    return generated


def bootstrap(db: Session) -> None:
    seed_categories(db)
    created_sources = seed_sources(db, BUILTIN_SOURCES)
    created_discovered = seed_sources(db, DISCOVERED_SOURCES)
    ensure_recipients(db)
    ensure_admin(db)
    from app.services.preferences import get_preferences

    get_preferences(db)
    if created_sources or created_discovered:
        logger.info("Seeded %s curated news sources", created_sources + created_discovered)
