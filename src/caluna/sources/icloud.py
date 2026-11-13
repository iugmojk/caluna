"""iCloud CalDAV source implementation."""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from typing import TYPE_CHECKING
from urllib.parse import urlparse
from urllib.request import urlopen
from types import SimpleNamespace
from xml.etree import ElementTree

import caldav
import icalendar
from caldav.lib import error as caldav_error

from caluna.models.events import CalunaEvent, Reminder
from caluna.sources.base import CalendarInfo, SourceUnavailableError, SyncResult
from caluna.utils.errors import safe_error

if TYPE_CHECKING:
    from caluna.auth.icloud_auth import ICloudAuth

logger = logging.getLogger(__name__)


class ICloudCalDAVClient:
    """Client for iCloud CalDAV.
    
    Implements the CalendarSource protocol.
    """

    def __init__(self, auth: ICloudAuth) -> None:
        self.auth = auth
        self.client: caldav.DAVClient | None = None
        self.principal: caldav.Principal | None = None
        self._subscriptions: dict[str, str] = {}
        self._subscription_names: dict[str, str] = {}
        self._subscriptions_loaded = False
        # Raw feed per subscription for this process, None after a failed fetch,
        # so the mirrors reuse the engine's download instead of repeating it.
        self._feeds: dict[str, bytes | None] = {}

    def connect(self) -> None:
        """Establish connection to iCloud CalDAV."""
        username, password, server = self.auth.get_credentials()
        url = f"https://{server}/"
        self.client = caldav.DAVClient(
            url=url, 
            username=username, 
            password=password,
            timeout=300  # 5 minute timeout for large initial syncs
        )
        self.principal = self.client.principal()
        logger.info("Connected to iCloud CalDAV.")

    def _ensure_connected(self) -> None:
        if self.principal is None or self.client is None:
            raise RuntimeError("Not connected. Call connect() first.")

    def list_calendars(self) -> list[CalendarInfo]:
        """List all available calendars."""
        self._ensure_connected()
        calendars = self.principal.calendars()
        
        infos = []
        for cal in calendars:
            cal_url = str(cal.url)
            # The calendar ID should be the basename of the URL for iCloud
            cal_id = os.path.basename(urlparse(cal_url).path.rstrip('/'))
            display_name = cal.get_display_name() or cal_id
            
            # Extract calendar color from properties
            color = None
            try:
                props = cal.get_properties()
                for prop_tag, prop_val in props.items():
                    if "calendar-color" in str(prop_tag).lower():
                        color_val = str(prop_val).strip()
                        # Apple often provides #RRGGBBAA, Google expects #RRGGBB
                        if color_val.startswith("#") and len(color_val) == 9:
                            color = color_val[:7]
                        elif color_val.startswith("#"):
                            color = color_val
                        break
            except Exception as e:
                logger.debug(f"Could not fetch calendar properties: {safe_error(e)}")
            
            infos.append(
                CalendarInfo(
                    calendar_id=cal_id,
                    display_name=display_name,
                    color=color
                )
            )
            
        infos.extend(self._list_subscriptions())
        return infos

    def _list_subscriptions(self) -> list[CalendarInfo]:
        """Discover only explicitly enabled subscriptions, without logging feed URLs."""
        names = getattr(self.auth.config, "subscribed_calendars", [])
        if not isinstance(names, list) or not names:
            self._subscriptions_loaded = True
            return []
        body = """<d:propfind xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/"
            xmlns:i="http://apple.com/ns/ical/"><d:prop><d:displayname/>
            <d:resourcetype/><cs:source/><i:calendar-color/></d:prop></d:propfind>"""
        response = self.client.propfind(str(self.principal.calendar_home_set.url), props=body, depth=1)
        infos = []
        subscriptions = {}
        subscription_names = {}
        for item in ElementTree.fromstring(response._raw):
            props = {}
            for propstat in item.findall("{DAV:}propstat"):
                if " 200 " in propstat.findtext("{DAV:}status", ""):
                    props.update({p.tag: p for p in propstat.find("{DAV:}prop")})
            name = props.get("{DAV:}displayname")
            kind = props.get("{DAV:}resourcetype")
            if name is None or name.text not in names or kind is None:
                continue
            if kind.find("{http://calendarserver.org/ns/}subscribed") is None:
                continue
            source = props.get("{http://calendarserver.org/ns/}source")
            url = source.findtext("{DAV:}href") if source is not None else None
            if not url:
                raise ValueError("Enabled iCloud subscription has no feed URL")
            if url.startswith("webcal://"):
                url = "https://" + url[len("webcal://"):]
            if urlparse(url).scheme not in ("https", "http"):
                raise ValueError("Unsupported subscription URL scheme")
            calendar_id = os.path.basename(urlparse(item.findtext("{DAV:}href")).path.rstrip("/"))
            color = props.get("{http://apple.com/ns/ical/}calendar-color")
            infos.append(CalendarInfo(calendar_id=calendar_id, display_name=name.text,
                                      color=color.text[:7] if color is not None and color.text else None))
            subscriptions[calendar_id] = url
            subscription_names[name.text] = calendar_id
        self._subscriptions_loaded = True
        self._subscriptions = subscriptions
        self._subscription_names = subscription_names
        return infos

    def _subscription_changes(self, calendar_id: str, sync_token: str | None) -> SyncResult:
        # Fetch with a separate HTTP client: never send iCloud credentials to the feed host.
        self._feeds[calendar_id] = None
        try:
            with urlopen(self._subscriptions[calendar_id], timeout=60) as response:
                data = response.read()
            calendar = icalendar.Calendar.from_ical(data)
            if calendar.name != "VCALENDAR":
                raise ValueError("Expected VCALENDAR")
            components = calendar.walk("VEVENT")
            # Fail closed: a malformed feed must not be mistaken for deleted events.
            if any(not e.get("UID") or not e.get("DTSTART") for e in components):
                raise ValueError("Incomplete event")
            events = self._parse_raw_event(SimpleNamespace(data=data, etag=None))
            if len(events) != len(components):
                raise ValueError("Incomplete feed parsing")
            self._feeds[calendar_id] = data
        except Exception:
            raise SourceUnavailableError(
                "Could not fetch or parse subscribed calendar; sync state preserved"
            ) from None
        previous = json.loads(sync_token) if sync_token else {"uids": []}
        current = sorted({event.uid for event in events})
        # Detect recurrence overrides removed while their parent UID survives.
        previous_keys = {tuple(key) for key in previous.get("keys", [])}
        current_keys = {(event.uid, event.recurrence_id) for event in events}
        deleted = set(previous["uids"]) - set(current)
        deleted.update(uid for uid, _ in previous_keys - current_keys)
        # The planner handles complete UID removals. Recurrence changes are kept
        # explicit rather than silently leaving stale instances behind.
        if deleted & set(current):
            raise RuntimeError("Subscription recurrence removal requires reconciliation")
        token = json.dumps({"uids": current, "keys": sorted(current_keys, key=str)})
        return SyncResult(modified=events, deleted_uids=sorted(deleted), new_sync_token=token)

    def subscription_id(self, display_name: str) -> str:
        """Calendar id of an enabled subscription, by display name."""
        self._ensure_connected()
        if not self._subscriptions_loaded:
            self._list_subscriptions()
        calendar_id = self._subscription_names.get(display_name)
        if calendar_id is None:
            raise ValueError("Mirror source is not an enabled subscription")
        return calendar_id

    def subscription_feed(self, display_name: str) -> bytes:
        """Raw, validated feed of an enabled subscription, fetched once per process.

        Raises SourceUnavailableError when the feed could not be read this cycle.
        """
        calendar_id = self.subscription_id(display_name)
        if calendar_id not in self._feeds:
            self._subscription_changes(calendar_id, None)
        data = self._feeds[calendar_id]
        if data is None:
            raise SourceUnavailableError("Subscribed calendar unavailable this cycle")
        return data

    def regular_calendar_url(self, display_name: str) -> str:
        """URL of the one regular (non-subscribed) calendar with this display name."""
        self._ensure_connected()
        matches = [
            cal for cal in self.principal.calendars()
            if cal.get_display_name() == display_name
        ]
        if len(matches) != 1:
            raise ValueError(f"Expected one regular calendar with that name, found {len(matches)}")
        return str(matches[0].url)

    def _get_calendar_by_id(self, calendar_id: str) -> caldav.Calendar:
        self._ensure_connected()
        calendars = self.principal.calendars()
        for cal in calendars:
            cal_url = str(cal.url)
            cal_basename = os.path.basename(urlparse(cal_url).path.rstrip('/'))
            display_name = cal.get_display_name() or ""
            if cal_basename == calendar_id or display_name == calendar_id:
                return cal
        raise ValueError(f"Calendar not found: {calendar_id}")

    def get_events(self, calendar_id: str) -> list[CalunaEvent]:
        """Get all events from a calendar (full sync)."""
        if calendar_id in self._subscriptions:
            return self._subscription_changes(calendar_id, None).modified
        cal = self._get_calendar_by_id(calendar_id)
        raw_events = cal.events()
        
        caluna_events = []
        for raw_event in raw_events:
            caluna_events.extend(self._parse_raw_event(raw_event))
            
        return caluna_events

    def get_changes(self, calendar_id: str, sync_token: str | None) -> SyncResult:
        """Get changes since the last sync using sync-token."""
        if not self._subscriptions_loaded:
            self._list_subscriptions()
        if calendar_id in self._subscriptions:
            return self._subscription_changes(calendar_id, sync_token)
        cal = self._get_calendar_by_id(calendar_id)
        
        try:
            created_or_modified = []
            deleted_hrefs = []
            
            if sync_token:
                # Fetch the delta since the previously stored token.
                # get_objects_by_sync_token() already performs the sync-collection
                # request and returns a collection carrying the new token.
                collection = cal.get_objects_by_sync_token(
                    sync_token=sync_token,
                    load_objects=False,
                )
                new_sync_token = collection.sync_token

                for obj in collection:
                    try:
                        # Changed resources are returned unloaded. Loading the
                        # object distinguishes live objects from deletions.
                        obj.load()
                        created_or_modified.extend(self._parse_raw_event(obj))
                    except caldav_error.NotFoundError:
                        basename = os.path.basename(urlparse(str(obj.url)).path)
                        if basename.endswith(".ics"):
                            deleted_hrefs.append(basename[:-4])
            else:
                # Initial sync (get everything + initial sync token)
                # First get the sync token quickly without loading objects
                collection = cal.objects_by_sync_token(load_objects=False)
                new_sync_token = collection.sync_token
                
                logger.debug("Fetching events for initial calendar sync...")
                
                # Fetch objects in chunks to avoid Apple server timeouts on massive calendars
                all_objects = collection.objects
                chunk_size = 500
                total = len(all_objects)
                logger.info(f"Downloading {total} events from iCloud in chunks of {chunk_size}...")
                
                for i in range(0, total, chunk_size):
                    chunk = all_objects[i:i + chunk_size]
                    logger.debug(f"Fetching chunk {i // chunk_size + 1}/{(total + chunk_size - 1) // chunk_size}...")
                    
                    # multiget returns a list of populated Event objects in a single REPORT
                    populated_chunk = cal.multiget([obj.url for obj in chunk])
                    
                    for obj in populated_chunk:
                        created_or_modified.extend(self._parse_raw_event(obj))
                        
                logger.debug(f"Successfully fetched and parsed {total} events.")
                    
            return SyncResult(
                modified=created_or_modified,
                deleted_uids=deleted_hrefs,
                new_sync_token=new_sync_token
            )
            
        except Exception as e:
            logger.error(f"Source sync failed: {safe_error(e)}")
            raise

    def _parse_raw_event(self, raw_event: caldav.Event) -> list[CalunaEvent]:
        """Parse a caldav Event into one or more CalunaEvents."""
        try:
            ical_data = raw_event.data
            parsed_cal = icalendar.Calendar.from_ical(ical_data)
        except Exception as e:
            logger.warning(f"Failed to parse source event: {safe_error(e)}")
            return []
            
        events = []
        etag = raw_event.etag
        
        for component in parsed_cal.walk("VEVENT"):
            uid_prop = component.get("uid")
            if not uid_prop:
                continue
                
            uid = str(uid_prop)
            
            # Start and end
            dtstart = component.get("dtstart")
            dtend = component.get("dtend")
            
            if not dtstart:
                continue
                
            start_val = dtstart.dt
            end_val = dtend.dt if dtend else start_val
            
            is_all_day = False
            if isinstance(start_val, date) and not isinstance(start_val, datetime):
                is_all_day = True
                
            timezone = None
            if hasattr(dtstart, "params") and "TZID" in dtstart.params:
                timezone = str(dtstart.params["TZID"])
            elif hasattr(start_val, "tzinfo") and start_val.tzinfo:
                # Fallback, though tzname() often returns abbreviations like 'CET' which Google rejects
                tzname = start_val.tzname()
                if tzname:
                    timezone = str(tzname)
                    
            # Text properties
            summary = str(component.get("summary")) if component.get("summary") else None
            description = str(component.get("description")) if component.get("description") else None
            location = str(component.get("location")) if component.get("location") else None
            
            # Recurrence
            rrules = []
            if "rrule" in component:
                rrule_prop = component.get("rrule")
                # icalendar returns a vRecur, which supports to_ical()
                raw_rrule = rrule_prop.to_ical().decode("utf-8")
                rrules.append(f"RRULE:{raw_rrule}")

            # Deleted (EXDATE) and added (RDATE) occurrences. Without EXDATE, an
            # occurrence deleted in Apple Calendar would stay visible in Google.
            for name in ("EXDATE", "RDATE"):
                prop = component.get(name)
                if prop is None:
                    continue
                for item in prop if isinstance(prop, list) else [prop]:
                    rrules.append(str(component.content_line(name, item)))

            rec_id = None
            original_start = None
            if "recurrence-id" in component:
                rec_id_prop = component.get("recurrence-id")
                rec_id = rec_id_prop.to_ical().decode("utf-8")
                original_start = rec_id_prop.dt
                
            sequence = 0
            if "sequence" in component:
                try:
                    sequence = int(str(component.get("sequence")))
                except ValueError:
                    pass
                    
            status_val = str(component.get("status", "confirmed")).lower()
            
            # Reminders
            reminders = []
            for alarm in component.walk("VALARM"):
                action = str(alarm.get("action", "")).lower()
                # Simplified trigger parsing for MVP
                # A proper implementation would parse the duration (e.g. -P15M)
                trigger = alarm.get("trigger")
                if trigger and hasattr(trigger, "dt"):
                    # For MVP we default to 15 mins if we can't parse easily
                    reminders.append(Reminder(method=action, minutes_before=15))
            
            caluna_event = CalunaEvent(
                uid=uid,
                start=start_val,
                end=end_val,
                is_all_day=is_all_day,
                summary=summary,
                description=description,
                location=location,
                timezone=timezone,
                recurrence_rules=tuple(rrules),
                recurrence_id=rec_id,
                original_start=original_start,
                status=status_val,
                sequence=sequence,
                etag=etag,
                reminders=tuple(reminders),
                raw_ical=ical_data,
            )
            events.append(caluna_event)
            
        return events
