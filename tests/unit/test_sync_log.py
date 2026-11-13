"""The audit log keeps real changes only, and stays bounded."""

from unittest.mock import MagicMock

from caluna.db.database import SyncDatabase
from caluna.engine.reconciler import Reconciler
from caluna.models.actions import ActionType, SyncAction
from caluna.utils.hashing import hash_event_content
from tests.factories import make_event


def rows(db):
    return db.conn.execute("SELECT operation FROM sync_log ORDER BY id").fetchall()


def test_skip_actions_are_neither_executed_nor_logged(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    destination = MagicMock()
    destination.create_event.return_value = "remote-1"
    actions = [
        SyncAction(action_type=ActionType.SKIP, source_event=make_event(uid="same"),
                   mapping_name="m", reason="unchanged"),
        SyncAction(action_type=ActionType.CREATE, source_event=make_event(uid="new"),
                   mapping_name="m", reason="new"),
    ]

    errors = Reconciler(db, destination, hash_event_content, "cycle").reconcile(
        actions, "cal", "src"
    )

    assert errors == 0
    assert [r["operation"] for r in rows(db)] == ["create"]
    destination.create_event.assert_called_once()
    db.close()


def test_purge_removes_skip_rows_and_old_rows_only(tmp_path):
    db = SyncDatabase(tmp_path / "s.db")
    with db.transaction():
        for operation in ("skip", "create", "update"):
            db.log_sync("c", "m", "u", operation, None)
        db.conn.execute(
            "INSERT INTO sync_log (timestamp, cycle_id, mapping_name, source_uid, operation)"
            " VALUES (datetime('now', '-200 days'), 'c', 'm', 'u', 'delete')"
        )
    with db.transaction():
        removed = db.purge_sync_log(keep_days=180)

    assert removed == 2
    assert [r["operation"] for r in rows(db)] == ["create", "update"]
    db.close()
