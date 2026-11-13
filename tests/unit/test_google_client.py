"""Unit tests for Google destination client."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from caluna.destinations.google import GoogleCalendarClient
from caluna.models.events import CalunaEvent


@pytest.fixture
def mock_auth():
    auth = MagicMock()
    auth.get_credentials.return_value = MagicMock()
    return auth


@pytest.fixture
def mock_service(mocker):
    service = MagicMock()
    mocker.patch("caluna.destinations.google.build", return_value=service)
    return service


def test_connect(mock_auth, mock_service):
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    assert client.service == mock_service


def test_list_calendars(mock_auth, mock_service):
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    
    mock_service.calendarList().list().execute.return_value = {
        "items": [
            {"id": "cal1", "summary": "Test Calendar", "backgroundColor": "#ffffff"}
        ]
    }
    
    cals = client.list_calendars()
    assert len(cals) == 1
    assert cals[0].calendar_id == "cal1"
    assert cals[0].display_name == "Test Calendar"


def test_create_event(mock_auth, mock_service):
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    
    mock_service.events().insert().execute.return_value = {"id": "new_event_id"}
    
    event = CalunaEvent(
        uid="src_uid_123",
        start=datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc),
        end=datetime(2025, 1, 1, 11, 0, tzinfo=timezone.utc),
        is_all_day=False,
        summary="Test Meeting",
    )
    
    dest_id = client.create_event(
        "cal1", event, source_uid="src_uid_123", mapping_name="test_map"
    )
    
    assert dest_id == "new_event_id"
    # Verify payload format
    call_args = mock_service.events().insert.call_args[1]
    assert call_args["calendarId"] == "cal1"
    body = call_args["body"]
    assert body["summary"] == "Test Meeting"
    assert body["extendedProperties"]["private"]["caluna_managed"] == "true"
    assert body["extendedProperties"]["private"]["caluna_source_uid"] == "src_uid_123"


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_delete_does_not_treat_api_failure_as_missing(mock_auth, mock_service, monkeypatch, status):
    from googleapiclient.errors import HttpError
    from httplib2 import Response
    monkeypatch.setattr("caluna.utils.retry.time.sleep", lambda _: None)
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    mock_service.events().get().execute.side_effect = HttpError(
        Response({"status": status}), b'{"error": {"message": "synthetic failure"}}'
    )
    with pytest.raises(HttpError):
        client.delete_event("synthetic-calendar", "synthetic-event")
    mock_service.events().delete.assert_not_called()


@pytest.mark.parametrize("status", [404, 410])
def test_delete_accepts_already_absent_event(mock_auth, mock_service, status):
    from googleapiclient.errors import HttpError
    from httplib2 import Response
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    mock_service.events().get().execute.side_effect = HttpError(Response({"status": status}), b'{}')
    client.delete_event("synthetic-calendar", "synthetic-event")
    mock_service.events().delete.assert_not_called()


def test_delete_accepts_cancelled_event(mock_auth, mock_service):
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    mock_service.events().get().execute.return_value = {"status": "cancelled"}
    client.delete_event("synthetic-calendar", "synthetic-event")
    mock_service.events().delete.assert_not_called()


def test_delete_propagates_transport_error(mock_auth, mock_service):
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    mock_service.events().get().execute.side_effect = ConnectionError("synthetic offline")
    with pytest.raises(ConnectionError):
        client.delete_event("synthetic-calendar", "synthetic-event")
    mock_service.events().delete.assert_not_called()


def test_delete_checks_ownership(mock_auth, mock_service):
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    mock_service.events().get().execute.return_value = {"extendedProperties": {"private": {}}}
    with pytest.raises(ValueError, match="not managed"):
        client.delete_event("synthetic-calendar", "synthetic-event")
    mock_service.events().delete.assert_not_called()


def test_update_refusal_is_not_reported_as_success(mock_auth, mock_service):
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    mock_service.events().get().execute.return_value = {}
    with pytest.raises(ValueError, match="not managed"):
        client.update_event(
            "synthetic-calendar", "synthetic-event", event=MagicMock(),
            source_uid="synthetic", mapping_name="synthetic",
        )
    mock_service.events().update.assert_not_called()


def test_naive_time_requires_timezone(mock_auth, monkeypatch):
    monkeypatch.delenv("CALUNA_DEFAULT_TIMEZONE", raising=False)
    client = GoogleCalendarClient(auth=mock_auth)
    event = CalunaEvent(
        uid="synthetic", start=datetime(2026, 1, 1, 10),
        end=datetime(2026, 1, 1, 11), is_all_day=False,
    )
    with pytest.raises(ValueError, match="timezone"):
        client._event_to_payload(event, "synthetic", "synthetic")
    monkeypatch.setenv("CALUNA_DEFAULT_TIMEZONE", "Europe/Paris")
    payload = client._event_to_payload(event, "synthetic", "synthetic")
    assert payload["start"]["timeZone"] == "Europe/Paris"


@pytest.mark.parametrize("status", [None, 404, 410, 401])
def test_delete_of_owned_event_and_race(mock_auth, mock_service, status):
    from googleapiclient.errors import HttpError
    from httplib2 import Response
    client = GoogleCalendarClient(auth=mock_auth)
    client.connect()
    mock_service.events().get().execute.return_value = {
        "extendedProperties": {"private": {"caluna_managed": "true"}}
    }
    if status:
        mock_service.events().delete().execute.side_effect = HttpError(Response({"status": status}), b'{}')
    if status == 401:
        with pytest.raises(HttpError):
            client.delete_event("synthetic-calendar", "synthetic-event")
    else:
        client.delete_event("synthetic-calendar", "synthetic-event")
    assert mock_service.events().delete.call_args.kwargs == {
        "calendarId": "synthetic-calendar", "eventId": "synthetic-event"
    }
