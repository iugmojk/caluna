"""Unit tests for the iCloud CalDAV client."""

import datetime
from unittest.mock import MagicMock

import pytest

from caluna.models.events import CalunaEvent
from caluna.sources.icloud import ICloudCalDAVClient

# Minimal iCalendar VCALENDAR with one VEVENT
MOCK_ICAL = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Apple Inc.//macOS 14.5//EN
CALSCALE:GREGORIAN
BEGIN:VEVENT
CREATED:20260228T102217Z
DTEND:20260303T200000Z
DTSTAMP:20260308T210437Z
DTSTART:20260303T190000Z
LAST-MODIFIED:20260228T102217Z
RRULE:FREQ=WEEKLY;UNTIL=20260303T225959Z
SEQUENCE:0
SUMMARY:My Test Event
UID:0BB90394-B46B-4BB6-90E5-7783B76EC845
TRANSP:OPAQUE
END:VEVENT
END:VCALENDAR"""

@pytest.fixture
def mock_auth():
    auth = MagicMock()
    auth.get_credentials.return_value = ("user", "pass", "caldav.icloud.com")
    return auth

@pytest.fixture
def mock_caldav(mocker):
    client = MagicMock()
    principal = MagicMock()
    client.principal.return_value = principal
    mocker.patch("caluna.sources.icloud.caldav.DAVClient", return_value=client)
    return client, principal


def test_list_calendars(mock_auth, mock_caldav):
    client, principal = mock_caldav
    
    mock_cal = MagicMock()
    mock_cal.url = "https://caldav.icloud.com/2013/calendars/cal-id-1/"
    mock_cal.get_display_name.return_value = "Work"
    principal.calendars.return_value = [mock_cal]
    
    icloud = ICloudCalDAVClient(auth=mock_auth)
    icloud.connect()
    
    cals = icloud.list_calendars()
    assert len(cals) == 1
    assert cals[0].calendar_id == "cal-id-1"
    assert cals[0].display_name == "Work"


def test_get_changes(mock_auth, mock_caldav):
    client, principal = mock_caldav
    
    mock_cal = MagicMock()
    mock_cal.url = "https://caldav.icloud.com/2013/calendars/cal-id-1/"
    principal.calendars.return_value = [mock_cal]
    
    mock_event = MagicMock()
    mock_event.data = MOCK_ICAL
    mock_event.etag = "etag-123"
    
    mock_sync_result = MagicMock()
    mock_sync_result.objects = [mock_event]
    mock_sync_result.deleted = ["https://caldav.icloud.com/2013/calendars/cal-id-1/deleted-uid.ics"]
    mock_sync_result.sync_token = "new-token"
    
    from caldav.lib.error import NotFoundError
    deleted_event = MagicMock()
    deleted_event.url = "https://caldav.icloud.com/calendars/synthetic/deleted-uid.ics"
    deleted_event.load.side_effect = NotFoundError()
    mock_sync_result.__iter__.side_effect = lambda: iter([mock_event, deleted_event])
    mock_cal.get_objects_by_sync_token.return_value = mock_sync_result
    
    icloud = ICloudCalDAVClient(auth=mock_auth)
    icloud.connect()
    
    result = icloud.get_changes("cal-id-1", sync_token="old-token")
    
    assert result.new_sync_token == "new-token"
    assert len(result.deleted_uids) == 1
    assert result.deleted_uids[0] == "deleted-uid"
    
    assert len(result.modified) == 1
    event = result.modified[0]
    assert event.uid == "0BB90394-B46B-4BB6-90E5-7783B76EC845"
    assert event.summary == "My Test Event"
    assert event.etag == "etag-123"
    assert len(event.recurrence_rules) == 1
    assert "FREQ=WEEKLY" in event.recurrence_rules[0]
