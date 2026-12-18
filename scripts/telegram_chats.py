"""List the groups the bot has seen recently (read-only), to fill the chat ids in ``.env``.

Uses ``getUpdates``, which only works while no webhook is registered (true before the
first deploy). Reads ``TELEGRAM_BOT_TOKEN`` from the environment or ``.env``; the token
is never printed. Output goes to the terminal only.

Usage::

    uv run python -m scripts.telegram_chats
"""

import sys
from typing import Any, TextIO

import httpx

from receipt_flow.adapters.http import DEFAULT_TIMEOUT
from receipt_flow.adapters.telegram import API_BASE
from receipt_flow.config import Settings

GROUP_TYPES = frozenset({"group", "supergroup"})


def groups_from_updates(updates: list[dict[str, Any]]) -> dict[int, str]:
    """Group chat id → title, from any update that carries a chat."""
    found: dict[int, str] = {}
    for update in updates:
        for key in ("message", "my_chat_member", "edited_message", "channel_post"):
            chat = (update.get(key) or {}).get("chat") or {}
            if chat.get("type") in GROUP_TYPES:
                found[int(chat["id"])] = str(chat.get("title", ""))
    return found


def run(client: httpx.Client, token: str, out: TextIO) -> int:
    """Print the groups seen by the bot."""
    body = client.post(f"{API_BASE}/bot{token}/getUpdates", json={"timeout": 0}).json()
    if not body.get("ok"):
        print(f"error: {body.get('description', 'getUpdates failed')}", file=out)
        return 1
    groups = groups_from_updates(body["result"])
    if not groups:
        print("no groups yet: add the bot to the groups and send a message in each", file=out)
        return 1
    for chat_id, title in groups.items():
        print(f"{chat_id}\t{title}", file=out)
    return 0


def main(out: TextIO | None = None) -> int:
    """CLI entry point."""
    out = out or sys.stdout
    token = Settings().telegram_bot_token.get_secret_value()
    if not token:
        print("error: TELEGRAM_BOT_TOKEN is empty in .env", file=out)
        return 1
    with httpx.Client(timeout=DEFAULT_TIMEOUT) as client:
        return run(client, token, out)


if __name__ == "__main__":
    raise SystemExit(main())
