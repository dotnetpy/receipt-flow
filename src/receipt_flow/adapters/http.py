"""Shared HTTP helper: explicit timeouts and retries with backoff for transient failures.

Only network errors, 429 and 5xx are retried. Exceptions never include the request URL,
because some APIs (Telegram) carry the secret token in the path.
"""

import logging
import time
from collections.abc import Callable

import httpx

from receipt_flow.errors import TransientError

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})


def send_with_retry(
    send: Callable[[], httpx.Response],
    *,
    service: str,
    attempts: int = 3,
    backoff_seconds: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> httpx.Response:
    """Send a request, retrying transient failures with exponential backoff.

    Args:
        send: Performs the request.
        service: Name used in logs and errors.
        attempts: Total tries.
        backoff_seconds: First delay; doubles each retry.
        sleep: Injected for tests.

    Returns:
        The first non-transient response (the caller checks its status).

    Raises:
        TransientError: Every attempt failed transiently.
    """
    for attempt in range(1, attempts + 1):
        try:
            response = send()
        except httpx.TransportError as err:
            failure = type(err).__name__
        else:
            if response.status_code not in TRANSIENT_STATUS:
                return response
            failure = f"HTTP {response.status_code}"
        logger.warning("%s request failed (%s), attempt %d", service, failure, attempt)
        if attempt < attempts:
            sleep(backoff_seconds * 2 ** (attempt - 1))
    msg = f"{service} unavailable: {failure}"
    raise TransientError(msg)
