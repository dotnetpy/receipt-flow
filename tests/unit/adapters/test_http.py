import httpx
import pytest

from receipt_flow.adapters.http import send_with_retry
from receipt_flow.errors import TransientError


def responses(*items):
    queue = list(items)

    def send() -> httpx.Response:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return httpx.Response(item)

    return send


def test_retries_transient_then_returns():
    delays: list[float] = []
    response = send_with_retry(
        responses(503, httpx.ConnectError("boom"), 200), service="x", sleep=delays.append
    )
    assert response.status_code == 200
    assert delays == [1.0, 2.0]


def test_non_transient_status_is_returned_immediately():
    assert send_with_retry(responses(404), service="x", sleep=lambda _: None).status_code == 404


def test_gives_up_with_transient_error():
    with pytest.raises(TransientError, match="x unavailable: HTTP 429"):
        send_with_retry(responses(429, 429, 429), service="x", sleep=lambda _: None)
