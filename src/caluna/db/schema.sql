-- Caluna Sync Database Schema v1

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS event_mappings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_calendar_id TEXT NOT NULL,
    source_uid TEXT NOT NULL,
    source_etag TEXT,
    source_recurrence_id TEXT,
    dest_calendar_id TEXT NOT NULL,
    dest_event_id TEXT NOT NULL,
    mapping_name TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    deleted_at TEXT,
    UNIQUE(source_calendar_id, source_uid, source_recurrence_id, mapping_name)
);

CREATE TABLE IF NOT EXISTS sync_state (
    source_calendar_id TEXT PRIMARY KEY,
    sync_token TEXT,
    ctag TEXT,
    last_full_sync_at TEXT,
    last_sync_at TEXT
);

CREATE TABLE IF NOT EXISTS managed_calendars (
    mapping_name TEXT PRIMARY KEY,
    google_calendar_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by_caluna BOOLEAN NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL DEFAULT (datetime('now')),
    cycle_id TEXT NOT NULL,
    mapping_name TEXT NOT NULL,
    source_uid TEXT NOT NULL,
    operation TEXT NOT NULL,
    detail TEXT,
    dry_run BOOLEAN NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_mappings_source
    ON event_mappings(source_calendar_id, source_uid);
CREATE INDEX IF NOT EXISTS idx_mappings_dest
    ON event_mappings(dest_calendar_id, dest_event_id);
CREATE INDEX IF NOT EXISTS idx_mappings_active
    ON event_mappings(deleted_at) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_sync_log_cycle
    ON sync_log(cycle_id);
