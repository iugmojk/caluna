"""Synchronization planner.

Compares source changes against the local state database to generate
a plan (a list of SyncActions) representing the necessary creations,
updates, and deletions on the destination.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Callable

from caluna.models.actions import ActionType, SyncAction

if TYPE_CHECKING:
    from caluna.config.models import MappingConfig
    from caluna.db.database import SyncDatabase
    from caluna.engine.transformer import EventTransformer
    from caluna.models.events import CalunaEvent
    from caluna.sources.base import SyncResult
    from caluna.utils.hashing import hash_event_content

logger = logging.getLogger(__name__)


class SyncPlanner:
    """Plans synchronization actions based on source changes and local state."""

    def __init__(
        self,
        db: SyncDatabase,
        transformer: EventTransformer,
        hash_fn: Callable[[CalunaEvent], str],
    ) -> None:
        self.db = db
        self.transformer = transformer
        self.hash_fn = hash_fn

    def plan(self, mapping: MappingConfig, sync_result: SyncResult) -> list[SyncAction]:
        """Generate a list of sync actions for a given mapping and sync result."""
        actions: list[SyncAction] = []
        
        # 1. Handle explicitly deleted source events
        for uid in sync_result.deleted_uids:
            # An event can have multiple recurrence_ids, we need to find all mappings for this uid
            mappings = self.db.get_mappings_by_uid(
                mapping.source_calendar, uid, mapping.name
            )
            for m in mappings:
                actions.append(
                    SyncAction(
                        action_type=ActionType.DELETE,
                        source_event=None,
                        mapping_name=mapping.name,
                        dest_event_id=m["dest_event_id"],
                        reason="Deleted in source",
                    )
                )

        # 2. Handle created or modified events. Series before their overrides:
        # an override is applied to an occurrence of the series, which must
        # exist first. When a series is (re)written, Google may reset its
        # occurrences, so its overrides are re-applied even if unchanged.
        rewritten_series: set[str] = set()
        ordered = sorted(sync_result.modified, key=lambda e: e.recurrence_id is not None)
        for event in ordered:
            # 2a. Filtering
            if not self._should_sync(event, mapping):
                # If it was in DB before, we should delete it now (it's filtered out)
                existing = self.db.get_event_mapping(
                    mapping.source_calendar, event.uid, mapping.name, event.recurrence_id
                )
                if existing:
                    actions.append(
                        SyncAction(
                            action_type=ActionType.DELETE,
                            source_event=None,
                            mapping_name=mapping.name,
                            dest_event_id=existing["dest_event_id"],
                            reason="Filtered out by mapping configuration",
                        )
                    )
                else:
                    actions.append(
                        SyncAction(
                            action_type=ActionType.SKIP,
                            source_event=event,
                            mapping_name=mapping.name,
                            reason="Filtered out by mapping configuration",
                        )
                    )
                continue

            # 2b. Transformation and hashing
            transformed_event = self.transformer.transform(event)
            new_hash = self.hash_fn(transformed_event)
            
            existing = self.db.get_event_mapping(
                mapping.source_calendar, event.uid, mapping.name, event.recurrence_id
            )
            
            if not existing:
                if not event.recurrence_id:
                    rewritten_series.add(event.uid)
                actions.append(
                    SyncAction(
                        action_type=ActionType.CREATE,
                        source_event=transformed_event,
                        mapping_name=mapping.name,
                        reason="New event in source",
                    )
                )
            else:
                series_rewritten = bool(event.recurrence_id) and event.uid in rewritten_series
                if existing["content_hash"] == new_hash and not series_rewritten:
                    actions.append(
                        SyncAction(
                            action_type=ActionType.SKIP,
                            source_event=transformed_event,
                            mapping_name=mapping.name,
                            dest_event_id=existing["dest_event_id"],
                            reason="No changes detected after transformation",
                        )
                    )
                else:
                    if not event.recurrence_id:
                        rewritten_series.add(event.uid)
                    actions.append(
                        SyncAction(
                            action_type=ActionType.UPDATE,
                            source_event=transformed_event,
                            mapping_name=mapping.name,
                            dest_event_id=existing["dest_event_id"],
                            reason="Content changed",
                        )
                    )
                    
        return actions

    def _should_sync(self, event: CalunaEvent, mapping: MappingConfig) -> bool:
        """Evaluate mapping filters."""
        if not mapping.filters:
            return True
            
        summary = event.summary or ""
            
        if mapping.filters.title_contains:
            if mapping.filters.title_contains not in summary:
                return False
                
        if mapping.filters.title_not_contains:
            if mapping.filters.title_not_contains in summary:
                return False
                
        if mapping.filters.title_regex:
            if not re.search(mapping.filters.title_regex, summary):
                return False
                
        return True
