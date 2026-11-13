"""
Retry utilities.
"""

import logging
import time
from functools import wraps

from caluna.utils.errors import http_status, safe_error

logger = logging.getLogger(__name__)

def retry_with_backoff(max_retries=5, base_delay=1.0, max_delay=32.0):
    """Decorator to retry with exponential backoff."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            delay = base_delay
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    # We check for googleapiclient.errors.HttpError specifically, but we don't 
                    # want to hardcode the import here if it's not needed for other sources.
                    # We can check the class name or status code if available.
                    is_retryable = False
                    status = http_status(e)

                    # 403 Rate Limit, 429 Too Many Requests, 500 Internal, 503 Unavailable
                    if status in (403, 429, 500, 502, 503, 504):
                        is_retryable = True

                    if not is_retryable or attempt == max_retries - 1:
                        raise

                    logger.warning(
                        f"Retryable error in {func.__name__} (attempt {attempt + 1}/{max_retries}): {safe_error(e)}. "
                        f"Retrying in {delay}s..."
                    )
                    time.sleep(delay)
                    delay = min(delay * 2, max_delay)
            return func(*args, **kwargs)
        return wrapper
    return decorator
