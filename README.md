<p align="center"><img src="docs/assets/caluna.svg" alt="Caluna" width="128"></p>

# Caluna

Caluna is a local calendar synchronization tool. It copies iCloud events to Google Calendar so you can keep using Apple Calendar while making those events available to Google Calendar and tools that connect to it. It can also copy a Google calendar into a dedicated iCloud calendar. Changes made to a copy do not sync back to its source.

[![Python 3.13](https://img.shields.io/badge/python-3.13-blue.svg)](https://www.python.org/downloads/)
[![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)](LICENSE)

Caluna is in alpha and primarily targets Windows.

## Quick start

You'll need Python 3.13 or later, [uv](https://github.com/astral-sh/uv), an Apple Account with two-factor authentication, and a Google Cloud project with the Calendar API enabled.

### 1. Install

Run these commands in PowerShell.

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

## Calendar data and credentials

- Caluna reads iCloud source calendars through CalDAV. It writes to iCloud only when a mirror or Google import is configured, and only manages its own event copies in the designated target calendar.
- Caluna deletes Google events that it previously copied when their source events are removed. A local SQLite database tracks copied events and synchronization state.
- Keep your local configuration, OAuth client JSON, tokens and database out of Git. The [iCloud](docs/icloud-setup.md) and [Google](docs/google-setup.md) guides describe credential storage.

## Development

```console
uv sync --locked --group dev
uv run --locked pytest
```

## License

[GNU General Public License v3.0 only](LICENSE)

Copyright (c) 2026 Caluna Contributors
