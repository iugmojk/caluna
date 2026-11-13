"""Database migrations and initialization.

Uses PRAGMA user_version to track schema changes.
"""

from __future__ import annotations

import importlib.resources
import sqlite3
from typing import Callable

from caluna.config.defaults import SCHEMA_VERSION

MigrationFunction = Callable[[sqlite3.Connection], None]


def apply_v1(conn: sqlite3.Connection) -> None:
    """Apply the initial v1 schema from schema.sql."""
    # Load schema.sql from the package
    schema_sql = (
        importlib.resources.files("caluna.db")
        .joinpath("schema.sql")
        .read_text(encoding="utf-8")
    )
    conn.executescript(schema_sql)


def apply_v2(conn: sqlite3.Connection) -> None:
    """Track the resources written by the iCloud-to-iCloud mirrors."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS icloud_mirror_items (
            target_calendar_id TEXT NOT NULL,
            resource_name TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            etag TEXT,
            synced_at TEXT NOT NULL,
            PRIMARY KEY (target_calendar_id, resource_name)
        )
        """
    )


# Ordered list of migrations. Index 0 corresponds to v1.
MIGRATIONS: list[MigrationFunction] = [
    apply_v1,
    apply_v2,
]


def init_db(conn: sqlite3.Connection) -> None:
    """Initialize the database and apply any pending migrations.

    Uses an explicit transaction for migrations.
    """
    # WAL mode and other PRAGMAs are set at the connection level,
    # but we ensure they are applied here as well just in case.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    
    current_version = conn.execute("PRAGMA user_version").fetchone()[0]

    if current_version == SCHEMA_VERSION:
        return  # Up to date

    if current_version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database version ({current_version}) is newer than "
            f"application version ({SCHEMA_VERSION})."
        )

    # Apply pending migrations
    with conn:  # Transactional rollback on failure
        for version in range(current_version, SCHEMA_VERSION):
            migration_func = MIGRATIONS[version]
            migration_func(conn)
            
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
