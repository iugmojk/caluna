"""Unit tests for the SQLite database layer."""

import sqlite3
from pathlib import Path
import pytest

from caluna.db.database import SyncDatabase


@pytest.fixture
def db(tmp_path: Path):
    """Provide a temporary database instance."""
    db_file = tmp_path / "test.db"
    database = SyncDatabase(db_file)
    yield database
    database.close()


def test_schema_initialized(db: SyncDatabase):
    """Test that migrations applied and schema is version 2."""
    version = db.conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == 2


def test_sync_state_upsert(db: SyncDatabase):
    """Test inserting and updating sync state."""
    # Insert
    with db.transaction():
        db.update_sync_state("cal1", "token_a", "ctag_1")
    
    state = db.get_sync_state("cal1")
    assert state is not None
    assert state["sync_token"] == "token_a"
    assert state["ctag"] == "ctag_1"
    
    # Update
    with db.transaction():
        db.update_sync_state("cal1", "token_b", "ctag_2")
        
    state2 = db.get_sync_state("cal1")
    assert state2["sync_token"] == "token_b"
    assert state2["ctag"] == "ctag_2"


def test_event_mapping_upsert(db: SyncDatabase):
    """Test saving and retrieving event mappings."""
    # New mapping without recurrence
    with db.transaction():
        db.save_event_mapping(
            source_calendar_id="cal1",
            source_uid="uid1",
            dest_calendar_id="gcal1",
            dest_event_id="gevent1",
            mapping_name="work",
            content_hash="hash1",
            source_etag="etag1"
        )
        
    mapping = db.get_event_mapping("cal1", "uid1", "work")
    assert mapping is not None
    assert mapping["dest_event_id"] == "gevent1"
    assert mapping["content_hash"] == "hash1"
    
    # Update mapping
    with db.transaction():
        db.save_event_mapping(
            source_calendar_id="cal1",
            source_uid="uid1",
            dest_calendar_id="gcal1",
            dest_event_id="gevent1",
            mapping_name="work",
            content_hash="hash2",  # Changed
            source_etag="etag2"    # Changed
        )
        
    mapping2 = db.get_event_mapping("cal1", "uid1", "work")
    assert mapping2["content_hash"] == "hash2"
    assert mapping2["source_etag"] == "etag2"
    
    # Delete mapping
    with db.transaction():
        db.mark_event_deleted(mapping2["id"])
        
    # The record should still exist, but with deleted_at set
    mapping3 = db.get_event_mapping("cal1", "uid1", "work")
    assert mapping3["deleted_at"] is not None


def test_managed_calendar(db: SyncDatabase):
    """Test managed calendars."""
    with db.transaction():
        db.save_managed_calendar("work", "gcal1", "Work Calendar")
        
    cal = db.get_managed_calendar("work")
    assert cal is not None
    assert cal["google_calendar_id"] == "gcal1"
    assert cal["display_name"] == "Work Calendar"
    assert cal["created_by_caluna"] == 1
