"""Webhook request handling, independent of the Functions host (brief §8.1).

Returns an HTTP status only. Telegram retries non-2xx responses, so:

* wrong or missing secret → 401 (never retried successfully; logs flag misconfiguration);
* malformed or ignored updates → 200 (retrying cannot fix them);
* storage temporarily unavailable → 503 (Telegram retries; inserts are idempotent).
"""

import logging
from http import HTTPStatus

from pydantic import ValidationError as PydanticValidationError

from receipt_flow.errors import TransientError
from receipt_flow.pipeline.ingestion import TelegramUpdate, is_authentic, to_ingested
from receipt_flow.ports import MessageStore

logger = logging.getLogger(__name__)


def handle_update(
    body: bytes,
    secret_header: str | None,
    *,
    expected_secret: str,
    invoices_chat_id: int,
    store: MessageStore,
    errors_chat_id: int | None = None,
) -> HTTPStatus:
    """Authenticate, parse and store one Telegram update.

    Args:
        body: Raw request body.
        secret_header: Value of ``X-Telegram-Bot-Api-Secret-Token``.
        expected_secret: Secret registered with ``setWebhook``.
        invoices_chat_id: The only chat whose messages are stored.
        store: Bronze message store.
        errors_chat_id: Errors group; replies there are stored as corrections.

    Returns:
        The HTTP status to answer with.
    """
    if not is_authentic(secret_header, expected_secret):
        logger.warning("webhook call with a missing or wrong secret token")
        return HTTPStatus.UNAUTHORIZED
    raw = body.decode("utf-8", errors="replace")
    try:
        update = TelegramUpdate.model_validate_json(raw)
    except PydanticValidationError:
        logger.warning("ignoring a malformed update")
        return HTTPStatus.OK
    message = to_ingested(
        update, invoices_chat_id=invoices_chat_id, raw=raw, errors_chat_id=errors_chat_id
    )
    if message is None:
        return HTTPStatus.OK
    try:
        stored = store.add_if_new(message)
    except TransientError:
        logger.warning("storage unavailable; asking Telegram to retry", exc_info=True)
        return HTTPStatus.SERVICE_UNAVAILABLE
    logger.info("update stored" if stored else "duplicate update ignored")
    return HTTPStatus.OK
