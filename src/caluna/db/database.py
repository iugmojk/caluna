"""Database interactions.

Provides the SyncDatabase class for tracking sync state, 
mappings, and managed calendars.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from caluna.db.migrations import init_db


class SyncDatabase:
    """Database for tracking sync state, mappings, and sync logs."""

    def __init__(self, db_path: Path | str) -> None:
        """Initialize the database connection.
        
        Args:
            db_path: Path to the SQLite database file.
        """
        self.db_path = str(db_path)
        # Using isolation_level=None enables autocommit mode, which means we MUST
        # use explicit `BEGIN` statements (via our context manager or conn) 
        # to handle transactions cleanly without sqlite3 standard library magic.
        # Alternatively, we can use default isolation and explicit `with conn:`.
        # We stick to the standard `with conn:` behavior here for simplicity,
        # but ensure foreign_keys and busy_timeout are set on connection.
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        
        # Configure connection for safety and concurrency
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.execute("PRAGMA journal_mode = WAL")
        
        # Ensure schema is up to date
        init_db(self.conn)

    def close(self) -> None:
        """Close the database connection."""
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Provide a transactional scope around a series of operations.
        
        Yields:
            The sqlite3 connection.
        """
        with self.conn:
            yield self.conn

    # --- Sync State ---

    def get_sync_state(self, source_calendar_id: str) -> sqlite3.Row | None:
        """Retrieve the sync state for a calendar."""
        cursor = self.conn.execute(
            "SELECT * FROM sync_state WHERE source_calendar_id = ?",
            (source_calendar_id,)
        )
        return cursor.fetchone()  # type: ignore[no-any-return]

    def update_sync_state(
        self, 
        source_calendar_id: str, 
        sync_token: str | None,
        ctag: str | None = None
    ) -> None:
        """Update or insert the sync state for a calendar.
        
        Should be called within a transaction!
        """
        self.conn.execute(
            """
            INSERT INTO sync_state (source_calendar_id, sync_token, ctag, last_sync_at)
            VALUES (?, ?, ?, datetime('now'))
            ON CONFLICT(source_calendar_id) DO UPDATE SET
                sync_token=excluded.sync_token,
                ctag=COALESCE(excluded.ctag, sync_state.ctag),
                last_sync_at=excluded.last_sync_at
            """,
            (source_calendar_id, sync_token, ctag)
        )

    # --- Event Mappings ---

    def get_event_mapping(
        self, 
        source_calendar_id: str, 
        source_uid: str,
        mapping_name: str,
        source_recurrence_id: str | None = None
    ) -> sqlite3.Row | None:
        """Find an existing mapping for a given source event and mapping configuration."""
        query = """
            SELECT * FROM event_mappings 
            WHERE source_calendar_id = ? 
              AND source_uid = ? 
              AND mapping_name = ?
        """
        params: list[Any] = [source_calendar_id, source_uid, mapping_name]
        
        if source_recurrence_id:
            query += " AND source_recurrence_id = ?"
            params.append(source_recurrence_id)
        else:
            query += " AND source_recurrence_id IS NULL"
            
        cursor = self.conn.execute(query, tuple(params))
        return cursor.fetchone()  # type: ignore[no-any-return]

    def get_mappings_by_uid(
        self,
        source_calendar_id: str,
        source_uid: str,
        mapping_name: str,
    ) -> list[sqlite3.Row]:
        """Find all active mappings for a given source event UID."""
        cursor = self.conn.execute(
            """
            SELECT * FROM event_mappings 
            WHERE source_calendar_id = ? 
              AND source_uid = ? 
              AND mapping_name = ?
              AND deleted_at IS NULL
            """,
            (source_calendar_id, source_uid, mapping_name)
        )
        return cursor.fetchall()  # type: ignore[no-any-return]

    def get_event_mapping_by_dest_id(
        self, 
        dest_calendar_id: str, 
        dest_event_id: str
    ) -> sqlite3.Row | None:
        """Find a mapping by its Google destination ID."""
        cursor = self.conn.execute(
            """
            SELECT * FROM event_mappings 
            WHERE dest_calendar_id = ? AND dest_event_id = ?
            """,
            (dest_calendar_id, dest_event_id)
        )
        return cursor.fetchone()  # type: ignore[no-any-return]

    def save_event_mapping(
        self,
        source_calendar_id: str,
        source_uid: str,
        dest_calendar_id: str,
        dest_event_id: str,
        mapping_name: str,
        content_hash: str,
        source_etag: str | None = None,
        source_recurrence_id: str | None = None,
    ) -> None:
        """Save a new or updated event mapping.
        
        Upserts based on the unique tuple (source_calendar_id, source_uid, source_recurrence_id, mapping_name).
        """
        # SQLite treats NULLs as distinct in UNIQUE constraints by default (unless specifically compiled/configured otherwise).
        # We need to coalesce the recurrence_id to an empty string if NULL for the upsert to work reliably,
        # but the schema definition uses `UNIQUE(...)`. Actually, we just insert. If it exists we might need 
        # a manual conflict resolution or rely on SQLite 3.24+ ON CONFLICT.
        # Since SQLite treats NULL != NULL in UNIQUE constraints, we should use a sentinel or handle it carefully.
        # For simplicity, if source_recurrence_id is NULL, we'll look it up and update, else insert.
        
        existing = self.get_event_mapping(
            source_calendar_id, source_uid, mapping_name, source_recurrence_id
        )
        
        if existing:
            self.conn.execute(
                """
                UPDATE event_mappings SET
                    source_etag = ?,
                    dest_calendar_id = ?,
                    dest_event_id = ?,
                    content_hash = ?,
                    synced_at = datetime('now'),
                    deleted_at = NULL
                WHERE id = ?
                """,
                (source_etag, dest_calendar_id, dest_event_id, content_hash, existing["id"])
            )
        else:
            self.conn.execute(
                """
                INSERT INTO event_mappings (
                    source_calendar_id, source_uid, source_etag, source_recurrence_id,
                    dest_calendar_id, dest_event_id, mapping_name, content_hash, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                """,
                (source_calendar_id, source_uid, source_etag, source_recurrence_id,
                 dest_calendar_id, dest_event_id, mapping_name, content_hash)
            )

    def mark_event_deleted(self, mapping_id: int) -> None:
        """Mark a mapping as deleted."""
        self.conn.execute(
            "UPDATE event_mappings SET deleted_at = datetime('now') WHERE id = ?",
            (mapping_id,)
        )

    # --- Managed Calendars ---

    def get_managed_calendar(self, mapping_name: str) -> sqlite3.Row | None:
        """Retrieve tracking info for a Google Calendar managed by Caluna."""
        cursor = self.conn.execute(
            "SELECT * FROM managed_calendars WHERE mapping_name = ?",
            (mapping_name,)
        )
        return cursor.fetchone()  # type: ignore[no-any-return]

    def save_managed_calendar(
        self, 
        mapping_name: str, 
        google_calendar_id: str, 
        display_name: str,
        created_by_caluna: bool = True
    ) -> None:
        """Save tracking info for a managed Google Calendar."""
        self.conn.execute(
            """
            INSERT INTO managed_calendars (mapping_name, google_calendar_id, display_name, created_at, created_by_caluna)
            VALUES (?, ?, ?, datetime('now'), ?)
            ON CONFLICT(mapping_name) DO UPDATE SET
                google_calendar_id=excluded.google_calendar_id,
                display_name=excluded.display_name
            """,
            (mapping_name, google_calendar_id, display_name, created_by_caluna)
        )

    # --- iCloud mirrors ---

    def get_mirror_items(self, target_calendar_id: str) -> dict[str, sqlite3.Row]:
        """Resources written to a mirror target, by resource name."""
        cursor = self.conn.execute(
            "SELECT * FROM icloud_mirror_items WHERE target_calendar_id = ?",
            (target_calendar_id,),
        )
        return {row["resource_name"]: row for row in cursor.fetchall()}

    def save_mirror_item(
        self, target_calendar_id: str, resource_name: str, content_hash: str, etag: str | None
    ) -> None:
        """Record what was written to a mirror target. Should be called within a transaction."""
        self.conn.execute(
            """
            INSERT INTO icloud_mirror_items
                (target_calendar_id, resource_name, content_hash, etag, synced_at)
            VALUES (?, ?, ?, ?, datetime('now'))
            ON CONFLICT(target_calendar_id, resource_name) DO UPDATE SET
                content_hash=excluded.content_hash,
                etag=excluded.etag,
                synced_at=excluded.synced_at
            """,
            (target_calendar_id, resource_name, content_hash, etag),
        )

    def delete_mirror_item(self, target_calendar_id: str, resource_name: str) -> None:
        """Forget a mirror resource. Should be called within a transaction."""
        self.conn.execute(
            "DELETE FROM icloud_mirror_items WHERE target_calendar_id = ? AND resource_name = ?",
            (target_calendar_id, resource_name),
        )

    # --- Sync Logs ---

    def purge_sync_log(self, keep_days: int = 180) -> int:
        """Drop audit rows that carry no information or are too old.

        SKIP rows are no longer written; the purge removes those left by
        earlier versions. Should be called within a transaction.
        """
        cursor = self.conn.execute(
            "DELETE FROM sync_log WHERE operation = 'skip' OR timestamp < datetime('now', ?)",
            (f"-{keep_days} days",),
        )
        return cursor.rowcount
    
    def log_sync(
        self,
        cycle_id: str,
        mapping_name: str,
        source_uid: str,
        operation: str,
        detail: str | None,
        dry_run: bool = False,
    ) -> None:
        """Log a sync operation."""
        self.conn.execute(
            """
            INSERT INTO sync_log (cycle_id, mapping_name, source_uid, operation, detail, dry_run)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (cycle_id, mapping_name, source_uid, operation, detail, dry_run)
        )
