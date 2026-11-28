"""Africa/Blantyre scheduling behaviour and timezone safety."""
from __future__ import annotations

from datetime import datetime, timezone

from app.services.preferences import (
    PreferenceError,
    active_slots,
    next_slots,
    slots_for_day,
    validate_updates,
)
from app.utils import slot_datetime

FIVE = ["06:30", "09:30", "12:30", "15:30", "19:30"]
THREE = ["07:00", "13:00", "19:00"]


def _prefs(mode="five"):
    return {
        "schedule_mode": mode,
        "five_slots": FIVE,
        "three_slots": THREE,
        "timezone": "Africa/Blantyre",
    }


def test_default_five_daily_slots():
    slots = [slot for slot, _ in active_slots(_prefs("five"))]
    assert slots == FIVE


def test_switching_to_three_daily_slots():
    slots = [slot for slot, _ in active_slots(_prefs("three"))]
    assert slots == THREE


def test_slot_conversion_uses_cat_offset():
    """CAT is UTC+2 all year, so 06:30 local is 04:30 UTC."""
    day = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    when = slot_datetime(day, "06:30")
    assert when.hour == 4 and when.minute == 30
    assert when == datetime(2026, 11, 28, 4, 30, tzinfo=timezone.utc)


def test_no_daylight_saving_shift_across_the_year():
    """Africa/Blantyre has no DST: winter and summer map to the same offset."""
    january = slot_datetime(datetime(2026, 1, 15, 12, tzinfo=timezone.utc), "19:30")
    july = slot_datetime(datetime(2026, 7, 15, 12, tzinfo=timezone.utc), "19:30")
    assert january.hour == 17 and january.minute == 30
    assert july.hour == 17 and july.minute == 30


def test_next_slots_advance_past_today_and_wrap_to_tomorrow():
    # 20:00 CAT == 18:00 UTC — all of today's slots have passed.
    now = datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)
    upcoming = next_slots(_prefs("five"), count=3, now=now)
    assert [s["slot"] for s in upcoming] == ["06:30", "09:30", "12:30"]
    assert upcoming[0]["local_datetime"].day == 29


def test_next_slots_between_briefings():
    # 10:00 CAT == 08:00 UTC -> next is 12:30, then 15:30, then 19:30.
    now = datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc)
    upcoming = next_slots(_prefs("five"), count=3, now=now)
    assert [s["slot"] for s in upcoming] == ["12:30", "15:30", "19:30"]
    assert all(s["local_datetime"].day == 28 for s in upcoming)


def test_slots_for_day_returns_utc_instants():
    day = datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc)
    slots = slots_for_day(_prefs("three"), day)
    assert len(slots) == 3
    assert slots[0]["utc_datetime"] == datetime(2026, 11, 28, 5, 0, tzinfo=timezone.utc)


def test_validation_accepts_custom_slots():
    clean = validate_updates(_prefs(), {"five_slots": ["05:00", "08:15", "11:45", "16:00", "20:30"]})
    assert clean["five_slots"] == sorted(["05:00", "08:15", "11:45", "16:00", "20:30"])


def test_validation_rejects_wrong_count_and_bad_times():
    for payload in (
        {"five_slots": ["06:30", "09:30"]},
        {"five_slots": ["06:30", "09:30", "12:30", "15:30", "25:00"]},
        {"schedule_mode": "seven"},
        {"min_score": 140},
        {"max_stories": 0},
        {"whatsapp_recipient": "abc"},
    ):
        try:
            validate_updates(_prefs(), payload)
        except PreferenceError:
            continue
        raise AssertionError(f"Expected PreferenceError for {payload}")
