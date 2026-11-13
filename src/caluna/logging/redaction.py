"""Redact common credentials and structured personal fields from logs.

Application messages must omit calendar contents at their source. Pattern
matching is a second layer; it cannot identify arbitrary personal prose.
"""

import logging
import re

from caluna.utils.errors import safe_error

_SECRET = re.compile(
    r"(?i)([\"']?\b(?:password|passwd|app_password|client_secret|access_token|"
    r"refresh_token|id_token|api_key|sync_token|token)\b[\"']?\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;}]+)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_URL = re.compile(r"https?://[^\s\"'<>]+")
_EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PRIVATE_KEYS = {
    "password", "passwd", "app_password", "client_secret", "access_token",
    "refresh_token", "id_token", "api_key", "token", "sync_token",
    "authorization", "summary", "description", "location", "raw_ical",
    "uid", "source_uid", "calendar_id", "source_calendar_id",
    "dest_calendar_id", "mapping_name", "display_name", "email", "username",
}


def redact_text(value: str) -> str:
    """Remove recognizable secrets, addresses and URLs from a rendered string."""
    value = _SECRET.sub(lambda match: match.group(1) + "[REDACTED]", value)
    value = _BEARER.sub("Bearer [REDACTED]", value)
    value = _URL.sub("[REDACTED_URL]", value)
    return _EMAIL.sub("[REDACTED_EMAIL]", value)


class RedactionProcessor:
    """A callable processor for structured log dictionaries."""

    def __call__(self, logger, method_name, event_dict):
        return self._redact(event_dict)

    def _redact(self, value):
        if isinstance(value, dict):
            return {
                key: "[REDACTED]" if str(key).lower() in _PRIVATE_KEYS else self._redact(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self._redact(item) for item in value]
        if isinstance(value, str):
            return redact_text(value)
        return value


class RedactingFormatter(logging.Formatter):
    """Redact after formatting, including lazy logging arguments."""

    def format(self, record: logging.LogRecord) -> str:
        # A different handler may have cached an unsanitized exception string.
        previous_exception = record.exc_text
        record.exc_text = None
        try:
            return redact_text(super().format(record))
        finally:
            record.exc_text = previous_exception

    def formatException(self, exc_info) -> str:  # noqa: N802 - logging API
        return "Exception: " + safe_error(exc_info[1])
