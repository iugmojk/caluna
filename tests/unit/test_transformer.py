"""Unit tests for the event transformer."""

from datetime import datetime
import pytest

from caluna.config.models import MappingRules
from caluna.engine.transformer import EventTransformer
from caluna.models.events import CalunaEvent, Reminder


@pytest.fixture
def base_event() -> CalunaEvent:
    return CalunaEvent(
        uid="123",
        start=datetime(2025, 1, 1, 10, 0),
        end=datetime(2025, 1, 1, 11, 0),
        is_all_day=False,
        summary="Secret Meeting",
        description="Here are the secret notes",
        location="Area 51",
        color="red",
        reminders=(Reminder(method="popup", minutes_before=15),),
    )


def test_transformer_copy(base_event: CalunaEvent):
    rules = MappingRules(
        title="copy", description="copy", location="copy", reminders="copy", color="copy"
    )
    transformer = EventTransformer(rules)
    result = transformer.transform(base_event)
    
    assert result.summary == "Secret Meeting"
    assert result.description == "Here are the secret notes"
    assert result.location == "Area 51"
    assert result.color == "red"
    assert len(result.reminders) == 1


def test_transformer_remove(base_event: CalunaEvent):
    rules = MappingRules(
        title="remove", description="remove", location="remove", reminders="remove", color="remove"
    )
    transformer = EventTransformer(rules)
    result = transformer.transform(base_event)
    
    assert result.summary is None
    assert result.description is None
    assert result.location is None
    assert result.color is None
    assert len(result.reminders) == 0


def test_transformer_replace_and_prefix(base_event: CalunaEvent):
    rules = MappingRules(
        title="replace:Busy",
    )
    transformer = EventTransformer(rules)
    result = transformer.transform(base_event)
    
    assert result.summary == "Busy"
    
    rules_prefix = MappingRules(
        title="prefix:[iCloud] ",
    )
    transformer_prefix = EventTransformer(rules_prefix)
    result_prefix = transformer_prefix.transform(base_event)
    
    assert result_prefix.summary == "[iCloud] Secret Meeting"
