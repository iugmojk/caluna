# Configuration Reference

Caluna uses a TOML file for configuration.
Data directory location: `%LOCALAPPDATA%\Caluna`

## Full Reference

```toml
[caluna]
sync_interval_seconds = 300 # How often to sync
log_level = "info" # Logging verbosity
```

## Filter Syntax
Filters allow you to specify how events are synchronized, e.g. `replace:Busy` or `remove`.
