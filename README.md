<p align="center"><img src="docs/assets/caluna.svg" alt="Caluna" width="128"></p>

# Caluna

Caluna is a local calendar synchronization tool. It copies iCloud events to Google Calendar so you can keep using Apple Calendar while making those events available to Google Calendar and tools that connect to it. It can also copy a Google calendar into a dedicated iCloud calendar. Changes made to a copy do not sync back to its source.

[![GitHub release](https://img.shields.io/github/v/release/iugmojk/caluna?include_prereleases)](https://github.com/iugmojk/caluna/releases)
[![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)](LICENSE)

## Project status

Caluna is alpha software at version 0.1.0. It primarily targets Windows and its configuration format may still change.

- Implemented: `sync`, `sync-all` (including subscriptions, iCloud mirrors and Google → iCloud copies), `--dry-run`, and `schedule install` / `schedule uninstall` for Windows Task Scheduler.
- Placeholders that only print "Not yet implemented.": `calendars list`, `credentials setup`, `config validate` and `status`.
- Parsed but not used yet: `[caluna].sync_interval_seconds` and `[caluna].log_level`.

## Try it offline

The offline demo runs the real configuration loader, planner, filters, rules, reconciler and SQLite state tracking against an in-memory calendar filled with synthetic events. Once dependencies are installed, it runs without an Apple Account, Google project, keyring entry or network access, and it deletes its temporary configuration and database when it finishes.

```powershell
git clone https://github.com/iugmojk/caluna.git
cd caluna
uv sync --locked
uv run --locked python examples/offline_demo.py
```

It walks through four cycles: a dry run that changes no calendar, a first sync where a title filter skips one event and the rules prefix titles and drop descriptions, a cycle with nothing to do, and a cycle where a moved event is updated and a deleted one is removed from the copy.

## Quick start

You'll need Python 3.13 or later, [uv](https://github.com/astral-sh/uv), an Apple Account with two-factor authentication, and a Google Cloud project with the Calendar API enabled.

### 1. Install

Download and extract the source archive from [GitHub Releases](https://github.com/iugmojk/caluna/releases), or clone the repository. Run these commands in PowerShell. If you extracted the archive, open its folder and start with `uv sync`.

```powershell
git clone https://github.com/iugmojk/caluna.git
cd caluna
uv sync --locked
Copy-Item examples/config.example.toml config.toml
```

### 2. Configure one calendar

In `config.toml`, set `[icloud].username` to your Apple Account email and `source_calendar` to the exact name of the iCloud calendar you want to copy. Set the destination `display_name` to the name you want in Google Calendar. Caluna reuses a Google calendar with that name if one exists, so choose a new name for a dedicated copy. You can also use its `calendar_id` to select an existing calendar explicitly. See the [configuration reference](docs/configuration.md).

Follow the [iCloud setup guide](docs/icloud-setup.md) to store your app-specific password in the system keyring, then the [Google setup guide](docs/google-setup.md) to create and download `client_secret.json`. With the example configuration, save that file in the repository directory and run Caluna from there.

### 3. Preview and run

```powershell
uv run --locked caluna sync --dry-run --config config.toml
```

On first use, run this from an interactive terminal so Google's OAuth consent screen can open in your browser. The preview connects to both accounts and may create a local database or save OAuth credentials. It leaves calendar data untouched.

When you're ready to apply the changes, run the same command without `--dry-run`.

```powershell
uv run --locked caluna sync --config config.toml
```

## Synchronization modes

| Command | Scope |
| --- | --- |
| `caluna sync` | Copies the iCloud calendars listed in `[[mappings]]` to Google Calendar using the configured destinations, rules and filters. |
| `caluna sync-all` | Discovers all regular iCloud calendars except configured iCloud copy targets. It uses Google destinations named `Caluna - <calendar name>`. It also includes opted-in subscriptions and runs configured iCloud mirrors and Google → iCloud copies. |

Both commands support `--dry-run` and `--config`. If you omit `--config`, Caluna checks for `config.toml` in the current directory and then under `%LOCALAPPDATA%\Caluna` on Windows.

The [configuration reference](docs/configuration.md) shows how to opt in to subscriptions, mirror them to a dedicated iCloud calendar, and configure Google → iCloud copies.

## Running on a schedule

`caluna schedule install` creates a Windows scheduled task named `CalunaSync` that runs `caluna sync` every 15 minutes with the Python interpreter that ran the command. `caluna schedule uninstall` removes it.

```powershell
uv run --locked caluna schedule install
```

The task passes no `--config` and does not set a working directory, so keep the configuration at `%LOCALAPPDATA%\Caluna\config.toml` and give `[google].client_secrets_file` as an absolute path. Complete the first interactive Google sign-in before installing the task. The task runs `sync`, not `sync-all`.

## How it works

Each cycle asks the source for changes since its last sync token, applies the mapping's filters and rules, and compares a hash of each transformed event with the one recorded in the local SQLite database. Only new, changed or deleted events lead to a write, and the sync token advances only when every write for that mapping succeeded. Google events created by Caluna carry the source UID in private extended properties so they can be recognized later. See [CONTRIBUTING.md](CONTRIBUTING.md#code-layout) for the code layout.

## Calendar data and credentials

- Caluna reads iCloud source calendars through CalDAV. It writes to iCloud only when a mirror or Google import is configured, and only manages its own event copies in the designated target calendar.
- Caluna deletes Google events that it previously copied when their source events are removed. A local SQLite database tracks copied events and synchronization state.
- Keep your local configuration, OAuth client JSON, tokens and database out of Git. The [iCloud](docs/icloud-setup.md) and [Google](docs/google-setup.md) guides describe credential storage.

## Development

```powershell
uv sync --locked
uv run --locked pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the test suite and code layout. Report bugs through [GitHub Issues](https://github.com/iugmojk/caluna/issues) and use the [security policy](SECURITY.md) for private vulnerability reporting.

## License

[GNU General Public License v3.0 only](LICENSE)

Copyright (c) 2026 Caluna Contributors
