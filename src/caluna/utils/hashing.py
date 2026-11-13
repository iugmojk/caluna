"""Hashing utilities for detecting event changes."""

import hashlib
import json
from typing import Any

from caluna.models.events import CalunaEvent


def hash_event_content(event: CalunaEvent) -> str:
    """Generate a deterministic SHA-256 content hash for an event.
    
    This is used to detect if an event's translated content has drifted
    from its source-of-truth representation, or if a source event update
    actually changes any fields that we map to the destination.
    """
    
    # Extract only the fields that are synced to the destination
    content: dict[str, Any] = {
        "summary": event.summary,
        "description": event.description,
        "location": event.location,
        "status": event.status,
        "is_all_day": event.is_all_day,
        "start": event.start.isoformat() if event.start else None,
        "end": event.end.isoformat() if event.end else None,
        "timezone": event.timezone,
        "color": event.color,
        "recurrence_rules": sorted(list(event.recurrence_rules)),
        "reminders": sorted([
            f"{r.method}:{r.minutes_before}" for r in event.reminders
        ]),
    }
    # Only overrides carry it; leaving it out otherwise keeps every existing
    # stored hash valid, so this field does not trigger a mass update.
    if event.original_start is not None:
        content["original_start"] = event.original_start.isoformat()

    # Serialize deterministically (sorted keys)
    serialized = json.dumps(content, sort_keys=True, ensure_ascii=False)
    
    # Hash it
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
