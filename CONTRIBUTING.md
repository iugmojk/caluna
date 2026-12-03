# Contributing to Caluna

Thanks for your interest in Caluna. It is alpha software with a small codebase, so focused changes with tests are the easiest to review. For anything larger than a bug fix, open an issue first to discuss the approach.

## Set up a development environment

You need Python 3.13 and [uv](https://github.com/astral-sh/uv). The commands below work in PowerShell and in POSIX shells.

```powershell
git clone https://github.com/iugmojk/caluna.git
cd caluna
uv sync --locked
```

`uv sync` installs the `dev` dependency group (pytest, ruff, mypy, pre-commit) by default. Use `--locked` so that `uv.lock` stays the single source of dependency versions. If you change dependencies, update `pyproject.toml` and commit the regenerated `uv.lock` with it.

## Run the tests

```powershell
uv run --locked pytest
```

The suite uses mocks and synthetic fixtures only. It needs no Apple Account, Google project, keyring entry or network access. The tests under `tests/integration` exercise the iCloud client and sync engine against mocks, not live services.

The token replacement tests run on Windows and POSIX. The file-mode assertion runs on POSIX, where mode `0600` applies.

To see the engine run end to end without any account, use the offline demo. `tests/unit/test_offline_demo.py` runs it as part of the suite.

```powershell
uv run --locked python examples/offline_demo.py
```

## Linting and type checking

The project configures ruff and mypy in `pyproject.toml`, and `.pre-commit-config.yaml` runs them as hooks. The existing code does not pass them yet: ruff reports findings (mostly whitespace and line length), about half the files are not ruff-formatted, and mypy in strict mode reports errors in a few modules. Until that is cleaned up in dedicated changes:

- Check the files you touch, for example `uv run --locked ruff check path/to/file.py` and `uv run --locked ruff format path/to/file.py`.
- Keep reformatting of unrelated code out of feature and bug-fix changes, so diffs stay reviewable.
- New code should have type annotations and pass `uv run --locked mypy` without adding errors.

## Code layout

```text
src/caluna/
  cli.py             Click commands (sync, sync-all, schedule, placeholders)
  config/            TOML loading and configuration dataclasses
  auth/              iCloud app-specific password and Google OAuth handling
  sources/           CalendarSource protocol and the iCloud CalDAV client
  destinations/      CalendarDestination protocol and the Google Calendar client
  engine/            Sync engine: planner, transformer, reconciler, iCloud mirrors
  db/                SQLite schema, migrations and sync state
  models/            Provider-neutral event and action dataclasses
  logging/, utils/   Log redaction, safe error messages, hashing, retries, colors
```

A sync cycle works like this:

1. `SyncEngine` reads the stored sync token and asks the source for changes since then.
2. `SyncPlanner` applies the mapping's filters, transforms each event with `EventTransformer`, hashes the result and compares it with the hash stored in SQLite. It produces create, update, delete or skip actions.
3. `Reconciler` executes each action against the destination and records the result. The sync token advances only when every action for that mapping succeeded.

The engine depends only on the `CalendarSource` and `CalendarDestination` protocols in `sources/base.py` and `destinations/base.py`. `examples/offline_demo.py` contains small in-memory implementations of both, which are a good starting point for tests or for exploring a new provider.

`ICloudMirror` in `engine/mirror.py` handles the copies that `sync-all` writes into iCloud: subscription mirrors and Google → iCloud imports.

## Calendar data and credentials

Caluna handles personal calendars, so the repository must never contain real data.

- Use synthetic events in tests, fixtures, examples, issues and pull requests. Use reserved domains such as `example.com` or `example.invalid` for email addresses and UIDs.
- Never commit calendar exports, OAuth client files, tokens, `config.toml`, SQLite databases or logs from a real account. `.gitignore` covers the usual names; check `git status` before committing anyway.
- Log messages must not contain event titles, descriptions, locations, attendees, calendar names, email addresses or URLs. Use `caluna.utils.errors.safe_error` when logging exceptions. `caluna.logging.redaction` is a second layer that cannot catch arbitrary personal text.
- When you report a bug, describe the event shape (all-day, recurring with an exception, time zone) rather than pasting the event itself.

`tests/spike/icloud_spike.py` is a manual exploration script that connects to a real iCloud account using credentials from environment variables. Pytest does not collect it. Only run it against a test calendar you created for that purpose.

## Pull requests

- Keep each pull request to one topic and describe the behavior change.
- Add or update tests for the change, and run `uv run --locked pytest` before opening it.
- Update the README or the guides in `docs/` when user-visible behavior or configuration changes.
