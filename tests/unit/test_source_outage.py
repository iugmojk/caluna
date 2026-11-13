"""A transiently unavailable source is retried silently within a grace period."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from caluna.config.defaults import SOURCE_OUTAGE_GRACE_SECONDS
from caluna.config.models import (
    CalunaConfig,
    GoogleConfig,
    ICloudConfig,
    MappingConfig,
    MappingDestination,
)
from caluna.db.database import SyncDatabase
from caluna.engine.sync import SyncEngine
from caluna.sources.base import SourceUnavailableError, SyncResult
from caluna.sources.icloud import ICloudCalDAVClient


def engine_for(tmp_path, side_effect):
    mapping = MappingConfig(
        name="feed", source_calendar="source-feed",
        destination=MappingDestination(calendar_id="destination-feed"),
    )
    config = CalunaConfig(icloud=ICloudConfig(username="synthetic"), google=GoogleConfig(),
                          mappings=[mapping])
    source = MagicMock()
    source.get_changes.side_effect = side_effect
    return SyncEngine(config, SyncDatabase(tmp_path / "s.db"), source, MagicMock()), mapping


def set_last_sync(engine, mapping, age):
    with engine.db.transaction():
        engine.db.update_sync_state(mapping.source_calendar, "old-token")
        stamp = (datetime.now(UTC) - age).strftime("%Y-%m-%d %H:%M:%S")
        engine.db.conn.execute(
            "UPDATE sync_state SET last_sync_at = ? WHERE source_calendar_id = ?",
            (stamp, mapping.source_calendar),
        )


def test_short_outage_is_not_a_failure_and_keeps_state(tmp_path):
    engine, mapping = engine_for(tmp_path, SourceUnavailableError("feed down"))
    set_last_sync(engine, mapping, timedelta(minutes=10))

    engine.sync_all()  # does not raise: no alert for a feed hiccup

    assert engine.db.get_sync_state(mapping.source_calendar)["sync_token"] == "old-token"
    engine.db.close()


def test_long_outage_is_reported(tmp_path):
    engine, mapping = engine_for(tmp_path, SourceUnavailableError("feed down"))
    set_last_sync(engine, mapping, timedelta(seconds=SOURCE_OUTAGE_GRACE_SECONDS + 60))

    with pytest.raises(RuntimeError, match="1 mapping"):
        engine.sync_all()
    engine.db.close()


def test_outage_of_never_synced_source_is_reported(tmp_path):
    engine, _ = engine_for(tmp_path, SourceUnavailableError("feed down"))
    with pytest.raises(RuntimeError, match="1 mapping"):
        engine.sync_all()
    engine.db.close()


def test_other_errors_are_still_failures_even_right_after_a_success(tmp_path):
    engine, mapping = engine_for(tmp_path, RuntimeError("something else"))
    set_last_sync(engine, mapping, timedelta(minutes=1))
    with pytest.raises(RuntimeError, match="1 mapping"):
        engine.sync_all()
    engine.db.close()


def test_recovery_after_outage_advances_token(tmp_path):
    ok = SyncResult(modified=[], deleted_uids=[], new_sync_token="new-token")
    engine, mapping = engine_for(tmp_path, [SourceUnavailableError("down"), ok])
    set_last_sync(engine, mapping, timedelta(minutes=5))
    engine.sync_all()
    engine.sync_all()
    assert engine.db.get_sync_state(mapping.source_calendar)["sync_token"] == "new-token"
    engine.db.close()


def test_unreachable_subscription_feed_is_transient(monkeypatch):
    client = ICloudCalDAVClient(MagicMock())
    client._subscriptions = {"feed": "https://feed.invalid/calendar.ics"}
    client._subscriptions_loaded = True

    def unreachable(*args, **kwargs):
        raise OSError("synthetic network failure")

    monkeypatch.setattr("caluna.sources.icloud.urlopen", unreachable)
    with pytest.raises(SourceUnavailableError):
        client.get_changes("feed", None)


