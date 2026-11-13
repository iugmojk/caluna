# 🌿 Caluna

**A free, local and highly configurable calendar synchronization bridge.**

Caluna copies selected Apple iCloud calendars to Google Calendar so that services compatible only with Google Calendar (or Slack) can access them, while Apple Calendar remains your primary calendar application and iCloud remains the source of truth.

[![Python 3.13](https://img.shields.io/badge/python-3.13-blue.svg)](https://www.python.org/downloads/)
[![License: PolyForm Strict 1.0.0](https://img.shields.io/badge/License-PolyForm%20Strict%201.0.0-blue.svg)](LICENSE)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

---

## Features

- **One-way sync**: iCloud → Google Calendar (source of truth: iCloud)
- **Google → Apple**: a Google calendar copied into a dedicated iCloud calendar
  (`[[icloud.from_google]]`), so its events show in Apple Calendar
- **Multiple calendars**: sync as many iCloud calendars as you need
- **Flexible mapping**: each source calendar can map to a separate, shared, or no Google calendar
- **Configurable rules**: per-mapping control over titles, descriptions, locations, reminders, colors
- **Recurring events**: full RRULE support with individual exception handling
- **Incremental sync**: uses CalDAV sync-tokens — only changed events are processed
- **Dry-run mode**: preview what would happen without making any changes
- **No duplicates**: robust deduplication via UID mapping + Google extended properties
- **Secure**: credentials stored in Windows Credential Manager, never in code or logs
- **Structured logging**: JSON logs with automatic redaction of sensitive data

## Status

🚧 **Alpha** — Under active development. Not yet ready for production use.

## Prerequisites

- **Windows** (primary platform)
- **Python 3.13+**
- **[uv](https://github.com/astral-sh/uv)** package manager
- An **Apple ID** with two-factor authentication enabled
- A **Google Cloud Platform** project with Calendar API enabled

## Quick Start

### 1. Clone and install

```bash
git clone https://github.com/caluna/caluna.git
cd caluna
uv sync
```

### 2. Set up credentials

Follow the setup guides:
- [iCloud Setup](docs/icloud-setup.md) — Generate an app-specific password
- [Google Setup](docs/google-setup.md) — Create OAuth 2.0 credentials

Then run:
```bash
uv run caluna credentials setup
```

### 3. Configure your calendar mappings

Copy and edit the example configuration:
```bash
copy examples\config.example.toml %LOCALAPPDATA%\Caluna\config.toml
```

Edit the file to match your calendars. See [Configuration Reference](docs/configuration.md).

### 4. Run a dry-run

```bash
uv run caluna sync --dry-run
```

### 5. Run the actual sync

```bash
uv run caluna sync
```

## CLI Commands

| Command | Description |
|---|---|
| `caluna sync` | Run a synchronization cycle |
| `caluna sync --dry-run` | Preview changes without executing them |
| `caluna calendars list` | List available iCloud and Google calendars |
| `caluna credentials setup` | Configure iCloud and Google credentials |
| `caluna config validate` | Validate your configuration file |
| `caluna status` | Show the status of the last sync |

## Configuration

Caluna uses a TOML configuration file. See [examples/config.example.toml](examples/config.example.toml) for a fully commented example.

Key concepts:
- **Mappings** define which iCloud calendar syncs to which Google calendar
- **Rules** control how event fields are transformed (copy, prefix, replace, remove)
- **Filters** optionally restrict which events are synced (by title, date, etc.)

## Architecture

```
iCloud (CalDAV)  →  Caluna Engine  →  Google Calendar (API v3)
                        ↕
                   SQLite Database
                   (sync state)
```

- **Source layer**: read-only CalDAV client for iCloud
- **Destination layer**: Google Calendar API wrapper
- **Engine**: diff → transform → plan → reconcile
- **Database**: tracks UID mappings and sync state

See the [implementation plan](docs/architecture.md) for full details.

## Development

```bash
# Install with dev dependencies
uv sync --group dev

# Run tests
uv run pytest

# Run tests with coverage
uv run pytest --cov

# Lint and format
uv run ruff check src/ tests/
uv run ruff format src/ tests/

# Type check
uv run mypy

# Install pre-commit hooks
uv run pre-commit install
```

## Security

- iCloud app-specific password: stored in Windows Credential Manager via `keyring`
- Google OAuth tokens: stored in Windows Credential Manager via `keyring`
- Google client secret: local file excluded from Git via `.gitignore`
- Logs: all sensitive data (event titles, descriptions, credentials) is automatically redacted
- Caluna **never** modifies or deletes anything in iCloud outside its copies. The sync
  source (`sources/base.py`) exposes reads only; the only writes are the copies of
  `engine/mirror.py` (subscription mirrors and Google imports), confined to the target
  calendars named in the config and, inside them, to the `caluna-mirror-*.ics` resources
  Caluna created. Bulk cleanups of an iCloud calendar use a separate tool that runs only when
  invoked manually.
- Google deletions only affect events that Caluna previously created

## License

[PolyForm Strict 1.0.0](LICENSE)

Copyright (c) 2026 Caluna Contributors

---

*Caluna is named after [Calluna vulgaris](https://en.wikipedia.org/wiki/Calluna) (heather), a resilient plant that bridges landscapes — just like this tool bridges your calendars.* 🌿

### iCloud calendar subscriptions

To include selected subscribed calendars in `sync-all`, add their exact iCloud
display names under `[icloud]` in the configuration:

```toml
subscribed_calendars = ["Example Course Schedule"]
```

Caluna discovers the subscription URL from iCloud and fetches its ICS feed with
a separate, unauthenticated HTTP client on each sync. Existing event hashes
prevent duplicate writes; UIDs removed from a successfully parsed feed are
removed from the destination. Fetch or parse failures preserve the previous sync
state. Removed recurrence exceptions whose parent UID remains cause the mapping
to fail rather than silently retain an obsolete exception. Subscription URLs are
not logged. Unlisted subscriptions remain excluded.
