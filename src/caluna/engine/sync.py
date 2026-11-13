"""Core synchronization engine.

Coordinates the source, destination, planner, and reconciler to execute
a full sync cycle for all configured calendar mappings.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from caluna.config.defaults import SOURCE_OUTAGE_GRACE_SECONDS
from caluna.engine.planner import SyncPlanner
from caluna.engine.reconciler import Reconciler
from caluna.engine.transformer import EventTransformer
from caluna.models.actions import ActionType
from caluna.sources.base import SourceUnavailableError
from caluna.utils.errors import safe_error
from caluna.utils.hashing import hash_event_content

if TYPE_CHECKING:
    from caluna.config.models import CalunaConfig, MappingConfig
    from caluna.db.database import SyncDatabase
    from caluna.destinations.base import CalendarDestination
    from caluna.sources.base import CalendarSource

logger = logging.getLogger(__name__)


class SyncEngine:
    """Coordinates the synchronization process."""

    def __init__(
        self,
        config: CalunaConfig,
        db: SyncDatabase,
        source: CalendarSource,
        destination: CalendarDestination,
    ) -> None:
        self.config = config
        self.db = db
        self.source = source
        self.destination = destination

    def sync_all(self, dry_run: bool = False) -> None:
        """Run a full synchronization cycle for all mappings."""
        logger.info(f"Starting sync cycle for {len(self.config.mappings)} mappings.")
        
        # Connect to services once per cycle
        self.source.connect()
        self.destination.connect()
        
        if not dry_run:
            with self.db.transaction():
                self.db.purge_sync_log()

        failed_mappings = 0
        for mapping in self.config.mappings:
            try:
                self.sync_mapping(mapping, dry_run)
            except SourceUnavailableError:
                if not self._within_outage_grace(mapping.source_calendar):
                    failed_mappings += 1
            except Exception:
                failed_mappings += 1

        if failed_mappings:
            raise RuntimeError(f"Sync failed for {failed_mappings} mapping(s).")
        logger.info("Sync cycle completed.")

    def sync_mapping(self, mapping: MappingConfig, dry_run: bool = False) -> None:
        """Run synchronization for a single mapping."""
        cycle_id = str(uuid.uuid4())
        logger.info(f"Syncing mapping [Cycle {cycle_id[:8]}]")
        
        try:
            # 1. Retrieve sync state
            sync_state = self.db.get_sync_state(mapping.source_calendar)
            sync_token = sync_state["sync_token"] if sync_state else None
            
            # 2. Fetch changes from source
            logger.debug("Fetching incremental source changes.")
            sync_result = self.source.get_changes(
                calendar_id=mapping.source_calendar, 
                sync_token=sync_token
            )
            
            logger.info(
                f"Source changes: {len(sync_result.modified)} modified, "
                f"{len(sync_result.deleted_uids)} deleted"
            )
            
            # 3. Destination calendar resolution
            dest_cal_id = mapping.destination.calendar_id
            
            if not dest_cal_id:
                # Check if we already created it and stored it in the DB
                managed_cal = self.db.get_managed_calendar(mapping.name)
                if managed_cal:
                    dest_cal_id = managed_cal["google_calendar_id"]
                else:
                    display_name = mapping.destination.display_name
                    if not display_name:
                        raise ValueError(f"Mapping '{mapping.name}' must specify destination calendar_id or display_name.")
                    
                    # Search Google Calendar for an existing calendar with this name
                    existing_cals = self.destination.list_calendars()
                    found_cals = [c for c in existing_cals if c.display_name == display_name]
                    
                    if found_cals:
                        dest_cal_id = found_cals[0].calendar_id
                        logger.info("Found existing destination calendar.")
                        if not dry_run:
                            with self.db.transaction():
                                self.db.save_managed_calendar(mapping.name, dest_cal_id, display_name, created_by_caluna=False)
                    else:
                        if dry_run:
                            logger.info("Would create destination calendar (skipped in dry-run).")
                            dest_cal_id = "dry-run-calendar-id"
                        else:
                            logger.info("Creating destination calendar...")
                            dest_cal_id = self.destination.create_calendar(display_name, color=mapping.destination.color)
                            with self.db.transaction():
                                self.db.save_managed_calendar(mapping.name, dest_cal_id, display_name, created_by_caluna=True)

            # 4. Planning
            transformer = EventTransformer(mapping.rules)
            planner = SyncPlanner(self.db, transformer, hash_event_content)
            actions = planner.plan(mapping, sync_result)
            
            # 5. Reconciliation
            error_count = 0
            skipped = sum(1 for a in actions if a.action_type == ActionType.SKIP)
            if len(actions) > skipped:
                logger.info(f"Executing {len(actions) - skipped} actions ({skipped} unchanged).")
                reconciler = Reconciler(self.db, self.destination, hash_event_content, cycle_id)
                error_count = reconciler.reconcile(actions, dest_cal_id, mapping.source_calendar, dry_run)
            else:
                logger.info(f"No actions required ({skipped} unchanged).")

            # Keep the old token on any failure, but retain committed successes.
            if error_count:
                raise RuntimeError(
                    f"Reconciliation failed for {error_count} action(s); sync token not advanced."
                )
            if not dry_run:
                with self.db.transaction():
                    self.db.update_sync_state(
                        source_calendar_id=mapping.source_calendar,
                        sync_token=sync_result.new_sync_token,
                    )
                logger.debug("Sync token updated.")

        except SourceUnavailableError as e:
            logger.warning("Source temporarily unavailable: %s", safe_error(e))
            raise
        except Exception as e:
            logger.error("Failed to sync mapping: %s", safe_error(e))
            raise

    def _within_outage_grace(self, source_calendar_id: str) -> bool:
        """Whether a transient source outage is still too short to report.

        A calendar that has never synced has no grace: its first failure is real.
        """
        state = self.db.get_sync_state(source_calendar_id)
        last = state["last_sync_at"] if state else None
        if not last:
            logger.error("Source unavailable and never synced; reporting failure.")
            return False
        age = datetime.now(UTC) - datetime.fromisoformat(last).replace(tzinfo=UTC)
        hours = age.total_seconds() / 3600
        if age.total_seconds() < SOURCE_OUTAGE_GRACE_SECONDS:
            logger.warning(f"Last successful sync {hours:.1f} h ago; retrying next cycle.")
            return True
        logger.error(f"Source unavailable for {hours:.1f} h; reporting failure.")
        return False
