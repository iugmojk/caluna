"""Unit/Integration tests for SyncEngine."""

from unittest.mock import MagicMock
import pytest

from caluna.engine.sync import SyncEngine
from caluna.models.events import CalunaEvent
from caluna.config.models import CalunaConfig, MappingConfig, MappingDestination, ICloudConfig, GoogleConfig
from caluna.sources.base import SyncResult
from caluna.models.actions import SyncAction, ActionType


@pytest.fixture
def mock_db():
    db = MagicMock()
    db.get_sync_state.return_value = None
    db.get_event_mapping.return_value = None
    db.transaction.return_value.__enter__.return_value = None
    return db

@pytest.fixture
def mock_source():
    source = MagicMock()
    # Return one modified event and no deleted events
    from datetime import datetime
    event = CalunaEvent(
        uid="uid1",
        start=datetime(2025, 1, 1, 10, 0),
        end=datetime(2025, 1, 1, 11, 0),
        is_all_day=False,
        summary="New Meeting",
        etag="etag1",
    )
    
    sync_result = SyncResult(modified=[event], deleted_uids=[], new_sync_token="token2")
    source.get_changes.return_value = sync_result
    return source

@pytest.fixture
def mock_destination():
    dest = MagicMock()
    dest.create_event.return_value = "google_id_1"
    return dest

@pytest.fixture
def config():
    mapping = MappingConfig(
        name="test_map",
        source_calendar="icloud_cal_1",
        destination=MappingDestination(calendar_id="google_cal_1")
    )
    return CalunaConfig(
        icloud=ICloudConfig(username="test"),
        google=GoogleConfig(),
        mappings=[mapping]
    )


def test_sync_engine_full_flow(config, mock_db, mock_source, mock_destination):
    engine = SyncEngine(
        config=config,
        db=mock_db,
        source=mock_source,
        destination=mock_destination
    )
    
    # Run sync (dry_run=False)
    engine.sync_all(dry_run=False)
    
    # Verify source was called
    mock_source.connect.assert_called_once()
    mock_source.get_changes.assert_called_once_with(
        calendar_id="icloud_cal_1", sync_token=None
    )
    
    # Verify destination was called to create the event
    mock_destination.connect.assert_called_once()
    mock_destination.create_event.assert_called_once()
    
    # Verify DB was updated
    mock_db.save_event_mapping.assert_called_once()
    mock_db.update_sync_state.assert_called_once_with(
        source_calendar_id="icloud_cal_1",
        sync_token="token2"
    )
