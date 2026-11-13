"""iCloud-to-iCloud mirror: what it writes, and what it must never touch."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import icalendar
import pytest
from click.testing import CliRunner

from caluna.cli import main
from caluna.config.models import ICloudMirrorConfig
from caluna.db.database import SyncDatabase
from caluna.engine.mirror import ICloudMirror, build_resources
from caluna.sources.base import CalendarInfo, SourceUnavailableError

TARGET_URL = "https://caldav.example.test/123/calendars/TARGET/"
MIRROR = ICloudMirrorConfig(source="EDT Fac", target="EDT PC Fac")


def event(uid, summary="Course", extra=""):
    return (
        f"BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20260929T120000Z\r\n"
        f"DTSTART;TZID=Europe/Paris:20260930T080000\r\n"
        f"DTEND;TZID=Europe/Paris:20260930T100000\r\nSUMMARY:{summary}\r\n{extra}END:VEVENT\r\n"
    )


def feed(*events, tz=True):
    vtimezone = (
        "BEGIN:VTIMEZONE\r\nTZID:Europe/Paris\r\nBEGIN:STANDARD\r\nDTSTART:19701025T030000\r\n"
        "TZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n"
    ) if tz else ""
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fac//ADE//FR\r\nMETHOD:PUBLISH\r\n"
        f"X-WR-CALNAME:EDT\r\n{vtimezone}{''.join(events)}END:VCALENDAR\r\n"
    ).encode()


def test_one_resource_per_uid_with_timezone_and_new_uid():
    resources = build_resources(feed(event("a"), event("b")), "TARGET")
    assert len(resources) == 2
    for name, res in resources.items():
        assert name.startswith("caluna-mirror-")
        assert name.endswith(".ics")
        cal = icalendar.Calendar.from_ical(res.data)
        assert "METHOD" not in cal
        assert "X-WR-CALNAME" not in cal
        assert [c.name for c in cal.subcomponents] == ["VTIMEZONE", "VEVENT"]
        assert str(cal.walk("VEVENT")[0]["UID"]) == name[:-4]
    assert "a" not in {str(icalendar.Calendar.from_ical(r.data).walk("VEVENT")[0]["UID"])
                       for r in resources.values()}


def test_uid_depends_on_target_so_copies_never_collide():
    assert set(build_resources(feed(event("a")), "T1")) != set(
        build_resources(feed(event("a")), "T2")
    )


def test_attendees_and_alarms_are_stripped():
    extra = (
        "ORGANIZER:mailto:prof@example.test\r\nATTENDEE:mailto:student@example.test\r\n"
        "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT15M\r\nEND:VALARM\r\n"
    )
    (res,) = build_resources(feed(event("a", extra=extra)), "T").values()
    vevent = icalendar.Calendar.from_ical(res.data).walk("VEVENT")[0]
    assert "ORGANIZER" not in vevent
    assert "ATTENDEE" not in vevent
    assert not vevent.walk("VALARM")


def test_overrides_share_the_resource_of_their_series():
    series = event("s", extra="RRULE:FREQ=WEEKLY;COUNT=3\r\n")
    override = event("s", "Moved", extra="RECURRENCE-ID;TZID=Europe/Paris:20261007T080000\r\n")
    (res,) = build_resources(feed(override, series), "T").values()
    vevents = icalendar.Calendar.from_ical(res.data).walk("VEVENT")
    assert "RRULE" in vevents[0]
    assert "RECURRENCE-ID" in vevents[1]
    assert len({str(v["UID"]) for v in vevents}) == 1


def test_missing_vtimezone_is_generated():
    (res,) = build_resources(feed(event("a"), tz=False), "T").values()
    cal = icalendar.Calendar.from_ical(res.data)
    assert [str(tz["TZID"]) for tz in cal.walk("VTIMEZONE")] == ["Europe/Paris"]


def test_export_timestamp_alone_does_not_change_the_hash():
    before = build_resources(feed(event("a")), "T")
    after = build_resources(feed(event("a").replace("20260929T120000Z", "20260929T130000Z")), "T")
    assert before.keys() == after.keys()
    (name,) = before
    assert before[name].content_hash == after[name].content_hash
    moved = build_resources(feed(event("a", "Room change")), "T")
    assert moved[name].content_hash != before[name].content_hash


def test_download_stamps_alone_do_not_change_the_hash():
    # The fac's feed restamps both on every download.
    stamps = "LAST-MODIFIED:20261018T150316Z\r\nSEQUENCE:2403\r\n"
    later = "LAST-MODIFIED:20261018T150554Z\r\nSEQUENCE:2405\r\n"
    before = build_resources(feed(event("a", extra=stamps)), "T")
    after = build_resources(feed(event("a", extra=later)), "T")
    (name,) = before
    assert before[name].content_hash == after[name].content_hash


class FakeCalDAV:
    """Target calendar as a dict of resource name -> (data, etag)."""

    def __init__(self, existing=None, put_etags=True):
        self.store = dict(existing or {})
        self.put_etags = put_etags
        self.calls = []
        self.version = 0

    def propfind(self, url, props=None, depth=0):
        assert url == TARGET_URL
        assert depth == 1
        rows = "".join(
            f"<d:response><d:href>/123/calendars/TARGET/{name}</d:href><d:propstat>"
            f"<d:prop><d:getetag>{etag}</d:getetag></d:prop>"
            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
            for name, (_, etag) in self.store.items()
        )
        raw = ('<d:multistatus xmlns:d="DAV:"><d:response><d:href>/123/calendars/TARGET/'
               f"</d:href></d:response>{rows}</d:multistatus>").encode()
        return SimpleNamespace(status=207, _raw=raw)

    def put(self, url, body, headers=None):
        name = url.rsplit("/", 1)[-1]
        self.calls.append(("put", name))
        self.version += 1
        etag = f'"e{self.version}"'
        self.store[name] = (body, etag)
        return SimpleNamespace(status=201, headers={"ETag": etag} if self.put_etags else {})

    def delete(self, url):
        name = url.rsplit("/", 1)[-1]
        self.calls.append(("delete", name))
        return SimpleNamespace(status=204 if self.store.pop(name, None) else 404)


@pytest.fixture
def db(tmp_path):
    database = SyncDatabase(tmp_path / "test.db")
    yield database
    database.close()


def mirror_with(db, data, dav):
    source = MagicMock()
    source.subscription_feed.return_value = data
    source.regular_calendar_url.return_value = TARGET_URL
    source.client = dav
    return ICloudMirror(source, db)


def test_first_run_writes_everything_then_nothing(db):
    dav = FakeCalDAV()
    assert mirror_with(db, feed(event("a"), event("b")), dav).run_all([MIRROR]) == 0
    assert [c[0] for c in dav.calls] == ["put", "put"]
    dav.calls.clear()
    assert mirror_with(db, feed(event("a"), event("b")), dav).run_all([MIRROR]) == 0
    assert dav.calls == []


def test_missing_put_etag_is_read_back_so_the_next_cycle_is_idle(db):
    dav = FakeCalDAV(put_etags=False)
    mirror_with(db, feed(event("a")), dav).run(MIRROR)
    dav.calls.clear()
    mirror_with(db, feed(event("a")), dav).run(MIRROR)
    assert dav.calls == []


def test_changes_deletions_and_edits_on_the_copy(db):
    dav = FakeCalDAV()
    mirror_with(db, feed(event("a"), event("b"), event("c")), dav).run(MIRROR)
    names = dict(zip("abc", build_resources(feed(event("a"), event("b"), event("c")), "TARGET"),
                     strict=True))
    # Someone edits the copy of "c" by hand: its ETag changes, it is put back.
    dav.store[names["c"]] = ("edited", '"by-hand"')
    dav.calls.clear()
    mirror_with(db, feed(event("a", "Changed"), event("c")), dav).run(MIRROR)
    assert sorted(dav.calls) == sorted(
        [("put", names["a"]), ("put", names["c"]), ("delete", names["b"])]
    )
    assert set(db.get_mirror_items("TARGET")) == {names["a"], names["c"]}


def test_resources_not_named_by_the_mirror_are_never_touched(db):
    dav = FakeCalDAV({"personal-event.ics": ("mine", '"x"'), "ABC-123.ics": ("mine", '"y"')})
    mirror_with(db, feed(), dav).run(MIRROR)
    mirror_with(db, feed(event("a")), dav).run(MIRROR)
    assert {"personal-event.ics", "ABC-123.ics"} <= set(dav.store)
    assert not [c for c in dav.calls if c[1] in ("personal-event.ics", "ABC-123.ics")]


def test_unavailable_feed_is_skipped_without_failure_or_deletion(db):
    dav = FakeCalDAV()
    mirror_with(db, feed(event("a")), dav).run(MIRROR)
    mirror = mirror_with(db, b"", dav)
    mirror.source.subscription_feed.side_effect = SourceUnavailableError("down")
    dav.calls.clear()
    assert mirror.run_all([MIRROR]) == 0
    assert dav.calls == []


def test_rejected_write_is_a_failure_and_retried(db):
    dav = FakeCalDAV()
    dav.put = MagicMock(return_value=SimpleNamespace(status=403, headers={}))
    assert mirror_with(db, feed(event("a")), dav).run_all([MIRROR]) == 1
    assert db.get_mirror_items("TARGET") == {}


def test_dry_run_writes_nothing(db):
    dav = FakeCalDAV()
    mirror_with(db, feed(event("a")), dav).run(MIRROR, dry_run=True)
    assert dav.calls == []
    assert db.get_mirror_items("TARGET") == {}


def test_source_equal_to_target_is_refused(db):
    same = ICloudMirrorConfig(source="EDT Fac", target="EDT Fac")
    assert mirror_with(db, feed(event("a")), FakeCalDAV()).run_all([same]) == 1


def test_sync_all_excludes_mirror_targets_and_runs_mirrors(tmp_path, mocker):
    config_path = tmp_path / "synthetic.toml"
    config_path.write_text(
        '[icloud]\nusername = "u"\nsubscribed_calendars = ["EDT Fac"]\n'
        '[[icloud.mirrors]]\nsource = "EDT Fac"\ntarget = "EDT PC Fac"\n'
    )
    mocker.patch("caluna.cli.setup_logging")
    mocker.patch("caluna.cli.SyncDatabase")
    mocker.patch("caluna.cli.ICloudAuth")
    mocker.patch("caluna.cli.GoogleAuth")
    mocker.patch("caluna.cli.GoogleCalendarClient")
    source = mocker.patch("caluna.cli.ICloudCalDAVClient").return_value
    source.list_calendars.return_value = [
        CalendarInfo(calendar_id="SUB", display_name="EDT Fac"),
        CalendarInfo(calendar_id="PC", display_name="EDT PC Fac"),
    ]
    engine_cls = mocker.patch("caluna.cli.SyncEngine")
    engine_cls.return_value.sync_all.side_effect = RuntimeError("google down")
    mirror = mocker.patch("caluna.cli.ICloudMirror").return_value
    mirror.run_all.return_value = 0
    result = CliRunner().invoke(main, ["sync-all", "--config", str(config_path)])
    config = engine_cls.call_args.args[0]
    assert [m.source_calendar for m in config.mappings] == ["SUB"]
    mirror.run_all.assert_called_once()
    assert result.exit_code == 1


def google_item(uid, summary="Course", **extra):
    item = {
        "id": f"g{uid}",
        "status": "confirmed",
        "updated": "2026-09-29T16:48:00.000Z",
        "summary": summary,
        "start": {"dateTime": "2026-09-30T08:00:00+02:00", "timeZone": "Europe/Paris"},
        "end": {"dateTime": "2026-09-30T10:00:00+02:00", "timeZone": "Europe/Paris"},
        "extendedProperties": {"private": {"caluna_source_uid": uid}},
    }
    item.update(extra)
    return item


def test_google_copy_lands_on_the_same_resources_as_the_feed():
    from caluna.engine.mirror import feed_from_google

    rebuilt = feed_from_google([google_item("a"), google_item("b", location="B12")])
    assert build_resources(rebuilt, "T").keys() == build_resources(
        feed(event("a"), event("b")), "T"
    ).keys()
    vevent = icalendar.Calendar.from_ical(rebuilt).walk("VEVENT")[1]
    assert str(vevent["LOCATION"]) == "B12"
    assert vevent["DTSTART"].dt.isoformat() == "2026-09-30T08:00:00+02:00"
    assert vevent["DTSTART"].params["TZID"] == "Europe/Paris"


def test_google_copy_keeps_recurrence_and_all_day_and_skips_foreign_events():
    from caluna.engine.mirror import feed_from_google

    series = google_item("s", recurrence=["RRULE:FREQ=WEEKLY;COUNT=3", "EXDATE:20261007T060000Z"])
    all_day = google_item("d", start={"date": "2026-10-01"}, end={"date": "2026-10-02"})
    foreign = google_item("x", extendedProperties={})
    cancelled = google_item("c", status="cancelled")
    vevents = icalendar.Calendar.from_ical(
        feed_from_google([series, all_day, foreign, cancelled])
    ).walk("VEVENT")
    assert [str(v["UID"]) for v in vevents] == ["s", "d"]
    assert vevents[0]["RRULE"]["FREQ"] == ["WEEKLY"]
    assert "EXDATE" in vevents[0]
    assert vevents[1]["DTSTART"].dt.isoformat() == "2026-10-01"


def fallback_mirror(db, items):
    dav = FakeCalDAV()
    mirror = mirror_with(db, b"", dav)
    mirror.source.subscription_feed.side_effect = SourceUnavailableError("down")
    mirror.source.subscription_id.return_value = "SUB"
    with db.transaction():
        db.save_managed_calendar("auto_SUB", "google-cal", "Caluna - EDT Fac")
    mirror.google = MagicMock()
    mirror.google.list_managed_events.return_value = items
    return mirror, dav


def test_unavailable_feed_falls_back_to_the_google_copy(db):
    mirror, dav = fallback_mirror(db, [google_item("a"), google_item("b")])
    assert mirror.run_all([MIRROR]) == 0
    mirror.google.list_managed_events.assert_called_once_with("google-cal", "auto_SUB")
    assert [c[0] for c in dav.calls] == ["put", "put"]


def test_empty_google_copy_never_empties_the_mirror(db):
    mirror, dav = fallback_mirror(db, [])
    dav.store["caluna-mirror-kept.ics"] = ("x", '"1"')
    assert mirror.run_all([MIRROR]) == 0
    assert dav.calls == []
