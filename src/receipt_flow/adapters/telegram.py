"""Telegram Bot API client (implements :class:`receipt_flow.ports.Messenger`)."""

import time
from collections.abc import Callable
from typing import Any

import httpx

from receipt_flow.adapters.http import send_with_retry
from receipt_flow.errors import ExtractionError, ReceiptFlowError

API_BASE = "https://api.telegram.org"
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024  # getFile limit of the cloud Bot API


class TelegramError(ReceiptFlowError):
    """Telegram rejected a request."""


class TelegramBot:
    """Minimal Bot API client.

    Args:
        token: Bot token (never logged; kept out of exception messages).
        client: Shared ``httpx.Client`` with timeouts configured.
        sleep: Backoff sleep, injected for tests.
    """

    def __init__(
        self, token: str, client: httpx.Client, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self._token = token
        self._client = client
        self._sleep = sleep

    def download_file(self, file_id: str) -> bytes:
        """Download a file via ``getFile``.

        Raises:
            ExtractionError: The file exceeds the 20 MB Bot API limit.
        """
        try:
            result = self._call("getFile", {"file_id": file_id})
        except TelegramError as err:
            if "too big" in str(err):
                msg = "file too large for the Bot API"
                raise ExtractionError(msg) from err
            raise
        if result.get("file_size", 0) > MAX_DOWNLOAD_BYTES or "file_path" not in result:
            msg = "file too large for the Bot API"
            raise ExtractionError(msg)
        url = f"{API_BASE}/file/bot{self._token}/{result['file_path']}"
        response = send_with_retry(
            lambda: self._client.get(url), service="telegram", sleep=self._sleep
        )
        if response.status_code != httpx.codes.OK:
            msg = f"telegram file download failed: HTTP {response.status_code}"
            raise TelegramError(msg)
        return response.content

    def send_message(self, chat_id: int, text: str, reply_to: int | None = None) -> int:
        """Send a text message, optionally as a reply (kept even if the target is gone)."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",  # texts come from notifications.py, values escaped
            "link_preview_options": {"is_disabled": True},
        }
        if reply_to is not None:
            payload["reply_parameters"] = {
                "message_id": reply_to,
                "allow_sending_without_reply": True,
            }
        return int(self._call("sendMessage", payload)["message_id"])

    def copy_message(self, to_chat: int, from_chat: int, message_id: int, caption: str) -> int:
        """``copyMessage``: the original file, captioned (Telegram HTML)."""
        result = self._call(
            "copyMessage",
            {
                "chat_id": to_chat,
                "from_chat_id": from_chat,
                "message_id": message_id,
                "caption": caption,
                "parse_mode": "HTML",
            },
        )
        return int(result["message_id"])

    def send_document(self, chat_id: int, filename: str, content: bytes, caption: str) -> int:
        """Upload a document."""
        result = self._call(
            "sendDocument",
            {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"},
            files={"document": (filename, content)},
        )
        return int(result["message_id"])

    def set_webhook(self, url: str, secret_token: str) -> None:
        """Register the webhook, receiving only new messages."""
        self._call(
            "setWebhook",
            {"url": url, "secret_token": secret_token, "allowed_updates": ["message"]},
        )

    def get_updates(self) -> list[dict[str, Any]]:
        """Recent updates, without confirming them (works only while no webhook is set)."""
        result: Any = self._call("getUpdates", {"timeout": 0, "allowed_updates": ["message"]})
        return list(result)

    def webhook_info(self) -> tuple[str, int]:
        """Current webhook URL (empty when none) and the number of pending updates."""
        result = self._call("getWebhookInfo", {})
        return str(result.get("url", "")), int(result.get("pending_update_count", 0))

    def _call(
        self,
        method: str,
        payload: dict[str, Any],
        files: dict[str, tuple[str, bytes]] | None = None,
    ) -> dict[str, Any]:
        url = f"{API_BASE}/bot{self._token}/{method}"
        if files is None:
            send = lambda: self._client.post(url, json=payload)  # noqa: E731
        else:
            send = lambda: self._client.post(url, data=payload, files=files)  # noqa: E731
        response = send_with_retry(send, service="telegram", sleep=self._sleep)
        body = response.json()
        if not body.get("ok"):
            msg = f"telegram {method} failed: {body.get('description', response.status_code)}"
            raise TelegramError(msg)
        return body["result"]
