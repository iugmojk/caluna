"""Event models for Caluna.

Defines the normalized internal representation of calendar events used
throughout the sync engine. These models are protocol-agnostic — they
don't depend on iCalendar or Google Calendar specifics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class Reminder:
    """A reminder/alarm attached to an event."""

    method: str  # e.g., "popup", "email"
    minutes_before: int


@dataclass(frozen=True)
class CalunaEvent:
    """Normalized representation of a calendar event.

    This is the internal model used by the sync engine. Events from
    iCloud (iCalendar) and Google Calendar are both converted to and
    from this format.

    Frozen to ensure immutability during processing.
    """

    # Identity
    uid: str  # iCalendar UID (stable, source of truth)

    # Required temporal fields
    start: datetime | date
    end: datetime | date
    is_all_day: bool

    # Optional content fields
    summary: str | None = None
    description: str | None = None
    location: str | None = None
    timezone: str | None = None  # IANA timezone ID (e.g., "Europe/Paris")

    # Recurrence
    recurrence_rules: tuple[str, ...] = ()  # RRULE, RDATE, EXDATE strings
    recurrence_id: str | None = None  # Set for modified occurrences
    # Parsed RECURRENCE-ID: which occurrence of the series this override replaces.
    # recurrence_id stays the raw string because it is part of the database key.
    original_start: datetime | date | None = None

    # Metadata
    status: str = "confirmed"  # "confirmed", "tentative", "cancelled"
    color: str | None = None  # Hex color or name
    reminders: tuple[Reminder, ...] = ()
    sequence: int = 0  # iCalendar SEQUENCE number
    last_modified: datetime | None = None
    etag: str | None = None  # CalDAV ETag

    # Debug/recovery
    raw_ical: str = field(default="", repr=False)  # Raw iCalendar data
