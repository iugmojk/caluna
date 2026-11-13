"""
Configuration loader.
"""

import tomllib
from pathlib import Path
from caluna.config.models import (
    CalunaConfig, GoogleImportConfig, ICloudConfig, ICloudMirrorConfig, GoogleConfig,
    MappingConfig, MappingDestination, MappingRules, MappingFilters
)

def load_config(path: str | Path) -> CalunaConfig:
    """Load configuration from a TOML file."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
        
    icloud_data = dict(data.get("icloud", {}))
    mirrors = [ICloudMirrorConfig(**m) for m in icloud_data.pop("mirrors", [])]
    from_google = [GoogleImportConfig(**g) for g in icloud_data.pop("from_google", [])]
    icloud = ICloudConfig(**icloud_data, mirrors=mirrors, from_google=from_google)
    google = GoogleConfig(**data.get("google", {}))
    
    mappings = []
    for m in data.get("mappings", []):
        dest = MappingDestination(**m.get("destination", {}))
        rules = MappingRules(**m.get("rules", {}))
        filters_data = m.get("filters")
        filters = MappingFilters(**filters_data) if filters_data else None
        
        mappings.append(MappingConfig(
            name=m["name"],
            source_calendar=m["source_calendar"],
            destination=dest,
            rules=rules,
            filters=filters
        ))
        
    _check_copy_targets(icloud, mappings)
    return CalunaConfig(
        icloud=icloud,
        google=google,
        mappings=mappings,
        sync_interval_seconds=data.get("caluna", {}).get("sync_interval_seconds", 300),
        log_level=data.get("caluna", {}).get("log_level", "info")
    )


def _check_copy_targets(icloud: ICloudConfig, mappings: list[MappingConfig]) -> None:
    """Refuse configurations where two copies, or a copy and a sync, meet.

    A copy deletes from its target every Caluna resource it did not produce,
    so two copies sharing a target would empty each other; and a copy target
    sent to Google would bring Google's events back to Google.
    """
    targets = [m.target for m in icloud.mirrors] + [g.target for g in icloud.from_google]
    if len(targets) != len(set(targets)):
        raise ValueError("Each iCloud copy needs its own target calendar.")
    sources = {m.source for m in icloud.mirrors} | {m.source_calendar for m in mappings}
    if sources & set(targets):
        raise ValueError("An iCloud copy target cannot also be a source.")
