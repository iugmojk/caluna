"""Copies kept by Caluna inside regular iCloud calendars.

Two kinds, written the same way:

- Mirrors. iCloud for Windows does not show subscriptions. A mirror keeps a
  regular calendar filled with the events of a subscription feed so that they
  appear there too. While the feed is unreachable, the mirror is filled from
  the subscription's Google copy instead: that copy is the safety net for
  exactly this case.
- Google imports (``[[icloud.from_google]]``), the Google → Apple direction: a
  regular calendar filled with the events of a Google calendar, so that they
  appear in Apple Calendar.

This is the only path by which the scheduled service writes to iCloud, and it
is confined: it writes only to calendars named as copy targets in the
configuration, and within them only to resources it names itself
(``caluna-mirror-*.ics``). Anything else in the target calendar is left alone.
"""

from __future__ import annotations

import copy
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urljoin, urlparse
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import icalendar

from caluna.config.defaults import GOOGLE_EXT_PROP_SOURCE_UID, ICLOUD_COPY_MAX_WRITES
from caluna.sources.base import SourceUnavailableError
from caluna.utils.errors import safe_error

if TYPE_CHECKING:
    from caluna.config.models import GoogleImportConfig, ICloudMirrorConfig
    from caluna.db.database import SyncDatabase
    from caluna.destinations.google import GoogleCalendarClient
    from caluna.sources.icloud import ICloudCalDAVClient

logger = logging.getLogger(__name__)

RESOURCE_PREFIX = "caluna-mirror-"
PRODID = "-//Caluna//iCloud mirror//FR"
# Removed from the copies: attendees would let iCloud send invitations, and the
# alarms already ring through the subscription on the devices that show it.
_STRIPPED_PROPERTIES = ("ORGANIZER", "ATTENDEE")
_TZID_PROPERTIES = ("DTSTART", "DTEND", "DUE", "RECURRENCE-ID", "EXDATE", "RDATE")
_PROPFIND_ETAGS = (
    '<d:propfind xmlns:d="DAV:"><d:prop><d:getetag/></d:prop></d:propfind>'
)


@dataclass(frozen=True)
class MirrorResource:
    """One calendar object to write: every VEVENT of one source UID."""

    data: bytes
    content_hash: str


def _tzids(event: Any) -> set[str]:
    found = set()
    for name in _TZID_PROPERTIES:
        prop = event.get(name)
        for item in prop if isinstance(prop, list) else [prop]:
            tzid = getattr(item, "params", {}).get("TZID") if item is not None else None
            if tzid:
                found.add(str(tzid))
    return found


def _etag(value: str | None) -> str | None:
    return value.strip() if value and value.strip() else None


_VOLATILE_PREFIXES = (b"DTSTAMP", b"LAST-MODIFIED", b"SEQUENCE")


def _content_hash(data: bytes) -> str:
    # DTSTAMP is the export time in many feeds: it must not rewrite every event.
    # The fac's feed also stamps LAST-MODIFIED and bumps SEQUENCE on every
    # download (seen from 2026-10-15): all 135 events were rewritten each cycle.
    lines = [line for line in data.split(b"\r\n") if not line.startswith(_VOLATILE_PREFIXES)]
    return hashlib.sha256(b"\r\n".join(lines)).hexdigest()


