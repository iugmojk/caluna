"""Configuration data models for Caluna.

Defines the structure of the TOML configuration file as Python
dataclasses. These models are used for validation and type-safe
access to configuration values throughout the application.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MappingFilters:
    """Optional filters to restrict which events are synced."""

    title_contains: str | None = None
    title_not_contains: str | None = None
    title_regex: str | None = None


@dataclass
class MappingRules:
    """Transformation rules applied to events during sync.

    Each rule controls how a specific event field is handled:
    - "copy": copy the field as-is from the source
    - "remove": omit the field in the destination
    - "prefix:TEXT": prepend TEXT to the field (title only)
    - "replace:TEXT": replace the field with TEXT (title only)
    """

    title: str = "copy"
    description: str = "copy"
    location: str = "copy"
    reminders: str = "copy"
    notes: str = "copy"
    color: str = "copy"


@dataclass
class MappingDestination:
    """Destination Google Calendar for a mapping.

    Either ``display_name`` (for auto-creation) or ``calendar_id``
    (for an existing calendar) must be provided.
    """

    display_name: str | None = None
    calendar_id: str | None = None
    color: str | None = None


@dataclass
class MappingConfig:
    """A single calendar mapping configuration.

    Maps one iCloud source calendar to one Google destination calendar
    with specific transformation rules and optional filters.
    """

    name: str
    source_calendar: str
    destination: MappingDestination
    rules: MappingRules = field(default_factory=MappingRules)
    filters: MappingFilters | None = None


@dataclass
class ICloudMirrorConfig:
    """Copy of a subscribed iCloud calendar into a regular iCloud calendar.

    iCloud for Windows does not show subscriptions; the copy makes their
    events visible there. ``source`` must be one of ``subscribed_calendars``
    and ``target`` a regular calendar dedicated to the copy (by display name).
    """

    source: str
    target: str


@dataclass
class GoogleImportConfig:
    """Copy of a Google calendar into a regular iCloud calendar.

    ``source`` is a Google calendar, by id (its address for the main
    calendar) or by name; ``target`` a regular iCloud calendar dedicated to
    the copy (by display name). This is the Google → Apple direction.
    """

    source: str
    target: str


@dataclass
class ICloudConfig:
    """iCloud CalDAV connection settings."""

    username: str
    server: str = "caldav.icloud.com"
    subscribed_calendars: list[str] = field(default_factory=list)
    mirrors: list[ICloudMirrorConfig] = field(default_factory=list)
    from_google: list[GoogleImportConfig] = field(default_factory=list)

    @property
    def copy_targets(self) -> set[str]:
        """iCloud calendars Caluna fills itself, never sent to Google."""
        return {m.target for m in self.mirrors} | {g.target for g in self.from_google}


@dataclass
class GoogleConfig:
    """Google Calendar API settings."""

    client_secrets_file: str = "client_secret.json"


@dataclass
class CalunaConfig:
    """Root configuration for Caluna.

    Represents the complete parsed and validated TOML configuration.
    """

    icloud: ICloudConfig
    google: GoogleConfig
    mappings: list[MappingConfig]
    sync_interval_seconds: int = 300
    log_level: str = "info"
    sync_past_days: int | None = None
    sync_future_days: int | None = None
