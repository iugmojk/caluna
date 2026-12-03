"""Offline demonstration of Caluna's synchronization engine.

Runs the real configuration loader, planner, transformer, reconciler and
SQLite state tracking against an in-memory source and destination filled
with synthetic events. It needs no Apple Account, Google project, keyring
entry or network access, and it writes only to a temporary directory that
is deleted at the end.

Run it from the repository root:

    uv run --locked python examples/offline_demo.py
"""

from __future__ import annotations

import itertools
import logging
import sys
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from caluna.config.loader import load_config
from caluna.db.database import SyncDatabase
from caluna.engine.sync import SyncEngine
from caluna.models.events import CalunaEvent
from caluna.sources.base import CalendarInfo, SyncResult

DEMO_CONFIG = """\
[icloud]
username = "demo@example.invalid"

[[mappings]]
name = "demo-work"
source_calendar = "Synthetic Work"

[mappings.destination]
display_name = "Caluna - Synthetic Work"

[mappings.rules]
title = "prefix:[Work] "
description = "remove"

[mappings.filters]
title_not_contains = "Private"
"""


class InMemorySource:
    """Synthetic stand-in for the iCloud CalDAV source.

    Each change bumps a revision counter; the sync token is that counter,
    so the engine receives only what changed since its previous cycle.
    """

    def __init__(self, calendar_name: str) -> None:
        self.calendar_name = calendar_name
        self.revision = 0
        self.events: dict[str, tuple[int, CalunaEvent]] = {}
        self.deleted: dict[str, int] = {}

    def put(self, event: CalunaEvent) -> None:
        self.revision += 1
        self.events[event.uid] = (self.revision, replace(event, etag=f"rev-{self.revision}"))
        self.deleted.pop(event.uid, None)

    def delete(self, uid: str) -> None:
        self.revision += 1
        self.events.pop(uid)
        self.deleted[uid] = self.revision

    def connect(self) -> None:
        pass

    def list_calendars(self) -> list[CalendarInfo]:
        return [CalendarInfo(calendar_id=self.calendar_name, display_name=self.calendar_name)]

    def get_events(self, calendar_id: str) -> list[CalunaEvent]:
        return [event for _, event in self.events.values()]

    def get_changes(self, calendar_id: str, sync_token: str | None) -> SyncResult:
        since = int(sync_token) if sync_token else 0
        return SyncResult(
            modified=[event for rev, event in self.events.values() if rev > since],
            deleted_uids=[uid for uid, rev in self.deleted.items() if rev > since],
            new_sync_token=str(self.revision),
        )


class InMemoryDestination:
    """Synthetic stand-in for Google Calendar that records every write."""

    def __init__(self) -> None:
        self.calendars: dict[str, str] = {}
        self.events: dict[str, dict[str, CalunaEvent]] = {}
        self._ids = itertools.count(1)

    def connect(self) -> None:
        pass

    def list_calendars(self) -> list[CalendarInfo]:
        return [
            CalendarInfo(calendar_id=cal_id, display_name=name)
            for cal_id, name in self.calendars.items()
        ]

    def create_calendar(self, display_name: str, color: str | None = None) -> str:
        cal_id = f"demo-calendar-{next(self._ids)}"
        self.calendars[cal_id] = display_name
        self.events[cal_id] = {}
        print(f"  destination: created calendar {display_name!r}")
        return cal_id

    def create_event(
        self, calendar_id: str, event: CalunaEvent, *, source_uid: str, mapping_name: str
    ) -> str:
        event_id = f"demo-event-{next(self._ids)}"
        self.events[calendar_id][event_id] = event
        print(f"  destination: created {event.summary!r}")
        return event_id

    def update_event(
        self,
        calendar_id: str,
        dest_event_id: str,
        event: CalunaEvent,
        *,
        source_uid: str,
        mapping_name: str,
    ) -> None:
        self.events[calendar_id][dest_event_id] = event
        print(f"  destination: updated {event.summary!r}")

    def upsert_instance(
        self,
        calendar_id: str,
        master_event_id: str,
        event: CalunaEvent,
        *,
        source_uid: str,
        mapping_name: str,
    ) -> str:
        instance_id = f"{master_event_id}_override"
        self.events[calendar_id][instance_id] = event
        return instance_id

    def delete_event(self, calendar_id: str, dest_event_id: str) -> None:
        removed = self.events[calendar_id].pop(dest_event_id)
        print(f"  destination: deleted {removed.summary!r}")

    def get_event(self, calendar_id: str, dest_event_id: str) -> CalunaEvent | None:
        return self.events.get(calendar_id, {}).get(dest_event_id)

    def find_events_by_source_uid(self, calendar_id: str, source_uid: str) -> list[dict[str, str]]:
        return []

    def show(self) -> None:
        for cal_id, name in self.calendars.items():
            print(f"  {name}:")
            for event in sorted(self.events[cal_id].values(), key=lambda e: e.start):
                details = f" | {event.description}" if event.description else ""
                print(f"    {event.start:%Y-%m-%d %H:%M}  {event.summary}{details}")


def synthetic_event(uid: str, day: int, hour: int, summary: str) -> CalunaEvent:
    return CalunaEvent(
        uid=f"demo-{uid}@example.invalid",
        start=datetime(2030, 1, day, hour, 0),
        end=datetime(2030, 1, day, hour + 1, 0),
        is_all_day=False,
        summary=summary,
        description="Synthetic notes that the mapping rules remove.",
        location="Room 1",
        timezone="UTC",
    )


def main() -> None:
    # Show the engine's own log lines (they never contain event content).
    logging.basicConfig(level=logging.WARNING, format="  engine: %(message)s", stream=sys.stdout)
    logging.getLogger("caluna").setLevel(logging.INFO)
    with tempfile.TemporaryDirectory(prefix="caluna-demo-") as workdir:
        config_path = Path(workdir) / "config.toml"
        config_path.write_text(DEMO_CONFIG, encoding="utf-8")
        config = load_config(config_path)

        source = InMemorySource("Synthetic Work")
        destination = InMemoryDestination()
        db = SyncDatabase(Path(workdir) / "caluna.db")
        engine = SyncEngine(config, db, source, destination)
        try:
            source.put(synthetic_event("standup", 7, 9, "Team standup"))
            source.put(synthetic_event("review", 8, 14, "Design review"))
            source.put(synthetic_event("dentist", 9, 11, "Private appointment"))

            print("1. Dry run: plans the copy, changes no calendar")
            engine.sync_all(dry_run=True)
            print(f"  destination calendars after dry run: {len(destination.calendars)}")

            print("\n2. First sync: the private event is filtered out")
            engine.sync_all()
            destination.show()

            print("\n3. No source changes: nothing to do")
            engine.sync_all()

            print("\n4. One event moved, one deleted in the source")
            moved = synthetic_event("review", 8, 16, "Design review (moved)")
            source.put(moved)
            source.delete("demo-standup@example.invalid")
            engine.sync_all()
            destination.show()
        finally:
            db.close()
    print("\nDone. The temporary configuration and database have been deleted.")


if __name__ == "__main__":
    main()
