"""Google → iCloud import: what reaches Apple Calendar, and what must not loop."""

from unittest.mock import MagicMock

import icalendar
import pytest
from click.testing import CliRunner

from caluna.cli import main
from caluna.config.loader import load_config
from caluna.config.models import GoogleImportConfig
from caluna.engine.mirror import ICloudMirror, build_resources, feed_from_google_calendar
from caluna.sources.base import CalendarInfo
from tests.unit.test_mirror import TARGET_URL, FakeCalDAV, db  # noqa: F401

IMPORT = GoogleImportConfig(source="calendar-owner@example.test", target="Google")


def item(uid, summary="Dentist", **extra):
    event = {
        "id": f"g{uid}",
        "iCalUID": f"{uid}@google.com",
        "status": "confirmed",
        "updated": "2026-10-18T09:00:00.000Z",
        "summary": summary,
        "start": {"dateTime": "2026-10-20T14:00:00+02:00", "timeZone": "Europe/Paris"},
        "end": {"dateTime": "2026-10-20T15:00:00+02:00", "timeZone": "Europe/Paris"},
    }
    event.update(extra)
    return event


def vevents(items):
    return icalendar.Calendar.from_ical(feed_from_google_calendar(items)).walk("VEVENT")


def test_events_keep_their_ical_uid_and_fields():
    (vevent,) = vevents([item("a", location="Cabinet", description="Bring card",
                              transparency="transparent")])
    assert str(vevent["UID"]) == "a@google.com"
    assert str(vevent["SUMMARY"]) == "Dentist"
    assert str(vevent["LOCATION"]) == "Cabinet"
    assert str(vevent["DESCRIPTION"]) == "Bring card"
    assert str(vevent["TRANSP"]) == "TRANSPARENT"
    assert vevent["DTSTART"].params["TZID"] == "Europe/Paris"


def test_events_caluna_copied_from_icloud_are_not_brought_back():
    copied = item("b", extendedProperties={"private": {"caluna_source_uid": "icloud-uid"}})
    assert [str(v["UID"]) for v in vevents([item("a"), copied])] == ["a@google.com"]


def test_working_location_and_cancelled_events_are_skipped():
    office = item("w", eventType="workingLocation")
    gone = item("c", status="cancelled")
    assert [str(v["UID"]) for v in vevents([item("a"), office, gone])] == ["a@google.com"]


def test_series_keeps_its_modified_and_cancelled_occurrences():
    series = item("s", recurrence=["RRULE:FREQ=WEEKLY;COUNT=4"])
    moved = item("s", "Moved", id="gs_20261027T130000Z", recurringEventId="gs",
                 originalStartTime={"dateTime": "2026-10-27T14:00:00+01:00",
                                    "timeZone": "Europe/Paris"})
    cancelled = {"id": "gs_20261103T130000Z", "status": "cancelled", "recurringEventId": "gs",
                 "originalStartTime": {"dateTime": "2026-11-03T14:00:00+01:00",
                                       "timeZone": "Europe/Paris"}}
    feed = feed_from_google_calendar([cancelled, moved, series])
    (res,) = build_resources(feed, "TARGET").values()
    master, override = icalendar.Calendar.from_ical(res.data).walk("VEVENT")
    assert master["RRULE"]["COUNT"] == [4]
    assert master["EXDATE"].dts[0].dt.isoformat() == "2026-11-03T14:00:00+01:00"
    assert str(override["SUMMARY"]) == "Moved"
    assert "RECURRENCE-ID" in override


def test_attendees_never_reach_icloud():
    # iCloud would send invitations for a copied event that kept its attendees.
    (vevent,) = vevents([item("a", attendees=[{"email": "x@example.test"}])])
    assert "ATTENDEE" not in vevent
    assert "ORGANIZER" not in vevent


def importer(db, items, dav):  # noqa: F811
    source = MagicMock()
    source.regular_calendar_url.return_value = TARGET_URL
    source.client = dav
    google = MagicMock()
    google.resolve_calendar_id.return_value = "calendar-owner@example.test"
    google.list_events.return_value = items
    return ICloudMirror(source, db, google)


def test_import_writes_then_follows_changes_and_deletions(db):  # noqa: F811
    dav = FakeCalDAV({"my-own-event.ics": ("mine", '"x"')})
    assert importer(db, [item("a"), item("b")], dav).run_imports([IMPORT]) == 0
    assert [c[0] for c in dav.calls] == ["put", "put"]
    dav.calls.clear()
    assert importer(db, [item("a", "Changed")], dav).run_imports([IMPORT]) == 0
    assert sorted(c[0] for c in dav.calls) == ["delete", "put"]
    assert "my-own-event.ics" in dav.store