def build_resources(feed: bytes, namespace: str) -> dict[str, MirrorResource]:
    """Split a feed into calendar objects keyed by resource name.

    Each object gets a UID derived from the source UID and ``namespace`` (the
    target calendar), so the copy never shares a UID with the subscription.
    """
    calendar = icalendar.Calendar.from_ical(feed)
    timezones = {str(tz["TZID"]): tz for tz in calendar.walk("VTIMEZONE")}
    groups: dict[str, list[Any]] = {}
    for event in calendar.walk("VEVENT"):
        groups.setdefault(str(event["UID"]), []).append(event)

    resources = {}
    for uid, events in groups.items():
        digest = hashlib.sha256(f"{namespace}\0{uid}".encode()).hexdigest()[:32]
        mirror_uid = f"{RESOURCE_PREFIX}{digest}"
        out = icalendar.Calendar()  # type: ignore[no-untyped-call]
        out.add("PRODID", PRODID)
        out.add("VERSION", "2.0")
        tzids = sorted(set().union(*(_tzids(e) for e in events)))
        for tzid in tzids:
            if tzid in timezones:
                out.add_component(timezones[tzid])
        # Master first, then overrides in a stable order.
        events.sort(key=lambda e: ("RECURRENCE-ID" in e, str(e.get("RECURRENCE-ID", ""))))
        for event in events:
            event_copy = copy.deepcopy(event)
            for name in (*_STRIPPED_PROPERTIES, "UID"):
                event_copy.pop(name, None)
            event_copy.subcomponents = [
                c for c in event_copy.subcomponents if c.name != "VALARM"
            ]
            event_copy.add("UID", mirror_uid)
            out.add_component(event_copy)
        if any(tzid not in timezones for tzid in tzids):
            out.add_missing_timezones()
        data = out.to_ical()
        resources[f"{mirror_uid}.ics"] = MirrorResource(data, _content_hash(data))
    return resources


def _google_time(value: dict[str, str]) -> date | datetime:
    if "date" in value:
        return date.fromisoformat(value["date"])
    moment = datetime.fromisoformat(value["dateTime"])
    zone = value.get("timeZone")
    if zone and "/" in zone:
        return moment.astimezone(ZoneInfo(zone))
    return moment.astimezone(UTC)


def _google_event(item: dict[str, Any], uid: str) -> Any:
    """One Google API event as a VEVENT with the given UID."""
    event = icalendar.Event()  # type: ignore[no-untyped-call]
    event.add("UID", uid)
    event.add("DTSTAMP", datetime.fromisoformat(item.get("updated", "2000-01-01T00:00:00Z")))
    event.add("DTSTART", _google_time(item["start"]))
    event.add("DTEND", _google_time(item["end"]))
    if "originalStartTime" in item:
        event.add("RECURRENCE-ID", _google_time(item["originalStartTime"]))
    for name, key in (("SUMMARY", "summary"), ("DESCRIPTION", "description"),
                      ("LOCATION", "location")):
        if item.get(key):
            event.add(name, item[key])
    if item.get("status") == "tentative":
        event.add("STATUS", "TENTATIVE")
    if item.get("transparency") == "transparent":
        event.add("TRANSP", "TRANSPARENT")
    if item.get("recurrence"):
        # RRULE/EXDATE/RDATE lines, kept verbatim from the source.
        lines = "\r\n".join(item["recurrence"])
        rules = icalendar.Event.from_ical(f"BEGIN:VEVENT\r\n{lines}\r\nEND:VEVENT\r\n")
        for name, value in rules.items():
            event[name] = value
    return event


def _new_feed() -> Any:
    calendar = icalendar.Calendar()  # type: ignore[no-untyped-call]
    calendar.add("PRODID", PRODID)
    calendar.add("VERSION", "2.0")
    return calendar


def feed_from_google(items: list[dict[str, Any]]) -> bytes:
    """Rebuild a subscription feed from its Google copy.

    Each event gets back its source UID (stored by Caluna in the private
    extended properties), so it lands on the same mirror resource as the feed
    version and is simply rewritten in place when the feed returns.
    """
    calendar = _new_feed()
    for item in items:
        private = item.get("extendedProperties", {}).get("private", {})
        uid = private.get(GOOGLE_EXT_PROP_SOURCE_UID)
        if not uid or item.get("status") == "cancelled":
            continue
        calendar.add_component(_google_event(item, uid))
    calendar.add_missing_timezones()
    return bytes(calendar.to_ical())


