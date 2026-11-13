"""Base protocol for calendar destinations.

Defines the interface that all calendar destination implementations
must satisfy. The sync engine depends only on this protocol,
not on any specific calendar provider.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from caluna.models.events import CalunaEvent
    from caluna.sources.base import CalendarInfo


class CalendarDestination(Protocol):
    """Protocol for writable calendar destination providers.

    Implementations handle creating, updating, and deleting events
    in the destination calendar. Only events owned by Caluna
    (identified by extended properties) should be modified.
    """

    def connect(self) -> None:
        """Establish connection to the calendar provider."""
        ...

    def list_calendars(self) -> list[CalendarInfo]:
        """List all available calendars."""
        ...

    def create_calendar(self, display_name: str, color: str | None = None) -> str:
        """Create a new calendar and return its ID."""
        ...

    def create_event(
        self,
        calendar_id: str,
        event: CalunaEvent,
        *,
        source_uid: str,
        mapping_name: str,
    ) -> str:
        """Create an event and return the destination event ID.

        The source_uid and mapping_name are stored as extended
        properties for ownership tracking and recovery.
        """
        ...

    def update_event(
        self,
        calendar_id: str,
        dest_event_id: str,
        event: CalunaEvent,
        *,
        source_uid: str,
        mapping_name: str,
    ) -> None:
        """Update an existing event in the destination."""
        ...

    def upsert_instance(
        self,
        calendar_id: str,
        master_event_id: str,
        event: CalunaEvent,
        *,
        source_uid: str,
        mapping_name: str,
    ) -> str:
        """Apply a recurrence override to its occurrence of an existing series.

        Returns the destination ID of the occurrence.
        """
        ...

    def delete_event(self, calendar_id: str, dest_event_id: str) -> None:
        """Delete an event from the destination.

        Only events previously created by Caluna should be deleted.
        """
        ...

    def get_event(self, calendar_id: str, dest_event_id: str) -> CalunaEvent | None:
        """Get a single event by its destination ID, or None if not found."""
        ...

    def find_events_by_source_uid(
        self, calendar_id: str, source_uid: str
    ) -> list[dict[str, str]]:
        """Find events with a specific source UID in extended properties.

        Used for mapping recovery when the SQLite database is lost.
        Returns a list of dicts with 'dest_event_id' and 'mapping_name'.
        """
        ...
