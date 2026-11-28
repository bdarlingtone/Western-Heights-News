"""Typed application preferences stored in the database."""
from __future__ import annotations

import copy
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import DEFAULT_PREFERENCES, AppSetting
from app.utils import utcnow

SLOT_META = {
    "five": [
        ("06:30", "Morning Technology Briefing"),
        ("09:30", "AI, Software & Developer Updates"),
        ("12:30", "Global ICT & Cybersecurity News"),
        ("15:30", "African Technology & Industry News"),
        ("19:30", "Evening Technology Intelligence Report"),
    ],
    "three": [
        ("07:00", "Morning Technology Briefing"),
        ("13:00", "Midday ICT & Cybersecurity Update"),
        ("19:00", "Evening Technology Intelligence Report"),
    ],
}

SLOT_KIND = {
    "06:30": "Morning Technology Briefing",
    "07:00": "Morning Technology Briefing",
    "09:30": "AI, Software & Developer Update",
    "12:30": "Global ICT & Cybersecurity News",
    "13:00": "Midday ICT & Cybersecurity Update",
    "15:30": "African Technology & Industry News",
    "19:30": "Evening Technology Intelligence Report",
    "19:00": "Evening Technology Intelligence Report",
    "manual": "On-Demand Intelligence Briefing",
}

_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class PreferenceError(ValueError):
    pass


def _row(db: Session) -> AppSetting:
    row = db.get(AppSetting, "preferences")
    if not row:
        row = AppSetting(key="preferences", value=copy.deepcopy(DEFAULT_PREFERENCES))
        db.add(row)
        db.commit()
    return row


def get_preferences(db: Session) -> dict:
    row = _row(db)
    merged = copy.deepcopy(DEFAULT_PREFERENCES)
    if isinstance(row.value, dict):
        merged.update(row.value)
    # Environment defaults for recipients (used the first time only)
    if not merged.get("email_recipient"):
        merged["email_recipient"] = settings.default_email_recipient
    if not merged.get("whatsapp_recipient"):
        merged["whatsapp_recipient"] = settings.default_whatsapp_recipient
    if not merged.get("recipient_name"):
        merged["recipient_name"] = settings.default_recipient_name
    return merged


def save_preferences(db: Session, updates: dict) -> dict:
    current = get_preferences(db)
    validated = validate_updates(current, updates)
    current.update(validated)
    row = _row(db)
    row.value = current
    db.commit()
    return current


def validate_updates(current: dict, updates: dict) -> dict:
    clean: dict[str, Any] = {}

    if "schedule_mode" in updates:
        mode = str(updates["schedule_mode"]).lower()
        if mode not in {"three", "five"}:
            raise PreferenceError("schedule_mode must be 'three' or 'five'")
        clean["schedule_mode"] = mode

    for key in ("three_slots", "five_slots"):
        if key in updates and updates[key] is not None:
            slots = updates[key]
            if not isinstance(slots, list) or not slots:
                raise PreferenceError(f"{key} must be a non-empty list")
            normalised = sorted({str(s).strip() for s in slots})
            if len(normalised) != (3 if key == "three_slots" else 5):
                raise PreferenceError(f"{key} must contain exactly {3 if key == 'three_slots' else 5} times")
            for slot in normalised:
                if not _HHMM.match(slot):
                    raise PreferenceError(f"Invalid time '{slot}' — use HH:MM (24-hour)")
            clean[key] = normalised

    mode = updates.get("schedule_mode", current.get("schedule_mode", "five"))
    if "schedule_mode" in updates and mode == "three" and current.get("three_slots") == ["07:00", "13:00", "19:00"]:
        # Retain the default trio; no extra action needed.
        pass

    if "email_enabled" in updates:
        clean["email_enabled"] = bool(updates["email_enabled"])
    if "whatsapp_enabled" in updates:
        clean["whatsapp_enabled"] = bool(updates["whatsapp_enabled"])
    if "automation_paused" in updates:
        clean["automation_paused"] = bool(updates["automation_paused"])
    if "africa_boost" in updates:
        clean["africa_boost"] = bool(updates["africa_boost"])
    if "daily_digest_enabled" in updates:
        clean["daily_digest_enabled"] = bool(updates["daily_digest_enabled"])

    if "min_score" in updates:
        try:
            value = float(updates["min_score"])
        except (TypeError, ValueError):
            raise PreferenceError("min_score must be a number")
        if not 0 <= value <= 100:
            raise PreferenceError("min_score must be between 0 and 100")
        clean["min_score"] = round(value, 1)

    if "max_stories" in updates:
        try:
            value = int(updates["max_stories"])
        except (TypeError, ValueError):
            raise PreferenceError("max_stories must be an integer")
        if not 1 <= value <= 20:
            raise PreferenceError("max_stories must be between 1 and 20")
        clean["max_stories"] = value

    if "lookback_hours" in updates:
        try:
            value = int(updates["lookback_hours"])
        except (TypeError, ValueError):
            raise PreferenceError("lookback_hours must be an integer")
        if not 6 <= value <= 72:
            raise PreferenceError("lookback_hours must be between 6 and 72")
        clean["lookback_hours"] = value

    if "collect_interval_minutes" in updates:
        try:
            value = int(updates["collect_interval_minutes"])
        except (TypeError, ValueError):
            raise PreferenceError("collect_interval_minutes must be an integer")
        if not 15 <= value <= 360:
            raise PreferenceError("collect_interval_minutes must be between 15 and 360")
        clean["collect_interval_minutes"] = value

    if "categories" in updates:
        if not isinstance(updates["categories"], list):
            raise PreferenceError("categories must be a list")
        clean["categories"] = [str(c) for c in updates["categories"]][:20]

    if "regions" in updates:
        if not isinstance(updates["regions"], list):
            raise PreferenceError("regions must be a list")
        allowed = {"Global", "Africa"}
        regions = {str(r) for r in updates["regions"]} & allowed
        clean["regions"] = sorted(regions) or ["Global", "Africa"]

    for key in ("email_recipient", "whatsapp_recipient", "recipient_name"):
        if key in updates:
            value = str(updates[key]).strip()
            if key == "email_recipient":
                if "@" not in value or "." not in value.split("@")[-1]:
                    raise PreferenceError("A valid email recipient is required")
            if key == "whatsapp_recipient":
                digits = re.sub(r"\D", "", value)
                if not 8 <= len(digits) <= 15:
                    raise PreferenceError("WhatsApp number must be in international format (8-15 digits)")
                value = digits
            if not value:
                raise PreferenceError(f"{key} cannot be empty")
            clean[key] = value[:300]

    return clean


