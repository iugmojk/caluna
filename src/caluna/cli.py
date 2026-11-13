"""Command-line interface for Caluna.

Provides the main CLI entry point and all subcommands for
synchronization, calendar management, credential setup,
configuration validation, and status reporting.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import click

from caluna import __version__
from caluna.auth.google_auth import GoogleAuth
from caluna.auth.icloud_auth import ICloudAuth
from caluna.config.loader import load_config
from caluna.db.database import SyncDatabase
from caluna.destinations.google import GoogleCalendarClient
from caluna.engine.mirror import ICloudMirror
from caluna.engine.sync import SyncEngine
from caluna.logging.setup import setup_logging
from caluna.sources.icloud import ICloudCalDAVClient
from caluna.utils.errors import safe_error


@click.group()
@click.version_option(version=__version__, prog_name="caluna")
def main() -> None:
    """Caluna -- Calendar synchronization bridge.

    Copies selected Apple iCloud calendars to Google Calendar.
    """


@main.command()
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Simulate sync without making any changes.",
)
@click.option(
    "--config",
    "config_path",
    type=click.Path(exists=True),
    default=None,
    help="Path to configuration file (default: %LOCALAPPDATA%\\Caluna\\config.toml).",
)
def sync(*, dry_run: bool, config_path: str | None) -> None:
    """Run a synchronization cycle."""
    # This is a basic implementation for MVP
    setup_logging(level="INFO")
    
    # Resolve config path
    if config_path:
        cfg_path = Path(config_path)
    else:
        local_cfg = Path("config.toml")
        if local_cfg.exists():
            cfg_path = local_cfg
        else:
            cfg_path = Path(os.environ.get("LOCALAPPDATA", "")) / "Caluna" / "config.toml"
        
    if not cfg_path.exists():
        click.secho(f"Configuration file not found: {cfg_path}", fg="red")
        sys.exit(1)
        
    config = load_config(cfg_path)
    db_path = cfg_path.parent / "caluna.db"
    
    db = SyncDatabase(db_path)
    
    icloud_auth = ICloudAuth(config.icloud)
    source = ICloudCalDAVClient(icloud_auth)
    
    google_auth = GoogleAuth(config.google)
    destination = GoogleCalendarClient(google_auth)
    
    engine = SyncEngine(config, db, source, destination)
    
    try:
        engine.sync_all(dry_run=dry_run)
    except Exception as e:
        click.secho(f"Sync failed: {safe_error(e)}", fg="red")
        sys.exit(1)
    finally:
        db.close()


@main.command("sync-all")
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Simulate sync without making any changes.",
)
@click.option(
    "--config",
    "config_path",
    type=click.Path(exists=True),
    default=None,
    help="Path to configuration file (default: %LOCALAPPDATA%\\Caluna\\config.toml).",
)
def sync_all_cmd(*, dry_run: bool, config_path: str | None) -> None:
    """Dynamically sync all iCloud calendars to Google."""
    setup_logging(level="INFO")
    
    if config_path:
        cfg_path = Path(config_path)
    else:
        local_cfg = Path("config.toml")
        if local_cfg.exists():
            cfg_path = local_cfg
        else:
            cfg_path = Path(os.environ.get("LOCALAPPDATA", "")) / "Caluna" / "config.toml"
        
    if not cfg_path.exists():
        click.secho(f"Configuration file not found: {cfg_path}", fg="red")
        sys.exit(1)
        
    config = load_config(cfg_path)
    db_path = cfg_path.parent / "caluna.db"
    
    db = SyncDatabase(db_path)
    
    icloud_auth = ICloudAuth(config.icloud)
    source = ICloudCalDAVClient(icloud_auth)
    
    google_auth = GoogleAuth(config.google)
    destination = GoogleCalendarClient(google_auth)
    
    # Dynamically fetch calendars and build mappings
    try:
        source.connect()
        calendars = source.list_calendars()
        # A mirror target only holds a copy of a subscription that is already
        # sent to Google on its own; sending it too would duplicate every event.
        # A Google import target holds Google's own events: sending it back
        # would duplicate them in Google, and loop.
        copy_targets = config.icloud.copy_targets
        calendars = [c for c in calendars if c.display_name not in copy_targets]
        dynamic_mappings = []
        for cal in calendars:
            from caluna.config.models import MappingConfig, MappingDestination, MappingRules
            
            mapping_name = f"auto_{cal.calendar_id}"
            display_name = f"Caluna - {cal.display_name}"
            
            mapping = MappingConfig(
                name=mapping_name,
                source_calendar=cal.calendar_id,
                destination=MappingDestination(
                    display_name=display_name,
                    color=cal.color
                ),
                rules=MappingRules()
            )
            dynamic_mappings.append(mapping)
            
        config.mappings = dynamic_mappings
        click.secho(f"Found {len(calendars)} iCloud calendars. Starting sync...", fg="green")
        
        engine = SyncEngine(config, db, source, destination)
        sync_error: Exception | None = None
        try:
            engine.sync_all(dry_run=dry_run)
        except Exception as e:
            sync_error = e
        # Copies run even when a Google mapping failed: they do not depend on it.
        copies = ICloudMirror(source, db, destination)
        failed_mirrors = copies.run_all(config.icloud.mirrors, dry_run)
        failed_imports = copies.run_imports(config.icloud.from_google, dry_run)
        if sync_error is not None:
            raise sync_error
        if failed_mirrors:
            raise RuntimeError(f"iCloud mirror failed for {failed_mirrors} calendar(s).")
        if failed_imports:
            raise RuntimeError(f"Google import failed for {failed_imports} calendar(s).")
    except Exception as e:
        click.secho(f"Sync failed: {safe_error(e)}", fg="red")
        sys.exit(1)
    finally:
        db.close()

@main.group()
def calendars() -> None:
    """Manage and list calendars."""


@calendars.command("list")
def calendars_list() -> None:
    """List available iCloud and Google calendars."""
    click.echo("Not yet implemented.")


@main.group()
def credentials() -> None:
    """Manage credentials for iCloud and Google."""


@credentials.command("setup")
def credentials_setup() -> None:
    """Interactively configure iCloud and Google credentials."""
    click.echo("Not yet implemented.")


@main.group()
def config() -> None:
    """Manage Caluna configuration."""


@config.command("validate")
@click.option(
    "--config",
    "config_path",
    type=click.Path(exists=True),
    default=None,
    help="Path to configuration file to validate.",
)
def config_validate(config_path: str | None) -> None:
    """Validate the configuration file."""
    click.echo("Not yet implemented.")


@main.command()
def status() -> None:
    """Show the status of the last synchronization."""
    click.echo("Not yet implemented.")


@main.group()
def schedule() -> None:
    """Manage Windows Scheduled Task for background sync."""

@schedule.command("install")
def schedule_install() -> None:
    """Install the Caluna Windows Scheduled Task."""
    executable = sys.executable
    # Usually when installed via uv, the executable is the uv python environment
    # or the installed script. We will assume calling `caluna sync` works if it's on PATH,
    # or we just use sys.executable -m caluna
    
    script = f'schtasks /Create /SC MINUTE /MO 15 /TN "CalunaSync" /TR "{executable} -m caluna sync" /F'
    try:
        subprocess.run(script, shell=True, check=True, capture_output=True)
        click.secho("Successfully installed Scheduled Task 'CalunaSync' to run every 15 minutes.", fg="green")
    except subprocess.CalledProcessError as e:
        click.secho(f"Failed to install scheduled task: {safe_error(e)}", fg="red")

@schedule.command("uninstall")
def schedule_uninstall() -> None:
    """Remove the Caluna Windows Scheduled Task."""
    script = 'schtasks /Delete /TN "CalunaSync" /F'
    try:
        subprocess.run(script, shell=True, check=True, capture_output=True)
        click.secho("Successfully removed Scheduled Task 'CalunaSync'.", fg="green")
    except subprocess.CalledProcessError as e:
        click.secho(f"Failed to remove scheduled task: {safe_error(e)}", fg="red")
