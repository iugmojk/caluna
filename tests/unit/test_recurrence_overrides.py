"""Recurring events: EXDATE/RDATE and modified occurrences (RECURRENCE-ID).

Regression tests for two production bugs: an override sent as a new event with
its series' iCalUID collided (409) and the conflict path overwrote the whole
series; and EXDATE was dropped, so deleted occurrences stayed in Google.
All data is synthetic.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from caluna.config.models import MappingConfig, MappingDestination, MappingRules
from caluna.db.database import SyncDatabase
from caluna.destinations.google import GoogleCalendarClient
from caluna.engine.planner import SyncPlanner
from caluna.engine.reconciler import Reconciler
from caluna.engine.transformer import EventTransformer
from caluna.models.actions import ActionType, SyncAction
from caluna.sources.base import SyncResult
from caluna.sources.icloud import ICloudCalDAVClient
from caluna.utils.hashing import hash_event_content
from tests.factories import make_allday_event, make_event, make_recurring_event

PARIS = ZoneInfo("Europe/Paris")

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//synthetic//EN
BEGIN:VEVENT
UID:series-1
SUMMARY:Synthetic weekly
DTSTART;TZID=Europe/Paris:20260901T100000
DTEND;TZID=Europe/Paris:20260901T110000
RRULE:FREQ=WEEKLY;COUNT=10
EXDATE;TZID=Europe/Paris:20260908T100000,20260915T100000
RDATE;VALUE=DATE:20261201
END:VEVENT
BEGIN:VEVENT
UID:series-1
SUMMARY:Synthetic weekly (moved)
RECURRENCE-ID;TZID=Europe/Paris:20260922T100000
DTSTART;TZID=Europe/Paris:20260922T140000
DTEND;TZID=Europe/Paris:20260922T150000
END:VEVENT
END:VCALENDAR
"""


def http_error(status: int) -> Exception:
    error = Exception(f"synthetic HTTP {status}")
    error.resp = SimpleNamespace(status=status)  # type: ignore[attr-defined]
    return error


def override(**overrides):
    defaults = dict(
        uid="series-1",
        summary="Moved occurrence",
        start=datetime(2026, 9, 22, 14, tzinfo=PARIS),
        end=datetime(2026, 9, 22, 15, tzinfo=PARIS),
        timezone="Europe/Paris",
        recurrence_id="20260922T100000",
        original_start=datetime(2026, 9, 22, 10, tzinfo=PARIS),
        recurrence_rules=(),
    )
    defaults.update(overrides)
    return make_event(**defaults)


# --- Parsing -----------------------------------------------------------------


def test_parser_keeps_exdate_rdate_and_original_start():
    client = ICloudCalDAVClient(MagicMock())
    series, moved = client._parse_raw_event(SimpleNamespace(data=ICS, etag="e1"))

    assert series.recurrence_rules == (
        "RRULE:FREQ=WEEKLY;COUNT=10",
        "EXDATE;TZID=Europe/Paris:20260908T100000,20260915T100000",
        "RDATE;VALUE=DATE:20261201",
    )
    assert series.original_start is None
    assert moved.recurrence_id == "20260922T100000"
    assert moved.original_start == datetime(2026, 9, 22, 10, tzinfo=PARIS)


# --- Hashing -----------------------------------------------------------------


def test_hash_of_ordinary_events_is_unchanged():
    # Values computed with the code in production before this change. If they
    # moved, every stored hash would be stale and every event rewritten.
    assert hash_event_content(make_event()) == (
        "135ddf64640a20a7d5a45dee8402c106348779dc0f25ca8dc8c32d7cd3be406e"
    )
    assert hash_event_content(make_allday_event()) == (
        "a4e2802d68cf6587e711e1d432fcdac65b86f7a0ec3b12809cff1dd046e2a498"
    )
    assert hash_event_content(make_recurring_event()) == (
        "2e90f0191375e567a15a3be7006cabfd8036c4bb76f8a601c6f5016ef29bd971"
    )


# --- Google payload and occurrence IDs ---------------------------------------


def test_payload_series_has_uid_and_recurrence_override_has_neither():
    client = GoogleCalendarClient(MagicMock())
    series = client._event_to_payload(make_recurring_event(), "series-1", "m")
    assert series["iCalUID"] == "series-1"
    assert series["recurrence"] == ["RRULE:FREQ=DAILY;COUNT=30"]

    moved = client._event_to_payload(override(), "series-1", "m")
    assert "iCalUID" not in moved
    assert "recurrence" not in moved
    assert "originalStartTime" not in moved


