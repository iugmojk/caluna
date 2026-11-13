"""Public error metadata suitable for operational logs."""

import re


def http_status(error: BaseException) -> int | None:
    """Extract a status without assuming that a response is a dictionary."""
    status = getattr(error, "status_code", None)
    response = getattr(error, "resp", None)
    if status is None:
        status = getattr(response, "status", None)
    if status is None and isinstance(response, dict):
        status = response.get("status")
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def safe_error(error: BaseException) -> str:
    """Keep error categories, never response bodies, URLs or calendar contents."""
    details = [type(error).__name__]
    status = http_status(error)
    if status is not None:
        details.append(f"HTTP {status}")
    match = re.search(
        r"\b(invalid_grant|invalid_client|invalid_token|access_denied|"
        r"rateLimitExceeded|userRateLimitExceeded)\b", str(error)
    )
    if match:
        details.append(match.group(1))
    return ": ".join(details)