def feed_from_google_calendar(items: list[dict[str, Any]]) -> bytes:
    """A whole Google calendar as a feed, for its copy in iCloud.

    Events keep their iCalUID, which a series shares with its modified
    occurrences, so they land in one resource. A cancelled occurrence becomes
    an EXDATE of its series. Events Caluna wrote itself (iCloud → Google
    copies, marked by their source UID) are left out: bringing them back would
    duplicate iCloud's own events, and loop.
    """
    calendar = _new_feed()
    series: dict[str, Any] = {}
    cancelled = []
    for item in items:
        private = item.get("extendedProperties", {}).get("private", {})
        if private.get(GOOGLE_EXT_PROP_SOURCE_UID) or item.get("eventType") == "workingLocation":
            continue
        if item.get("status") == "cancelled":
            if item.get("recurringEventId") and "originalStartTime" in item:
                cancelled.append(item)
            continue
        event = _google_event(item, item.get("iCalUID") or item["id"])
        if item.get("recurrence"):
            series[item["id"]] = event
        calendar.add_component(event)
    for item in cancelled:
        # A series Caluna wrote, or one not returned, has nothing to cancel.
        if item["recurringEventId"] in series:
            series[item["recurringEventId"]].add("EXDATE", _google_time(item["originalStartTime"]))
    calendar.add_missing_timezones()
    return bytes(calendar.to_ical())