def test_instance_id_timed_is_utc_and_all_day_is_a_date():
    client = GoogleCalendarClient(MagicMock())
    assert client._instance_id("abc", datetime(2026, 9, 22, 10, tzinfo=PARIS)) == (
        "abc_20260922T080000Z"
    )
    assert client._instance_id("abc", date(2026, 9, 22)) == "abc_20260922"


def test_instance_id_naive_uses_default_timezone(monkeypatch):
    client = GoogleCalendarClient(MagicMock())
    monkeypatch.setenv("CALUNA_DEFAULT_TIMEZONE", "Europe/Paris")
    assert client._instance_id("abc", datetime(2026, 1, 5, 9)) == "abc_20260105T080000Z"
    monkeypatch.delenv("CALUNA_DEFAULT_TIMEZONE")
    with pytest.raises(ValueError, match="CALUNA_DEFAULT_TIMEZONE"):
        client._instance_id("abc", datetime(2026, 1, 5, 9))


def managed_series(recurrence=("RRULE:FREQ=WEEKLY",)):
    return {
        "id": "master",
        "recurrence": list(recurrence),
        "extendedProperties": {"private": {"caluna_managed": "true"}},
    }


def google_with(master):
    client = GoogleCalendarClient(MagicMock())
    client.service = MagicMock()
    client.service.events.return_value.get.return_value.execute.return_value = master
    return client


def test_upsert_instance_patches_the_occurrence_never_the_series():
    client = google_with(managed_series())
    events = client.service.events.return_value

    result = client.upsert_instance(
        "cal", "master", override(), source_uid="series-1", mapping_name="m"
    )

    assert result == "master_20260922T080000Z"
    kwargs = events.patch.call_args.kwargs
    assert kwargs["eventId"] == "master_20260922T080000Z"
    assert kwargs["body"]["summary"] == "Moved occurrence"
    assert "recurrence" not in kwargs["body"]
    events.update.assert_not_called()
    events.insert.assert_not_called()


def test_upsert_instance_refuses_unmanaged_series():
    client = google_with({"id": "master", "recurrence": ["RRULE:FREQ=DAILY"]})
    with pytest.raises(ValueError, match="not managed"):
        client.upsert_instance("cal", "master", override(), source_uid="u", mapping_name="m")
    client.service.events.return_value.patch.assert_not_called()


def test_upsert_instance_waits_while_series_has_no_recurrence():
    # The corrupted state in production: the series was overwritten by an
    # override and lost its RRULE. Never patch "<id>_<stamp>" then.
    client = google_with(managed_series(recurrence=()))
    with pytest.raises(RuntimeError, match="no recurrence"):
        client.upsert_instance("cal", "master", override(), source_uid="u", mapping_name="m")
    client.service.events.return_value.patch.assert_not_called()


def test_upsert_instance_falls_back_to_standalone_when_occurrence_missing():
    client = google_with(managed_series())
    events = client.service.events.return_value
    events.patch.return_value.execute.side_effect = http_error(404)
    events.insert.return_value.execute.return_value = {"id": "standalone"}

    result = client.upsert_instance(
        "cal", "master", override(), source_uid="series-1", mapping_name="m"
    )

    assert result == "standalone"
    assert "iCalUID" not in events.insert.call_args.kwargs["body"]


def test_delete_occurrence_checks_ownership_on_its_series():
    client = GoogleCalendarClient(MagicMock())
    client.service = MagicMock()
    events = client.service.events.return_value
    events.get.return_value.execute.side_effect = [
        {"id": "master_x", "recurringEventId": "master"},
        managed_series(),
    ]
    client.delete_event("cal", "master_x")
    events.delete.assert_called_once_with(calendarId="cal", eventId="master_x")


# --- Planner -----------------------------------------------------------------


def mapping():
    return MappingConfig(
        name="m", source_calendar="src",
        destination=MappingDestination(calendar_id="cal"), rules=MappingRules(),
    )


def planner_for(db):
    return SyncPlanner(db, EventTransformer(MappingRules()), hash_event_content)


