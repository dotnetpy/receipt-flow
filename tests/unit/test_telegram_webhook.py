import io

import httpx
import pytest
import respx

from receipt_flow.adapters.telegram import TelegramBot
from scripts.telegram_webhook import check_url, run

TOKEN = "123:secret-token"  # noqa: S105
API = f"https://api.telegram.org/bot{TOKEN}"
URL = "https://app.example.invalid/api/telegram/webhook"


def bot() -> TelegramBot:
    return TelegramBot(TOKEN, httpx.Client(), sleep=lambda _: None)


def info(url=""):
    return respx.post(f"{API}/getWebhookInfo").mock(
        return_value=httpx.Response(
            200, json={"ok": True, "result": {"url": url, "pending_update_count": 2}}
        )
    )


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        (URL, None),
        ("http://app.example.invalid/api/telegram/webhook", "https"),
        ("https://app.example.invalid/other", "path"),
    ],
)
def test_check_url(url, problem):
    result = check_url(url)
    assert (result is None) if problem is None else (problem in (result or ""))


@respx.mock
def test_dry_run_never_sets_the_webhook():
    info()
    set_hook = respx.post(f"{API}/setWebhook")
    out = io.StringIO()
    assert run(bot(), URL, "s3cret", apply=False, out=out) == 0
    assert not set_hook.called
    assert "would register" in out.getvalue()
    assert "pending updates: 2" in out.getvalue()


@respx.mock
def test_apply_sets_webhook_with_secret_and_message_updates_only():
    info()
    set_hook = respx.post(f"{API}/setWebhook").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": True})
    )
    out = io.StringIO()
    assert run(bot(), URL, "s3cret", apply=True, out=out) == 0
    body = set_hook.calls.last.request.read()
    assert b'"secret_token":"s3cret"' in body.replace(b" ", b"")
    assert b'"allowed_updates":["message"]' in body.replace(b" ", b"")
    assert "s3cret" not in out.getvalue()
    assert TOKEN not in out.getvalue()


@respx.mock
def test_already_registered():
    info(URL)
    out = io.StringIO()
    assert run(bot(), URL, "s3cret", apply=False, out=out) == 0
    assert "already registered" in out.getvalue()


def test_bad_url_or_missing_secret_fail_before_any_request():
    out = io.StringIO()
    assert run(bot(), "http://x/api/telegram/webhook", "s", apply=True, out=out) == 1
    assert run(bot(), URL, "", apply=True, out=out) == 1
