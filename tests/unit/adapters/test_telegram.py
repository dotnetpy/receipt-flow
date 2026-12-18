import json

import httpx
import pytest
import respx

from receipt_flow.adapters.telegram import API_BASE, TelegramBot, TelegramError
from receipt_flow.errors import ExtractionError, TransientError

TOKEN = "123:fake-token"  # noqa: S105 - fake token for tests
BOT = f"{API_BASE}/bot{TOKEN}"


@pytest.fixture
def bot():
    with httpx.Client() as client:
        yield TelegramBot(TOKEN, client, sleep=lambda _: None)


def ok(result) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


@respx.mock
def test_download_file(bot):
    respx.post(f"{BOT}/getFile").mock(
        return_value=ok({"file_path": "photos/a.jpg", "file_size": 3})
    )
    respx.get(f"{API_BASE}/file/bot{TOKEN}/photos/a.jpg").mock(
        return_value=httpx.Response(200, content=b"img")
    )
    assert bot.download_file("abc") == b"img"


@respx.mock
def test_download_too_large(bot):
    respx.post(f"{BOT}/getFile").mock(
        return_value=httpx.Response(
            400, json={"ok": False, "description": "Bad Request: file is too big"}
        )
    )
    with pytest.raises(ExtractionError, match="too large"):
        bot.download_file("abc")


@respx.mock
def test_download_rejects_oversized_metadata(bot):
    respx.post(f"{BOT}/getFile").mock(return_value=ok({"file_path": "x", "file_size": 30 * 2**20}))
    with pytest.raises(ExtractionError):
        bot.download_file("abc")


@respx.mock
def test_download_http_failure(bot):
    respx.post(f"{BOT}/getFile").mock(return_value=ok({"file_path": "x"}))
    respx.get(f"{API_BASE}/file/bot{TOKEN}/x").mock(return_value=httpx.Response(404))
    with pytest.raises(TelegramError, match="HTTP 404"):
        bot.download_file("abc")


@respx.mock
def test_send_message_as_reply(bot):
    route = respx.post(f"{BOT}/sendMessage").mock(return_value=ok({"message_id": 55}))
    assert bot.send_message(-100, "olá", reply_to=9) == 55
    body = json.loads(route.calls.last.request.content)
    assert body["reply_parameters"] == {"message_id": 9, "allow_sending_without_reply": True}


@respx.mock
def test_send_document_multipart(bot):
    route = respx.post(f"{BOT}/sendDocument").mock(return_value=ok({"message_id": 56}))
    assert bot.send_document(-100, "r.xlsx", b"xlsx", "Erros") == 56
    assert b'filename="r.xlsx"' in route.calls.last.request.content


@respx.mock
def test_set_webhook_only_messages(bot):
    route = respx.post(f"{BOT}/setWebhook").mock(return_value=ok(True))
    bot.set_webhook("https://example.invalid/hook", "s3cret")
    body = json.loads(route.calls.last.request.content)
    assert body["allowed_updates"] == ["message"]


@respx.mock
def test_errors_never_contain_the_token(bot):
    respx.post(f"{BOT}/sendMessage").mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(TransientError) as info:
        bot.send_message(1, "x")
    assert TOKEN not in str(info.value)


@respx.mock
def test_api_error(bot):
    respx.post(f"{BOT}/sendMessage").mock(
        return_value=httpx.Response(403, json={"ok": False, "description": "Forbidden"})
    )
    with pytest.raises(TelegramError, match="Forbidden"):
        bot.send_message(1, "x")
