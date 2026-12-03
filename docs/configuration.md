# Configuration reference

Start with the [example TOML file](../examples/config.example.toml). Use `--config` to choose a file explicitly. Otherwise, Caluna searches the current directory for `config.toml`, then `%LOCALAPPDATA%\Caluna` on Windows. The SQLite database is stored beside the configuration.

## General settings

The example file has a `[caluna]` section with `sync_interval_seconds` and `log_level`. Caluna reads these values but does not use them yet: the CLI logs at the `INFO` level, and `caluna schedule install` runs every 15 minutes.

## Calendars selected individually

`caluna sync` runs the mappings you configure. Add one `[[mappings]]` entry for each source you want to copy.

```toml
[[mappings]]
name = "work"
source_calendar = "Work"

[mappings.destination]
display_name = "Caluna - Work"

[mappings.rules]
description = "remove"

[mappings.filters]
title_not_contains = "Private"
```

- `name` identifies the mapping in local sync state. Use a distinct name for each mapping.
- `source_calendar` accepts an iCloud calendar's display name or CalDAV calendar ID. Use the ID if several sources share the same name.
- Set `destination.calendar_id` to target a specific Google calendar. With only `destination.display_name`, Caluna looks for a Google calendar of that name and creates one if there is no match.
- Rules control which event fields are copied. For example, use `description = "remove"` to omit descriptions or `title = "replace:Busy"` to use a fixed title.
- Optional title filters are `title_contains`, `title_not_contains` and `title_regex`.

## Automatically discovered calendars

`caluna sync-all` builds its own mappings for discovered iCloud calendars. Each gets a Google destination named `Caluna - <calendar name>`. The explicit `[[mappings]]` destinations, rules and filters are used by `sync`.

### iCloud subscriptions and mirrors

To include a subscribed calendar in automatic discovery, add its exact iCloud display name to `subscribed_calendars` under your existing `[icloud]` section. You can also have Caluna copy that feed into a regular iCloud calendar, which makes the events available to clients that do not show subscriptions.

```toml
[icloud]
username = "you@example.com"
subscribed_calendars = ["Example Course Schedule"]

[[icloud.mirrors]]
source = "Example Course Schedule"
target = "Course Schedule Copy"
```

Caluna fetches the subscription's ICS feed without sending iCloud credentials. A failed fetch or parse preserves the previous sync state.

### Google Calendar to iCloud

Add a Google calendar by ID or name. For a primary Google calendar, its ID is usually the account email.

```toml
[[icloud.from_google]]
source = "you@example.com"
target = "Google Calendar Copy"
```

Create a separate regular iCloud calendar for each mirror or import before running `sync-all`. Use the exact name as `target`. Caluna excludes these targets from automatic iCloud → Google discovery to avoid copying events back.
