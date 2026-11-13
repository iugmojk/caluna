"""Default configuration values for Caluna."""

from __future__ import annotations

# Sync settings
DEFAULT_SYNC_INTERVAL_SECONDS = 300  # 5 minutes
DEFAULT_LOG_LEVEL = "info"

# iCloud settings
DEFAULT_ICLOUD_SERVER = "caldav.icloud.com"
DEFAULT_ICLOUD_PORT = 443

# Google settings
DEFAULT_CLIENT_SECRETS_FILE = "client_secret.json"
DEFAULT_GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
]

# Data directory
DATA_DIR_ENV_VAR = "CALUNA_DATA_DIR"
DEFAULT_CONFIG_FILENAME = "config.toml"
DEFAULT_DATABASE_FILENAME = "caluna.db"
DEFAULT_LOG_DIR = "logs"
DEFAULT_LOG_FILENAME = "caluna.log"

# Keyring service names
KEYRING_SERVICE_ICLOUD = "caluna-icloud"
KEYRING_SERVICE_GOOGLE = "caluna-google-token"

# Sync engine
MAX_RETRY_ATTEMPTS = 3
RETRY_BASE_DELAY_SECONDS = 1.0
RETRY_MAX_DELAY_SECONDS = 30.0
# A source that is temporarily unavailable (e.g. a subscription feed that does
# not answer) is only reported as a failure once its last successful sync is
# older than this. Shorter outages are retried silently every cycle.
SOURCE_OUTAGE_GRACE_SECONDS = 6 * 3600
# Writes per cycle into the iCloud copy of a Google calendar: about a minute
# of CalDAV PUTs, well inside the service's 10-minute limit. A long history is
# copied over several cycles.
ICLOUD_COPY_MAX_WRITES = 200

# Extended properties key for Google Calendar
GOOGLE_EXT_PROP_SOURCE_UID = "caluna_source_uid"
GOOGLE_EXT_PROP_MAPPING_NAME = "caluna_mapping_name"

# Schema version
SCHEMA_VERSION = 2
