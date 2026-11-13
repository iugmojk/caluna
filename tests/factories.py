"""Factory functions for creating test data.

All data is synthetic — no real calendar names, emails, or
personal information. Use these factories in tests to create
CalunaEvent instances with sensible defaults.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from caluna.models.events import CalunaEvent, Reminder


def make_event(**overrides: Any) -> CalunaEvent:
    """Create a CalunaEvent with sensible synthetic defaults.

    Any keyword argument matching a CalunaEvent field will override
    the default value.
    """
    defaults: dict[str, Any] = {
        "uid": "synth-uid-001",
        "summary": "Synthetic Test Meeting",
        "description": "Synthetic event for unit testing.",
        "location": "Test Room 42",
        "start": datetime(2025, 1, 15, 14, 0, 0, tzinfo=timezone.utc),
        "end": datetime(2025, 1, 15, 15, 0, 0, tzinfo=timezone.utc),
        "is_all_day": False,
        "timezone": "UTC",
        "status": "confirmed",
        "sequence": 0,
    }
    defaults.update(overrides)
    return CalunaEvent(**defaults)


def make_recurring_event(**overrides: Any) -> CalunaEvent:
    """Create a recurring CalunaEvent with RRULE."""
    defaults: dict[str, Any] = {
        "uid": "synth-uid-rec-001",
        "summary": "Synthetic Recurring Meeting",
        "recurrence_rules": ("RRULE:FREQ=DAILY;COUNT=30",),
    }
    defaults.update(overrides)
    return make_event(**defaults)


def make_allday_event(**overrides: Any) -> CalunaEvent:
    """Create an all-day CalunaEvent."""
    defaults: dict[str, Any] = {
        "uid": "synth-uid-allday-001",
        "summary": "Synthetic All Day Event",
        "start": date(2025, 1, 20),
        "end": date(2025, 1, 21),
        "is_all_day": True,
        "timezone": None,
    }
    defaults.update(overrides)
    return make_event(**defaults)


def make_reminder(
    method: str = "popup",
    minutes_before: int = 15,
) -> Reminder:
    """Create a Reminder instance."""
    return Reminder(method=method, minutes_before=minutes_before)
