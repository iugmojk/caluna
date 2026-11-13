"""Event transformation engine.

Applies configuration rules (MappingRules) to CalunaEvent objects,
enforcing privacy and formatting policies before synchronization.
"""

from __future__ import annotations

import dataclasses
import logging

from caluna.config.models import MappingRules
from caluna.models.events import CalunaEvent

logger = logging.getLogger(__name__)


class EventTransformer:
    """Transforms events according to mapping rules."""

    def __init__(self, rules: MappingRules) -> None:
        """Initialize the transformer with specific mapping rules."""
        self.rules = rules

    def transform(self, event: CalunaEvent) -> CalunaEvent:
        """Apply rules to create a new, transformed event."""
        # 1. Summary (Title)
        new_summary = self._transform_text(event.summary, self.rules.title)
        
        # 2. Description (Notes)
        # MappingRules has both 'description' and 'notes' but they refer to the same conceptual field.
        # We will check 'description', but fallback to 'notes' behavior if specified for backwards compatibility.
        rule_desc = self.rules.description if self.rules.description != "copy" else self.rules.notes
        new_description = self._transform_text(event.description, rule_desc)
        
        # 3. Location
        new_location = self._transform_text(event.location, self.rules.location)
        
        # 4. Reminders
        new_reminders = event.reminders
        if self.rules.reminders == "remove":
            new_reminders = ()
            
        # 5. Color
        new_color = event.color
        if self.rules.color == "remove":
            new_color = None

        return dataclasses.replace(
            event,
            summary=new_summary,
            description=new_description,
            location=new_location,
            reminders=new_reminders,
            color=new_color,
        )

    def _transform_text(self, text: str | None, rule: str) -> str | None:
        """Transform a text field according to a specific rule."""
        if rule == "copy":
            return text
        elif rule == "remove":
            return None
        elif rule.startswith("replace:"):
            return rule.split(":", 1)[1]
        elif rule.startswith("prefix:"):
            prefix = rule.split(":", 1)[1]
            return f"{prefix}{text}" if text else prefix
        else:
            logger.warning("Unknown transformation rule; falling back to copy.")
            return text
