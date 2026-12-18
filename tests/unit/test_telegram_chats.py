import io

import httpx
import respx

from scripts.telegram_chats import groups_from_updates, run

TOKEN = "123:secret-token"  # noqa: S105
URL = f"https://api.telegram.org/bot{TOKEN}/getUpdates"


def test_groups_from_updates_keeps_groups_only():
    updates = [
        {"message": {"chat": {"id": -1001, "type": "supergroup", "title": "Faturas"}}},
        {"my_chat_member": {"chat": {"id": -2, "type": "group", "title": "Erros"}}},
        {"message": {"chat": {"id": 42, "type": "private"}}},
        {"poll": {}},
    ]
    assert groups_from_updates(updates) == {-1001: "Faturas", -2: "Erros"}


@respx.mock
def test_run_prints_groups_never_the_token():
    respx.post(URL).mock(return_value=httpx.Response(200, json={"ok": True, "result": [
        {"message": {"chat": {"id": -1001, "type": "supergroup", "title": "Faturas"}}}
    ]}))  # fmt: skip
    out = io.StringIO()
    assert run(httpx.Client(), TOKEN, out) == 0
    assert out.getvalue() == "-1001\tFaturas\n"
    assert TOKEN not in out.getvalue()


@respx.mock
def test_run_reports_empty_or_errors():
    respx.post(URL).mock(return_value=httpx.Response(200, json={"ok": True, "result": []}))
    out = io.StringIO()
    assert run(httpx.Client(), TOKEN, out) == 1
    assert "no groups yet" in out.getvalue()
    respx.post(URL).mock(
        return_value=httpx.Response(
            409, json={"ok": False, "description": "Conflict: webhook is active"}
        )
    )
    assert run(httpx.Client(), TOKEN, out) == 1
    assert "webhook is active" in out.getvalue()
