"""Show or register the Telegram webhook of one environment's bot.

Reads ``TELEGRAM_BOT_TOKEN`` and ``TELEGRAM_WEBHOOK_SECRET`` from the environment or
``.env`` (never printed). Without ``--apply`` it only shows the current webhook and what
would change; ``--apply`` calls ``setWebhook`` with the secret token, so Telegram sends
it as ``X-Telegram-Bot-Api-Secret-Token`` and the Function App rejects anything else.

Usage::

    uv run python -m scripts.telegram_webhook --url https://<app>.azurewebsites.net/api/telegram/webhook
    uv run python -m scripts.telegram_webhook --url ... --apply
"""

import argparse
import sys
from typing import TextIO
from urllib.parse import urlsplit

import httpx

from receipt_flow.adapters.http import DEFAULT_TIMEOUT
from receipt_flow.adapters.telegram import TelegramBot
from receipt_flow.config import Settings
from receipt_flow.errors import ReceiptFlowError

WEBHOOK_PATH = "/api/telegram/webhook"


def check_url(url: str) -> str | None:
    """Problem with a webhook URL, or ``None`` when it is acceptable."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return "the webhook URL must be https"
    if parts.path != WEBHOOK_PATH:
        return f"the webhook path must be {WEBHOOK_PATH}"
    return None


def run(bot: TelegramBot, url: str, secret: str, *, apply: bool, out: TextIO) -> int:
    """Show the current webhook and, with ``apply``, register ``url``."""
    if problem := check_url(url):
        print(f"error: {problem}", file=out)
        return 1
    if not secret:
        print("error: TELEGRAM_WEBHOOK_SECRET is empty", file=out)
        return 1
    current, pending = bot.webhook_info()
    print(f"current webhook: {current or '(none)'} · pending updates: {pending}", file=out)
    if current == url and not apply:
        print("already registered (use --apply to refresh the secret token)", file=out)
        return 0
    if not apply:
        print(f"would register: {url} (dry run; add --apply)", file=out)
        return 0
    bot.set_webhook(url, secret)
    print(f"registered: {url}", file=out)
    return 0


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    """CLI entry point."""
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    settings = Settings()
    token = settings.telegram_bot_token.get_secret_value()
    if not token:
        print("error: TELEGRAM_BOT_TOKEN is empty", file=out)
        return 1
    with httpx.Client(timeout=DEFAULT_TIMEOUT) as client:
        bot = TelegramBot(token, client)
        try:
            return run(bot, args.url, settings.telegram_webhook_secret.get_secret_value(),
                       apply=args.apply, out=out)  # fmt: skip
        except ReceiptFlowError as err:
            print(f"error: {err}", file=out)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