def test_empty_google_calendar_never_empties_the_copy(db):  # noqa: F811
    dav = FakeCalDAV()
    importer(db, [item("a")], dav).run_import(IMPORT)
    dav.calls.clear()
    assert importer(db, [], dav).run_imports([IMPORT]) == 0
    assert dav.calls == []


def from_icloud(uid):
    """An event Caluna copied from iCloud into Google."""
    return item(uid, extendedProperties={"private": {
        "caluna_managed": "true", "caluna_source_uid": f"icloud-{uid}"}})


def test_calendar_caluna_also_writes_to_copies_only_the_other_events(db):  # noqa: F811
    # "Caluna - EDT": iCloud's EDT copied by Caluna, plus events ChatGPT adds.
    dav = FakeCalDAV()
    edt = [from_icloud("c1"), from_icloud("c2"), item("chatgpt")]
    assert importer(db, edt, dav).run_imports([IMPORT]) == 0
    (name,) = dav.store
    vevent = icalendar.Calendar.from_ical(dav.store[name][0]).walk("VEVENT")[0]
    assert str(vevent["SUMMARY"]) == "Dentist"


def test_last_added_event_deleted_in_google_leaves_icloud_too(db):  # noqa: F811
    dav = FakeCalDAV()
    importer(db, [from_icloud("c1"), item("chatgpt")], dav).run_import(IMPORT)
    assert len(dav.store) == 1
    importer(db, [from_icloud("c1")], dav).run_import(IMPORT)
    assert dav.store == {}


def test_first_copy_of_a_long_history_spans_several_cycles(db, mocker):  # noqa: F811
    mocker.patch("caluna.engine.mirror.ICLOUD_COPY_MAX_WRITES", 2)
    dav = FakeCalDAV()
    items = [item(str(n)) for n in range(5)]
    for expected in (2, 4, 5, 5):
        importer(db, items, dav).run_import(IMPORT)
        assert len(dav.store) == expected


def test_dry_run_writes_nothing(db):  # noqa: F811
    dav = FakeCalDAV()
    importer(db, [item("a")], dav).run_import(IMPORT, dry_run=True)
    assert dav.calls == []


def write_config(tmp_path, body):
    path = tmp_path / "synthetic.toml"
    path.write_text('[icloud]\nusername = "u"\n' + body)
    return path


def test_config_reads_imports_and_refuses_shared_or_looping_targets(tmp_path):
    imports = '[[icloud.from_google]]\nsource = "calendar-owner@example.test"\ntarget = "Google"\n'
    config = load_config(write_config(tmp_path, imports))
    assert config.icloud.from_google == [IMPORT]
    assert config.icloud.copy_targets == {"Google"}

    shared = imports + '[[icloud.mirrors]]\nsource = "EDT Fac"\ntarget = "Google"\n'
    with pytest.raises(ValueError, match="own target"):
        load_config(write_config(tmp_path, shared))

    looping = imports + (
        '[[mappings]]\nname = "m"\nsource_calendar = "Google"\n'
        '[mappings.destination]\ndisplay_name = "Caluna - Google"\n'
    )
    with pytest.raises(ValueError, match="cannot also be a source"):
        load_config(write_config(tmp_path, looping))


def test_sync_all_never_sends_the_import_target_to_google(tmp_path, mocker):
    config_path = write_config(
        tmp_path, '[[icloud.from_google]]\nsource = "calendar-owner@example.test"\ntarget = "Google"\n'
    )
    mocker.patch("caluna.cli.setup_logging")
    mocker.patch("caluna.cli.SyncDatabase")
    mocker.patch("caluna.cli.ICloudAuth")
    mocker.patch("caluna.cli.GoogleAuth")
    mocker.patch("caluna.cli.GoogleCalendarClient")
    source = mocker.patch("caluna.cli.ICloudCalDAVClient").return_value
    source.list_calendars.return_value = [
        CalendarInfo(calendar_id="fixture-source-001", display_name="Example source"),
        CalendarInfo(calendar_id="GOOG", display_name="Google"),
    ]
    engine_cls = mocker.patch("caluna.cli.SyncEngine")
    copies = mocker.patch("caluna.cli.ICloudMirror").return_value
    copies.run_all.return_value = 0
    copies.run_imports.return_value = 1
    result = CliRunner().invoke(main, ["sync-all", "--config", str(config_path)])
    assert [m.source_calendar for m in engine_cls.call_args.args[0].mappings] == ["fixture-source-001"]
    copies.run_imports.assert_called_once_with([IMPORT], False)
    assert result.exit_code == 1
