"""No private values should reach the console handler."""

import io
import logging
import sys

from caluna.logging.redaction import RedactingFormatter, RedactionProcessor
from caluna.utils.errors import safe_error


def test_structured_nested_fields_are_redacted_without_mutating_input():
    original = {"event": "sync", "nested": [{"summary": "Synthetic Private Meeting", "token": "hidden"}]}
    redacted = RedactionProcessor()(None, "info", original)
    assert "Synthetic Private Meeting" not in str(redacted)
    assert "hidden" not in str(redacted)
    assert original["nested"][0]["token"] == "hidden"
    assert redacted["event"] == "sync"


def test_formatted_arguments_and_exception_are_redacted():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter("%(message)s"))
    logger = logging.Logger("synthetic", logging.DEBUG)
    logger.addHandler(handler)
    logger.info("access_token=%s email=%s url=%s Bearer %s", "synthetic-secret", "test@example.invalid", "https://example.invalid/private-calendar", "synthetic-bearer")
    try:
        raise RuntimeError("Synthetic Private Event Body")
    except RuntimeError:
        logger.exception("sync failed")
    value = stream.getvalue()
    for private in ["synthetic-secret", "test@example.invalid", "private-calendar", "synthetic-bearer", "Synthetic Private Event Body"]:
        assert private not in value
    assert "RuntimeError" in value
    assert "[REDACTED]" in value


def test_safe_error_keeps_category_but_not_response_content():
    result = safe_error(RuntimeError("invalid_grant: private contents and refresh_token=hidden"))
    assert result == "RuntimeError: invalid_grant"


def test_cached_exception_from_other_handler_is_not_reused():
    try:
        raise RuntimeError("Synthetic Private Exception")
    except RuntimeError:
        record = logging.LogRecord("synthetic", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    logging.Formatter().format(record)
    assert "Synthetic Private Exception" in record.exc_text
    assert "Synthetic Private Exception" not in RedactingFormatter().format(record)
