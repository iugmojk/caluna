"""Regression tests using temporary databases and synthetic remote events."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from caluna.config.models import (
    CalunaConfig,
    GoogleConfig,
    ICloudConfig,
    MappingConfig,
    MappingDestination,
)
from caluna.db.database import SyncDatabase
from caluna.engine.sync import SyncEngine
from caluna.models.events import CalunaEvent
from caluna.sources.base import SyncResult


def make_mapping(name="synthetic"):
    return MappingConfig(
        name=name, source_calendar="source-" + name,
        destination=MappingDestination(calendar_id="destination-" + name),
    )


def make_event(uid):
    return CalunaEvent(
        uid=uid, start=datetime(2026, 1, 1, 10, tzinfo=timezone.utc),
        end=datetime(2026, 1, 1, 11, tzinfo=timezone.utc), is_all_day=False,
    )


def make_engine(path, mappings, results):
    db = SyncDatabase(path)
    config = CalunaConfig(
        icloud=ICloudConfig(username="synthetic"), google=GoogleConfig(), mappings=mappings,
    )
    source = MagicMock()
    source.get_changes.side_effect = results
    destination = MagicMock()
    return SyncEngine(config, db, source, destination), destination


def test_partial_failure_commits_success_and_retries_only_missing_event(tmp_path):
    path = tmp_path / "synthetic.db"
    mapping = make_mapping()
    result = SyncResult(
        modified=[make_event("first"), make_event("second")],
        deleted_uids=[], new_sync_token="next-token",
    )
    engine, destination = make_engine(path, [mapping], [result])
    with engine.db.transaction():
        engine.db.update_sync_state(mapping.source_calendar, "old-token")
    destination.create_event.side_effect = ["remote-first", RuntimeError("simulated failure")]
    with pytest.raises(RuntimeError, match="1 mapping"):
        engine.sync_all()
    engine.db.close()

    retry, destination = make_engine(path, [mapping], [result])
    assert retry.db.get_sync_state(mapping.source_calendar)["sync_token"] == "old-token"
    assert retry.db.get_event_mapping(mapping.source_calendar, "first", mapping.name)
    assert retry.db.get_event_mapping(mapping.source_calendar, "second", mapping.name) is None
    destination.create_event.return_value = "remote-second"
    retry.sync_all()
    destination.create_event.assert_called_once()
    assert destination.create_event.call_args.kwargs["event"].uid == "second"
    retry.db.close()

    persisted = SyncDatabase(path)
    assert persisted.get_sync_state(mapping.source_calendar)["sync_token"] == "next-token"
    assert persisted.get_event_mapping(mapping.source_calendar, "second", mapping.name)
    persisted.close()


def test_failed_mapping_does_not_prevent_other_mapping(tmp_path):
    mappings = [make_mapping("first"), make_mapping("second")]
    result = SyncResult(modified=[], deleted_uids=[], new_sync_token="new-token")
    engine, _ = make_engine(tmp_path / "synthetic.db", mappings, [RuntimeError("failure"), result])
    with pytest.raises(RuntimeError, match="1 mapping"):
        engine.sync_all()
    assert engine.source.get_changes.call_count == 2
    assert engine.db.get_sync_state(mappings[0].source_calendar) is None
    assert engine.db.get_sync_state(mappings[1].source_calendar)["sync_token"] == "new-token"
    engine.db.close()


def test_dry_run_does_not_mutate_remote_or_advance_token(tmp_path):
    mapping = make_mapping()
    result = SyncResult(modified=[make_event("first")], deleted_uids=[], new_sync_token="next")
    engine, destination = make_engine(tmp_path / "synthetic.db", [mapping], [result])
    engine.sync_all(dry_run=True)
    destination.create_event.assert_not_called()
    destination.update_event.assert_not_called()
    destination.delete_event.assert_not_called()
    assert engine.db.get_sync_state(mapping.source_calendar) is None
    assert engine.db.get_event_mapping(mapping.source_calendar, "first", mapping.name) is None
    engine.db.close()