class ICloudMirror:
    """Keeps copy targets equal to their subscription feed or Google calendar."""

    def __init__(
        self,
        source: ICloudCalDAVClient,
        db: SyncDatabase,
        google: GoogleCalendarClient | None = None,
    ) -> None:
        self.source = source
        self.db = db
        self.google = google

    def run_all(self, mirrors: list[ICloudMirrorConfig], dry_run: bool = False) -> int:
        """Run every mirror; return how many failed. Never raises."""
        failed = 0
        for mirror in mirrors:
            try:
                self.run(mirror, dry_run)
            except SourceUnavailableError:
                # The engine already reports feed outages past their grace
                # period; the copy simply waits for the feed to come back.
                logger.warning("Mirror skipped: subscription and its Google copy unavailable.")
            except Exception as e:
                logger.error("Mirror failed: %s", safe_error(e))
                failed += 1
        return failed

    def run_imports(self, imports: list[GoogleImportConfig], dry_run: bool = False) -> int:
        """Run every Google import; return how many failed. Never raises."""
        failed = 0
        for item in imports:
            try:
                self.run_import(item, dry_run)
            except Exception as e:
                logger.error("Google import failed: %s", safe_error(e))
                failed += 1
        return failed

    def run(self, mirror: ICloudMirrorConfig, dry_run: bool = False) -> None:
        """Bring one target calendar in line with its subscription."""
        if mirror.source == mirror.target:
            raise ValueError("Mirror source and target must differ")
        try:
            feed = self.source.subscription_feed(mirror.source)
        except SourceUnavailableError:
            feed = self._google_feed(mirror)
            logger.warning("Subscription unavailable; mirror filled from its Google copy.")
        self._sync_target(mirror.target, feed, dry_run)

    def run_import(self, item: GoogleImportConfig, dry_run: bool = False) -> None:
        """Bring one target calendar in line with its Google calendar."""
        if self.google is None:
            raise RuntimeError("Google import needs the Google client")
        # The source may be a calendar Caluna also writes iCloud events into
        # (e.g. "Caluna - EDT", where ChatGPT adds events): only the events
        # Caluna did not write are copied, so nothing goes round in a loop.
        items = self.google.list_events(self.google.resolve_calendar_id(item.source))
        if not items:
            # Far more likely a reading problem than an emptied calendar.
            logger.warning("Google calendar returned no events; copy left as it is.")
            return
        # The first copy of a long history spans several cycles instead of
        # outliving the service's time limit.
        self._sync_target(
            item.target, feed_from_google_calendar(items), dry_run,
            max_writes=ICLOUD_COPY_MAX_WRITES,
        )

    def _sync_target(
        self, target: str, feed: bytes, dry_run: bool, *, max_writes: int | None = None
    ) -> None:
        target_url = self.source.regular_calendar_url(target).rstrip("/") + "/"
        target_id = urlparse(target_url).path.rstrip("/").rsplit("/", 1)[-1]
        desired = build_resources(feed, target_id)
        remote = self._list_remote(target_url)
        stored = self.db.get_mirror_items(target_id)

        to_write = [
            name for name, res in desired.items()
            if name not in remote
            or name not in stored
            or stored[name]["content_hash"] != res.content_hash
            or stored[name]["etag"] != remote[name]
        ]
        to_delete = sorted(set(remote) - set(desired))
        forgotten = sorted(set(stored) - set(desired) - set(remote))

        if not to_write and not to_delete and not forgotten:
            logger.info(f"Mirror up to date ({len(desired)} events).")
            return
        logger.info(
            f"Mirror: {len(to_write)} to write, {len(to_delete)} to delete, "
            f"{len(desired) - len(to_write)} unchanged."
        )
        if max_writes is not None and len(to_write) > max_writes:
            logger.info(f"Writing {max_writes} this cycle, the rest on the next ones.")
            to_write = to_write[:max_writes]
        if dry_run:
            return

        errors = 0
        written = {}
        for name in to_write:
            try:
                etag = self._put(urljoin(target_url, name), desired[name].data)
                written[name] = etag
                with self.db.transaction():
                    self.db.save_mirror_item(target_id, name, desired[name].content_hash, etag)
            except Exception as e:
                errors += 1
                logger.error("Mirror write failed: %s", safe_error(e))
        for name in to_delete:
            try:
                self._delete(urljoin(target_url, name))
                with self.db.transaction():
                    self.db.delete_mirror_item(target_id, name)
            except Exception as e:
                errors += 1
                logger.error("Mirror delete failed: %s", safe_error(e))
        with self.db.transaction():
            for name in forgotten:
                self.db.delete_mirror_item(target_id, name)

        # A PUT response may omit the ETag; without it the next cycle would see
        # a mismatch and rewrite the event forever.
        if any(etag is None for etag in written.values()):
            remote = self._list_remote(target_url)
            with self.db.transaction():
                for name, etag in written.items():
                    if etag is None and name in remote:
                        self.db.save_mirror_item(
                            target_id, name, desired[name].content_hash, remote[name]
                        )
        if errors:
            raise RuntimeError(f"Mirror failed for {errors} event(s).")
        logger.info(f"Mirror updated: {len(written)} written, {len(to_delete)} deleted.")

    def _google_feed(self, mirror: ICloudMirrorConfig) -> bytes:
        """The subscription's Google copy as a feed; SourceUnavailableError if none."""
        mapping_name = f"auto_{self.source.subscription_id(mirror.source)}"
        managed = self.db.get_managed_calendar(mapping_name)
        if self.google is None or managed is None:
            raise SourceUnavailableError("No Google copy of the subscription")
        items = self.google.list_managed_events(managed["google_calendar_id"], mapping_name)
        # An empty copy is far more likely a problem than an empty timetable:
        # never let it empty the mirror.
        if not items:
            raise SourceUnavailableError("Google copy of the subscription is empty")
        return feed_from_google(items)

    @property
    def _dav(self) -> Any:
        if self.source.client is None:
            raise RuntimeError("Not connected")
        return self.source.client

    def _list_remote(self, target_url: str) -> dict[str, str | None]:
        """ETag of every resource this mirror owns in the target calendar."""
        response = self._dav.propfind(target_url, props=_PROPFIND_ETAGS, depth=1)
        if response.status >= 300:
            raise RuntimeError(f"Target listing failed with HTTP {response.status}")
        owned: dict[str, str | None] = {}
        # Same trust level as the source's own PROPFIND parsing: iCloud's answer.
        for item in ElementTree.fromstring(response._raw):  # noqa: S314
            href = unquote(item.findtext("{DAV:}href", ""))
            name = href.rstrip("/").rsplit("/", 1)[-1]
            if not (name.startswith(RESOURCE_PREFIX) and name.endswith(".ics")):
                continue
            owned[name] = _etag(item.findtext(".//{DAV:}getetag"))
        return owned

    def _put(self, url: str, data: bytes) -> str | None:
        response = self._dav.put(
            url, data.decode("utf-8"), {"Content-Type": "text/calendar; charset=utf-8"}
        )
        if response.status not in (200, 201, 204):
            raise RuntimeError(f"Write rejected with HTTP {response.status}")
        headers = response.headers or {}
        return _etag(headers.get("ETag") or headers.get("etag"))

    def _delete(self, url: str) -> None:
        response = self._dav.delete(url)
        if response.status not in (200, 204, 404):
            raise RuntimeError(f"Delete rejected with HTTP {response.status}")