def test_planner_puts_series_before_overrides(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    series = make_recurring_event(uid="series-1")
    result = SyncResult(modified=[override(), series], deleted_uids=[], new_sync_token="t")

    actions = planner_for(db).plan(mapping(), result)

    assert [a.source_event.recurrence_id for a in actions] == [None, "20260922T100000"]
    db.close()


def test_planner_reapplies_unchanged_override_when_series_is_rewritten(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    moved = override()
    with db.transaction():
        db.save_event_mapping("src", "series-1", "cal", "master", "m", "stale-hash")
        db.save_event_mapping(
            "src", "series-1", "cal", "master_20260922T080000Z", "m",
            hash_event_content(moved), source_recurrence_id=moved.recurrence_id,
        )
    series = make_recurring_event(uid="series-1")
    result = SyncResult(modified=[series, moved], deleted_uids=[], new_sync_token="t")

    actions = planner_for(db).plan(mapping(), result)

    assert [a.action_type for a in actions] == [ActionType.UPDATE, ActionType.UPDATE]
    db.close()


def test_planner_skips_unchanged_override_when_series_is_unchanged(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    series, moved = make_recurring_event(uid="series-1"), override()
    with db.transaction():
        db.save_event_mapping("src", "series-1", "cal", "master", "m", hash_event_content(series))
        db.save_event_mapping(
            "src", "series-1", "cal", "master_20260922T080000Z", "m",
            hash_event_content(moved), source_recurrence_id=moved.recurrence_id,
        )
    result = SyncResult(modified=[series, moved], deleted_uids=[], new_sync_token="t")

    actions = planner_for(db).plan(mapping(), result)

    assert [a.action_type for a in actions] == [ActionType.SKIP, ActionType.SKIP]
    db.close()


# --- Reconciler --------------------------------------------------------------


def reconcile(db, destination, action_type, event):
    action = SyncAction(action_type=action_type, source_event=event, mapping_name="m")
    errors = Reconciler(db, destination, hash_event_content, "cycle").reconcile(
        [action], "cal", "src"
    )
    assert errors == 0


def stored_dest(db, event):
    return db.get_event_mapping("src", event.uid, "m", event.recurrence_id)["dest_event_id"]


def test_reconciler_repairs_override_mapped_onto_its_series(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    moved = override()
    with db.transaction():
        db.save_event_mapping("src", "series-1", "cal", "master", "m", "h")
        # Production state: the override points at the series' own event.
        db.save_event_mapping(
            "src", "series-1", "cal", "master", "m", "old",
            source_recurrence_id=moved.recurrence_id,
        )
    destination = MagicMock()
    destination.upsert_instance.return_value = "master_20260922T080000Z"

    reconcile(db, destination, ActionType.UPDATE, moved)

    assert destination.upsert_instance.call_args.kwargs["master_event_id"] == "master"
    destination.update_event.assert_not_called()
    destination.create_event.assert_not_called()
    assert stored_dest(db, moved) == "master_20260922T080000Z"
    db.close()


def test_reconciler_new_override_goes_to_occurrence(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    with db.transaction():
        db.save_event_mapping("src", "series-1", "cal", "master", "m", "h")
    destination = MagicMock()
    destination.upsert_instance.return_value = "master_20260922T080000Z"

    reconcile(db, destination, ActionType.CREATE, override())

    destination.upsert_instance.assert_called_once()
    destination.create_event.assert_not_called()
    db.close()


def test_reconciler_standalone_override_is_updated_in_place(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    moved = override()
    with db.transaction():
        db.save_event_mapping("src", "series-1", "cal", "master", "m", "h")
        db.save_event_mapping(
            "src", "series-1", "cal", "standalone", "m", "old",
            source_recurrence_id=moved.recurrence_id,
        )
    destination = MagicMock()

    reconcile(db, destination, ActionType.UPDATE, moved)

    destination.upsert_instance.assert_not_called()
    assert destination.update_event.call_args.kwargs["dest_event_id"] == "standalone"
    assert stored_dest(db, moved) == "standalone"
    db.close()


def test_reconciler_override_without_series_is_created_standalone(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    destination = MagicMock()
    destination.create_event.return_value = "standalone"

    reconcile(db, destination, ActionType.CREATE, override())

    destination.upsert_instance.assert_not_called()
    assert stored_dest(db, override()) == "standalone"
    db.close()


def test_reconciler_ordinary_events_are_unaffected(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    destination = MagicMock()
    destination.create_event.return_value = "plain"
    event = make_event(uid="plain-1", start=datetime(2026, 1, 1, 9, tzinfo=UTC),
                       end=datetime(2026, 1, 1, 10, tzinfo=UTC))

    reconcile(db, destination, ActionType.CREATE, event)

    destination.upsert_instance.assert_not_called()
    assert stored_dest(db, event) == "plain"
    db.close()
