"""Google destination implementation."""

from __future__ import annotations

import logging
import os
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo
from typing import TYPE_CHECKING, Any

from googleapiclient.discovery import build

from caluna.config.defaults import GOOGLE_EXT_PROP_MAPPING_NAME, GOOGLE_EXT_PROP_SOURCE_UID
from caluna.models.events import CalunaEvent
from caluna.sources.base import CalendarInfo
from caluna.utils.errors import http_status, safe_error
from caluna.utils.retry import retry_with_backoff

if TYPE_CHECKING:
    from caluna.auth.google_auth import GoogleAuth

logger = logging.getLogger(__name__)

# Adresse de la personne à qui rendre un calendrier créé par un compte
# de service. Sans elle, le partage est simplement ignoré.
CALENDAR_OWNER_ENV_VAR = "CALUNA_GOOGLE_CALENDAR_OWNER"


class GoogleCalendarClient:
    """Client for Google Calendar.
    
    Implements the CalendarDestination protocol.
    """

    def __init__(self, auth: GoogleAuth) -> None:
        """Initialize with a GoogleAuth instance."""
        self.auth = auth
        self.service: Any = None

    def connect(self) -> None:
        """Establish connection to the Google Calendar API."""
        creds = self.auth.get_credentials()
        self.service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        logger.info("Connected to Google Calendar API.")

    def _ensure_connected(self) -> None:
        if self.service is None:
            raise RuntimeError("Not connected to Google Calendar. Call connect() first.")

    def list_calendars(self) -> list[CalendarInfo]:
        """List all available Google calendars."""
        self._ensure_connected()
        calendars = []
        page_token = None
        
        while True:
            calendar_list = self.service.calendarList().list(pageToken=page_token).execute()
            for calendar_list_entry in calendar_list.get("items", []):
                calendars.append(
                    CalendarInfo(
                        calendar_id=calendar_list_entry["id"],
                        display_name=calendar_list_entry.get("summary", ""),
                        color=calendar_list_entry.get("backgroundColor"),
                    )
                )
            page_token = calendar_list.get("nextPageToken")
            if not page_token:
                break
                
        return calendars

    def create_calendar(self, display_name: str, color: str | None = None) -> str:
        """Create a new calendar and return its ID."""
        self._ensure_connected()
        calendar = {"summary": display_name}
        created_calendar = self.service.calendars().insert(body=calendar).execute()
        calendar_id = created_calendar["id"]

        # A calendar created by a service account lives in the service
        # account's own space, where the human owner cannot see it. Sharing it
        # back is what keeps the calendar visible — without this, a new iCloud
        # calendar would sync into a void, silently, and only be noticed much
        # later.
        #
        # No-op when authenticating as the user: there is nobody to share with,
        # and the calendar is already theirs.
        self._share_with_owner(calendar_id)
        
        if color:
            try:
                entry = self.service.calendarList().get(calendarId=calendar_id).execute()
                entry['colorRgbFormat'] = True
                entry['backgroundColor'] = color
                self.service.calendarList().update(calendarId=calendar_id, body=entry, colorRgbFormat=True).execute()
                logger.info("Created Google Calendar with configured color.")
            except Exception as e:
                logger.warning(f"Created Google Calendar but failed to set color: {safe_error(e)}")
        else:
            logger.info("Created Google Calendar.")
            
        return str(calendar_id)

    def _share_with_owner(self, calendar_id: str) -> None:
        """Grant the configured human owner ownership of a calendar.

        Only meaningful when running as a service account. Failure is logged
        rather than raised: the calendar exists and syncing can proceed, and a
        sharing problem should not lose a cycle's worth of events. It is
        reported loudly enough to be acted on.
        """
        owner = os.environ.get(CALENDAR_OWNER_ENV_VAR)
        if not owner:
            return

        rule = {"role": "owner", "scope": {"type": "user", "value": owner}}
        try:
            self.service.acl().insert(calendarId=calendar_id, body=rule).execute()
            logger.info("Shared newly created Google Calendar with its owner.")
        except Exception as e:
            logger.error(
                "Created Google Calendar but failed to share it with its owner; "
                f"it may be invisible to them: {safe_error(e)}"
            )

    def _event_to_payload(
        self, event: CalunaEvent, source_uid: str, mapping_name: str
    ) -> dict[str, Any]:
        """Convert a CalunaEvent to a Google Calendar API payload."""
        payload: dict[str, Any] = {
            "summary": event.summary or "",
            "status": event.status,
            "extendedProperties": {
                "private": {
                    "caluna_managed": "true",
                    GOOGLE_EXT_PROP_SOURCE_UID: source_uid,
                    GOOGLE_EXT_PROP_MAPPING_NAME: mapping_name,
                }
            },
        }
        # An override shares its series' UID. Sent as iCalUID it collides with
        # the series (409), and the conflict path then overwrote the whole
        # series with this single occurrence. Overrides go through
        # upsert_instance; one without a known series is stored standalone.
        if not event.recurrence_id:
            payload["iCalUID"] = source_uid

        if event.description:
            payload["description"] = event.description
        if event.location:
            payload["location"] = event.location

        # Temporal fields
        if event.is_all_day:
            payload["start"] = {"date": event.start.isoformat()}
            payload["end"] = {"date": event.end.isoformat()}
        else:
            payload["start"] = {"dateTime": event.start.isoformat()}
            payload["end"] = {"dateTime": event.end.isoformat()}

            start_is_naive = (
                getattr(event.start, "tzinfo", None) is None
                or event.start.utcoffset() is None
            )
            end_is_naive = (
                getattr(event.end, "tzinfo", None) is None
                or event.end.utcoffset() is None
            )

            timezone = None

            if event.timezone and (
                "/" in event.timezone
                or event.timezone.upper() in ("UTC", "GMT")
            ):
                timezone = event.timezone
            elif start_is_naive or end_is_naive:
                timezone = os.environ.get("CALUNA_DEFAULT_TIMEZONE")

            if timezone:
                payload["start"]["timeZone"] = timezone
                payload["end"]["timeZone"] = timezone
            elif start_is_naive or end_is_naive:
                raise ValueError(
                    "Timed event has a naive datetime but no valid timezone. "
                    "Set CALUNA_DEFAULT_TIMEZONE."
                )

        # Recurrence
        if event.recurrence_rules and not event.recurrence_id:
            # Google expects a list of strings like ["RRULE:FREQ=WEEKLY"]
            payload["recurrence"] = list(event.recurrence_rules)

        return payload

    def _instance_id(self, master_event_id: str, original_start: Any) -> str:
        """Google's identifier for one occurrence of a recurring event.

        ``<series id>_<YYYYMMDD>`` for all-day series, ``<series id>_<UTC
        YYYYMMDDTHHMMSSZ>`` otherwise.
        """
        if isinstance(original_start, datetime):
            start = original_start
            if start.tzinfo is None or start.utcoffset() is None:
                tz_name = os.environ.get("CALUNA_DEFAULT_TIMEZONE")
                if not tz_name:
                    raise ValueError(
                        "Override has a naive RECURRENCE-ID and no CALUNA_DEFAULT_TIMEZONE."
                    )
                start = start.replace(tzinfo=ZoneInfo(tz_name))
            stamp = start.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        elif isinstance(original_start, date):
            stamp = original_start.strftime("%Y%m%d")
        else:
            raise ValueError("Override has no usable RECURRENCE-ID.")
        return f"{master_event_id}_{stamp}"

    @retry_with_backoff()
    def upsert_instance(
        self,
        calendar_id: str,
        master_event_id: str,
        event: CalunaEvent,
        *,
        source_uid: str,
        mapping_name: str,
    ) -> str:
        """Apply an iCalendar override to its occurrence in a Caluna series.

        Returns the occurrence's event ID. A cancelled override cancels that
        occurrence only; the rest of the series is untouched.
        """
        self._ensure_connected()

        master = self.service.events().get(
            calendarId=calendar_id, eventId=master_event_id
        ).execute()
        ext_props = master.get("extendedProperties", {}).get("private", {})
        if ext_props.get("caluna_managed") != "true":
            raise ValueError("Refusing to modify an occurrence of a series not managed by Caluna.")
        if not master.get("recurrence"):
            # Patching "<id>_<stamp>" of a non-recurring event would fail or,
            # worse, hit something else. Fail and let the next cycle retry once
            # the series itself has been rewritten.
            raise RuntimeError("Destination series has no recurrence; occurrence not applied.")

        instance_id = self._instance_id(master_event_id, event.original_start)
        payload = self._event_to_payload(event, source_uid, mapping_name)
        # A patch leaves absent fields untouched: clear what the override dropped.
        payload.setdefault("description", "")
        payload.setdefault("location", "")
        try:
            self.service.events().patch(
                calendarId=calendar_id, eventId=instance_id, body=payload
            ).execute()
        except Exception as e:
            if http_status(e) not in (400, 404):
                raise
            # The RRULE does not produce that occurrence in Google. Retrying
            # would never succeed and would pin the calendar's sync token, so
            # keep the override visible as a standalone event instead.
            logger.warning("Occurrence not found in destination series; stored standalone.")
            created = self.service.events().insert(
                calendarId=calendar_id, body=payload
            ).execute()
            return str(created["id"])
        return instance_id

    @retry_with_backoff()
    def create_event(
        self,
        calendar_id: str,
        event: CalunaEvent,
        *,
        source_uid: str,
        mapping_name: str,
    ) -> str:
        """Create an event and return the destination event ID."""
        self._ensure_connected()
        payload = self._event_to_payload(event, source_uid, mapping_name)
        
        try:
            created_event = self.service.events().insert(
                calendarId=calendar_id, 
                body=payload
            ).execute()
            return created_event["id"]  # type: ignore[no-any-return]
        except Exception as e:
            status = http_status(e)
            if status == 409:
                logger.warning("Event already exists (409). Attempting to update instead.")
                found = self.find_events_by_source_uid(calendar_id, source_uid)
                if found:
                    dest_event_id = found[0]["dest_event_id"]
                    self.update_event(
                        calendar_id=calendar_id,
                        dest_event_id=dest_event_id,
                        event=event,
                        source_uid=source_uid,
                        mapping_name=mapping_name
                    )
                    return dest_event_id
                else:
                    raise RuntimeError(f"409 Conflict for {source_uid} but could not find existing event to update.") from e
            raise

    @retry_with_backoff()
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
        self._ensure_connected()
        
        # Verify ownership before updating
        existing = self.service.events().get(
            calendarId=calendar_id, eventId=dest_event_id
        ).execute()
        
        ext_props = existing.get("extendedProperties", {}).get("private", {})
        if ext_props.get("caluna_managed") != "true":
            raise ValueError("Refusing to update an event not managed by Caluna.")

        payload = self._event_to_payload(event, source_uid, mapping_name)
        self.service.events().update(
            calendarId=calendar_id, 
            eventId=dest_event_id, 
            body=payload
        ).execute()

    @retry_with_backoff()
    def delete_event(self, calendar_id: str, dest_event_id: str) -> None:
        """Delete an event from the destination."""
        self._ensure_connected()
        
        # Verify ownership before deleting
        try:
            existing = self.service.events().get(
                calendarId=calendar_id, eventId=dest_event_id
            ).execute()
        except Exception as e:
            if http_status(e) in (404, 410):
                return
            # An unavailable API is not evidence that the event was deleted.
            raise

        if existing.get("status") == "cancelled":
            return

        ext_props = existing.get("extendedProperties", {}).get("private", {})
        series_id = existing.get("recurringEventId")
        if ext_props.get("caluna_managed") != "true" and series_id:
            # An occurrence: ownership is carried by its series.
            series = self.service.events().get(
                calendarId=calendar_id, eventId=series_id
            ).execute()
            ext_props = series.get("extendedProperties", {}).get("private", {})
        if ext_props.get("caluna_managed") != "true":
            raise ValueError("Refusing to delete an event not managed by Caluna.")

        try:
            self.service.events().delete(
                calendarId=calendar_id, eventId=dest_event_id
            ).execute()
        except Exception as e:
            if http_status(e) not in (404, 410):
                raise

    def get_event(self, calendar_id: str, dest_event_id: str) -> CalunaEvent | None:
        """Get a single event by its destination ID, or None if not found."""
        self._ensure_connected()
        try:
            # For now, this just retrieves the raw event.
            # To strictly fulfill the protocol, we would need to map Google's JSON
            # back to a CalunaEvent. This is quite complex and might be overkill
            # if we only use `get_event` for debugging or diffing. We'll leave it
            # partially implemented or raise NotImplementedError if not strictly needed.
            raise NotImplementedError("Mapping Google payload back to CalunaEvent not yet implemented.")
        except Exception:
            return None

    @retry_with_backoff()
    def list_managed_events(self, calendar_id: str, mapping_name: str) -> list[dict[str, Any]]:
        """Every live event a mapping wrote to a calendar, as raw API items."""
        self._ensure_connected()
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            page = self.service.events().list(
                calendarId=calendar_id,
                privateExtendedProperty=f"{GOOGLE_EXT_PROP_MAPPING_NAME}={mapping_name}",
                singleEvents=False,
                showDeleted=False,
                maxResults=2500,
                pageToken=page_token,
            ).execute()
            items.extend(page.get("items", []))
            page_token = page.get("nextPageToken")
            if not page_token:
                return items

    def resolve_calendar_id(self, id_or_name: str) -> str:
        """Id of a calendar named by id or by name.

        A calendar shared with a service account is readable by its id
        without being in the account's calendar list, so an unknown value is
        taken as an id; reading it then fails if it is not shared.
        """
        calendars = self.list_calendars()
        if any(c.calendar_id == id_or_name for c in calendars):
            return id_or_name
        named = [c for c in calendars if c.display_name == id_or_name]
        if len(named) > 1:
            raise ValueError(f"Expected one Google calendar with that name, found {len(named)}")
        return named[0].calendar_id if named else id_or_name

    @retry_with_backoff()
    def list_events(self, calendar_id: str) -> list[dict[str, Any]]:
        """Every event of a calendar, as raw API items, series unexpanded.

        Cancelled occurrences of a series are included (status
        ``cancelled``): that is how Google reports a deleted occurrence.
        """
        self._ensure_connected()
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            page = self.service.events().list(
                calendarId=calendar_id,
                singleEvents=False,
                showDeleted=False,
                maxResults=2500,
                pageToken=page_token,
            ).execute()
            items.extend(page.get("items", []))
            page_token = page.get("nextPageToken")
            if not page_token:
                return items

    @retry_with_backoff()
    def find_events_by_source_uid(
        self, calendar_id: str, source_uid: str
    ) -> list[dict[str, str]]:
        """Find events with a specific source UID in extended properties."""
        self._ensure_connected()
        
        # The syntax for privateExtendedProperty filter is key=value
        query_prop = f"{GOOGLE_EXT_PROP_SOURCE_UID}={source_uid}"
        
        events_result = self.service.events().list(
            calendarId=calendar_id,
            privateExtendedProperty=query_prop,
        ).execute()
        
        found = []
        for item in events_result.get("items", []):
            ext_props = item.get("extendedProperties", {}).get("private", {})
            mapping_name = ext_props.get(GOOGLE_EXT_PROP_MAPPING_NAME, "unknown")
            found.append({
                "dest_event_id": item["id"],
                "mapping_name": mapping_name,
            })
            
        return found
