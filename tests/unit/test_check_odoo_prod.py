import httpx
import pytest
import respx
from pydantic import SecretStr

from receipt_flow.adapters.odoo import ReadOnlyOdoo, ReadOnlyViolationError
from scripts.check_odoo_prod import (
    ProdOdooSettings,
    RequestCounter,
    build_client,
    describe,
    run,
    schema_report,
)

URL = "https://odoo.example.invalid"
KEY = "fake-api-key-123"
SETTINGS = ProdOdooSettings(url=URL, db="db", api_key=SecretStr(KEY), _env_file=None)  # type: ignore[call-arg]
WRITE_METHODS = ["create", "write", "unlink", "action_post", "button_draft", "copy", "message_post"]


@pytest.mark.parametrize("method", WRITE_METHODS)
@respx.mock(assert_all_called=False)
def test_write_methods_are_blocked_without_any_http_request(method, respx_mock):
    catch_all = respx_mock.route().mock(return_value=httpx.Response(200, json=[1]))
    counter = RequestCounter()
    with httpx.Client(event_hooks={"request": [counter]}) as http:
        odoo = build_client(SETTINGS, http)
        with pytest.raises(ReadOnlyViolationError, match=method):
            odoo.call("account.move", method, ids=[1], vals={"ref": "x"})
    assert counter.count == 0
    assert not catch_all.called


@pytest.mark.parametrize("method", sorted(ReadOnlyOdoo.READ_METHODS))
@respx.mock
def test_read_methods_reach_odoo(method):
    route = respx.post(f"{URL}/json/2/account.move/{method}").mock(
        return_value=httpx.Response(200, json=[])
    )
    with httpx.Client() as http:
        build_client(SETTINGS, http).call("account.move", method)
    assert route.called


@respx.mock
def test_full_check_prints_only_types_and_never_the_key(capsys):
    respx.post(f"{URL}/web/webclient/version_info").mock(
        return_value=httpx.Response(
            200, json={"result": {"server_version": "19.0+e", "server_version_info": [19, 0]}}
        )
    )
    respx.post(f"{URL}/json/2/account.move/search_count").mock(
        return_value=httpx.Response(200, json=42)
    )
    respx.post(f"{URL}/json/2/account.move/search_read").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "partner_id": [7, "Fornecedor Secreto"],
                    "ref": "FT SECRETA/1",
                    "invoice_date": "2026-12-01",
                    "amount_total": 123.45,
                    "currency_id": [1, "EUR"],
                    "state": "posted",
                }
            ],
        )
    )
    counter = RequestCounter()
    lines: list[str] = []
    with httpx.Client(event_hooks={"request": [counter]}) as http:
        assert run(SETTINGS, http, counter, lines) == 0
    text = "\n".join(lines)
    assert "19.0+e" in text
    assert "vendor bills (in_invoice): 42" in text
    assert "partner_id: many2one/list (len 2), filled" in text
    assert "amount_total: float, filled" in text
    assert "write blocked locally" in text
    assert "HTTP requests sent: 0" in text
    for secret in (KEY, "Fornecedor Secreto", "FT SECRETA", "123.45"):
        assert secret not in text


@respx.mock
def test_auth_error_shows_status_and_odoo_message_only():
    respx.post(f"{URL}/web/webclient/version_info").mock(
        return_value=httpx.Response(
            200, json={"result": {"server_version": "19.0", "server_version_info": [19]}}
        )
    )
    respx.post(f"{URL}/json/2/account.move/search_count").mock(
        return_value=httpx.Response(
            401, json={"name": "werkzeug.exceptions.Unauthorized", "message": "Invalid apikey"}
        )
    )
    with httpx.Client() as http, pytest.raises(Exception, match="HTTP 401") as info:
        run(SETTINGS, http, RequestCounter(), [])
    assert "Invalid apikey" in str(info.value)
    assert KEY not in str(info.value)


@pytest.mark.parametrize(
    ("value", "expected"), [(False, "empty"), ("", "empty"), (None, "empty"), ("x", "str, filled")]
)
def test_describe(value, expected):
    assert describe(value) == expected


def test_missing_settings():
    empty = ProdOdooSettings(_env_file=None)  # type: ignore[call-arg]
    assert empty.missing() == ["ODOO_PROD_URL", "ODOO_PROD_DB", "ODOO_PROD_API_KEY"]


class SchemaOdoo:
    def __init__(self):
        self.calls = []

    def call(self, model, method, ids=None, **params):
        self.calls.append((model, method))
        if method == "fields_get":
            spec = {
                "account.move": {
                    "move_type": {
                        "type": "selection",
                        "required": True,
                        "selection": [["in_invoice", "Vendor Bill"]],
                    },
                    "partner_id": {"type": "many2one", "relation": "res.partner"},
                    "ref": {"type": "char"},
                    "invoice_date": {"type": "date"},
                    "narration": {"type": "html"},
                    "invoice_line_ids": {"type": "one2many", "relation": "account.move.line"},
                    "journal_id": {"type": "many2one", "required": True},
                    "tag_ids": {"type": "many2many", "relation": "account.account.tag"},
                },
                "account.move.line": {
                    "name": {"type": "text"},
                    "quantity": {"type": "float"},
                    "price_unit": {"type": "float"},
                    "tax_ids": {"type": "many2many"},
                },
                "ir.attachment": {
                    "name": {"type": "char"},
                    "datas": {"type": "binary"},
                    "res_model": {"type": "char"},
                    "res_id": {"type": "many2one_reference", "readonly": True},
                },
                "res.partner": {
                    "name": {"type": "char"},
                    "is_company": {"type": "boolean"},
                    "vat": {"type": "char"},
                    "category_id": {"type": "many2many"},
                },
            }
            return spec[model]
        if method == "search_count":
            return 2
        if model == "account.tax":
            return [{"amount": 23.0, "amount_type": "percent", "price_include": False}]
        return [{"vat": "PT501234560"}, {"vat": "PT509876544"}]


def test_schema_report_flags_gaps_without_record_data():
    odoo = SchemaOdoo()
    text = "\n".join(schema_report(ReadOnlyOdoo(odoo)))
    assert "✓ move_type: selection, required" in text
    assert "required fields we do not send (need an Odoo default): journal_id" in text
    assert "move_type accepts in_invoice: True" in text
    assert "tag_ids → account.account.tag" in text
    assert "✗ mimetype: MISSING" in text
    assert "res_id: many2one_reference, READONLY" in text
    assert "purchase tax rates (1 taxes): 23% percent" in text
    assert "PT######### x2" in text
    assert "501234560" not in text
    assert {method for _model, method in odoo.calls} <= ReadOnlyOdoo.READ_METHODS
