"""Base protocol for calendar sources.

Defines the interface that all calendar source implementations
must satisfy. The sync engine depends only on this protocol,
not on any specific calendar provider.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from caluna.models.events import CalunaEvent



class SourceUnavailableError(RuntimeError):
    """The source could not be read this cycle, but nothing indicates a change.

    Raised for transient conditions (an unreachable subscription feed). The
    previous sync state is kept; the engine retries on the next cycle and only
    reports a failure once the outage outlasts its grace period.
    """

class SyncResult:
    """Result of an incremental sync operation.

    Attributes:
        created: Events that were created since the last sync.
        modified: Events that were modified since the last sync.
        deleted_uids: UIDs of events that were deleted since the last sync.
        new_sync_token: The new sync token to store for the next sync.
    """

    def __init__(
        self,
        *,
        created: list[CalunaEvent] | None = None,
        modified: list[CalunaEvent] | None = None,
        deleted_uids: list[str] | None = None,
        new_sync_token: str | None = None,
    ) -> None:
        self.created = created or []
        self.modified = modified or []
        self.deleted_uids = deleted_uids or []
        self.new_sync_token = new_sync_token


class CalendarInfo:
    """Basic information about a calendar."""

    def __init__(self, *, calendar_id: str, display_name: str, color: str | None = None) -> None:
        self.calendar_id = calendar_id
        self.display_name = display_name
        self.color = color


class CalendarSource(Protocol):
    """Protocol for read-only calendar source providers.

    Implementations must never modify the source calendar.
    """

    def connect(self) -> None:
        """Establish connection to the calendar provider."""
        ...

    def list_calendars(self) -> list[CalendarInfo]:
        """List all available calendars."""
        ...

    def get_events(self, calendar_id: str) -> list[CalunaEvent]:
        """Get all events from a calendar (full sync)."""
        ...

    def get_changes(self, calendar_id: str, sync_token: str | None) -> SyncResult:
        """Get changes since the last sync (incremental sync).

        If sync_token is None, performs a full sync.
        If the sync_token is expired, raises SyncTokenExpiredError.
        """
        ...