SLOT_LABELS = {slot: label for slots in SLOT_META.values() for slot, label in slots}


def active_slots(prefs: dict) -> list[tuple[str, str]]:
    mode = prefs.get("schedule_mode", "five")
    slots = prefs.get(f"{mode}_slots") or [s for s, _ in SLOT_META[mode]]
    # A mode's slots must match its preset length; ignore stale data otherwise.
    if len(slots) != len(SLOT_META[mode]):
        slots = [s for s, _ in SLOT_META[mode]]
    return [(s, SLOT_LABELS.get(s) or SLOT_KIND.get(s, "Technology Briefing")) for s in sorted(slots)]


def next_slots(prefs: dict, count: int = 5, now: datetime | None = None, tz=None) -> list[dict]:
    tz = tz or settings.tz
    now_local = (now or utcnow()).astimezone(tz)
    slots = active_slots(prefs)
    upcoming: list[dict] = []
    for day_offset in range(0, 4):
        day = now_local + timedelta(days=day_offset)
        for slot, label in slots:
            hour, minute = (int(p) for p in slot.split(":"))
            when = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if when > now_local:
                upcoming.append(
                    {
                        "slot": slot,
                        "label": label,
                        "local_datetime": when,
                        "utc_datetime": when.astimezone(timezone.utc),
                        "slot_key": when.strftime("%Y-%m-%dT%H:%M"),
                    }
                )
        if len(upcoming) >= count:
            break
    return upcoming[:count]


def slots_for_day(prefs: dict, day: datetime, tz=None) -> list[dict]:
    tz = tz or settings.tz
    local_day = day.astimezone(tz)
    out = []
    for slot, label in active_slots(prefs):
        hour, minute = (int(p) for p in slot.split(":"))
        when = local_day.replace(hour=hour, minute=minute, second=0, microsecond=0)
        out.append({"slot": slot, "label": label, "local_datetime": when, "utc_datetime": when.astimezone(timezone.utc)})
    return out


def is_due(prefs: dict, slot: str, now: datetime | None = None, tz=None, grace_minutes: int = 90) -> tuple[bool, datetime]:
    """Is `slot` due today (within the grace window) and not yet past?"""
    tz = tz or settings.tz
    now_local = (now or utcnow()).astimezone(tz)
    hour, minute = (int(p) for p in slot.split(":"))
    due_local = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    delta_minutes = (now_local - due_local).total_seconds() / 60
    return (-1 <= delta_minutes <= grace_minutes), due_local.astimezone(timezone.utc)
