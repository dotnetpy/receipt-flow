import json
import xmlrpc.client
from datetime import date
from decimal import Decimal

import httpx
import pytest
import respx

from receipt_flow.adapters.odoo import OdooJson2Client, OdooXmlRpcClient, detect_major_version
from receipt_flow.config import AppEnv
from receipt_flow.errors import OdooError, ProductionWriteError, TransientError
from receipt_flow.pipeline.records import BillDraft, BillLine

URL = "https://odoo.example.invalid"


def json2(app_env=AppEnv.TEST, odoo_env=AppEnv.TEST, client=None) -> OdooJson2Client:
    return OdooJson2Client(
        base_url=URL + "/", api_key="key", database="db", client=client or httpx.Client(),
        app_env=app_env, odoo_env=odoo_env, sleep=lambda _: None,
    )  # fmt: skip


def body(route) -> dict:
    return json.loads(route.calls.last.request.content)


@respx.mock
def test_json2_sends_bearer_and_database():
    route = respx.post(f"{URL}/json/2/account.tax/search_read").mock(
        return_value=httpx.Response(200, json=[{"id": 3, "name": "IVA 23%", "amount": 23.0}])
    )
    (tax,) = json2().purchase_taxes()
    assert (tax.tax_id, tax.rate) == (3, Decimal("23.0"))
    request = route.calls.last.request
    assert request.headers["Authorization"] == "bearer key"
    assert request.headers["X-Odoo-Database"] == "db"
    assert ["type_tax_use", "=", "purchase"] in body(route)["domain"]


@respx.mock
def test_find_partner_by_nif_both_forms():
    route = respx.post(f"{URL}/json/2/res.partner/search").mock(
        return_value=httpx.Response(200, json=[42])
    )
    assert json2().find_partner("PT501234560", "Loja") == 42
    assert route.call_count == 1
    assert body(route)["domain"] == [["vat", "in", ["PT501234560", "501234560"]]]


@respx.mock
def test_find_partner_none():
    assert json2().find_partner(None, None) is None


@respx.mock
def test_create_partner_reuses_tag():
    respx.post(f"{URL}/json/2/res.partner.category/search").mock(
        return_value=httpx.Response(200, json=[7])
    )
    route = respx.post(f"{URL}/json/2/res.partner/create").mock(
        return_value=httpx.Response(200, json=[11])
    )
    assert json2().create_partner("501234560", "Loja") == 11
    (vals,) = body(route)["vals_list"]
    assert vals == {
        "name": "Loja",
        "is_company": True,
        "vat": "PT501234560",
        "category_id": [[4, 7]],
    }


@respx.mock
def test_create_partner_creates_missing_tag():
    respx.post(f"{URL}/json/2/res.partner.category/search").mock(
        return_value=httpx.Response(200, json=[])
    )
    tag = respx.post(f"{URL}/json/2/res.partner.category/create").mock(
        return_value=httpx.Response(200, json=[8])
    )
    respx.post(f"{URL}/json/2/res.partner/create").mock(return_value=httpx.Response(200, json=[12]))
    json2().create_partner("501234560", "Loja")
    assert body(tag)["vals_list"] == [{"name": "Criado via Telegram"}]


@respx.mock
def test_bill_exists():
    respx.post(f"{URL}/json/2/account.move/search_count").mock(
        return_value=httpx.Response(200, json=1)
    )
    assert json2().bill_exists(1, "FT A/1")


DRAFT = BillDraft(
    partner_id=5, reference="FT A/1", invoice_date=date(2024, 6, 1),
    lines=(BillLine("Compra", Decimal("10.00"), (3,)),), note="nota",
    attachment_name="a.pdf", attachment=b"%PDF", attachment_mime="application/pdf",
    tags=("Sem documento",),
)  # fmt: skip


@respx.mock
def test_create_draft_bill_with_attachment():
    respx.post(f"{URL}/json/2/ir.attachment/fields_get").mock(
        return_value=httpx.Response(200, json={"datas": {}})
    )
    move = respx.post(f"{URL}/json/2/account.move/create").mock(
        return_value=httpx.Response(200, json=[99])
    )
    attachment = respx.post(f"{URL}/json/2/ir.attachment/create").mock(
        return_value=httpx.Response(200, json=[1])
    )
    assert json2().create_draft_bill(DRAFT) == 99
    (vals,) = body(move)["vals_list"]
    assert vals["move_type"] == "in_invoice"
    assert vals["invoice_line_ids"] == [
        [0, 0, {"name": "Compra", "quantity": 1, "price_unit": 10.0, "tax_ids": [[6, 0, [3]]]}]
    ]
    assert vals["narration"].endswith("Etiquetas: Sem documento")
    (att,) = body(attachment)["vals_list"]
    assert (att["res_model"], att["res_id"], att["datas"]) == ("account.move", 99, "JVBERg==")


@pytest.mark.parametrize("method", ["create", "write", "unlink"])
def test_production_writes_need_app_env_prod(method):
    with pytest.raises(ProductionWriteError):
        json2(odoo_env=AppEnv.PROD).call("res.partner", method, vals_list=[])


@respx.mock
def test_production_reads_are_allowed_and_prod_app_can_write():
    respx.post(f"{URL}/json/2/res.partner/search").mock(return_value=httpx.Response(200, json=[]))
    assert json2(odoo_env=AppEnv.PROD).find_partner("501234560", None) is None
    respx.post(f"{URL}/json/2/account.move/create").mock(return_value=httpx.Response(200, json=[1]))
    no_attachment = BillDraft(5, "r", date(2024, 1, 1), (), "n")
    assert json2(app_env=AppEnv.PROD, odoo_env=AppEnv.PROD).create_draft_bill(no_attachment) == 1


@respx.mock
def test_json2_errors():
    respx.post(f"{URL}/json/2/res.partner/search").mock(
        return_value=httpx.Response(403, json={"name": "odoo.exceptions.AccessError"})
    )
    with pytest.raises(OdooError, match=r"HTTP 403 odoo\.exceptions\.AccessError"):
        json2().find_partner("501234560", None)
    respx.post(f"{URL}/json/2/account.tax/search_read").mock(
        return_value=httpx.Response(400, text="x")
    )
    with pytest.raises(OdooError, match="HTTP 400"):
        json2().purchase_taxes()


@respx.mock
def test_detect_version():
    respx.post(f"{URL}/web/webclient/version_info").mock(
        return_value=httpx.Response(200, json={"result": {"server_version_info": [19, 0, 0]}})
    )
    with httpx.Client() as client:
        assert detect_major_version(URL, client) == 19


@respx.mock
def test_detect_version_failure():
    respx.post(f"{URL}/web/webclient/version_info").mock(return_value=httpx.Response(200, json={}))
    with httpx.Client() as client, pytest.raises(OdooError):
        detect_major_version(URL, client)


class FakeProxy:
    def __init__(self, uid=2, result=None, error=None):
        self.uid, self.result, self.error, self.calls = uid, result, error, []

    def authenticate(self, *args):
        return self.uid

    def execute_kw(self, *args):
        self.calls.append(args)
        if self.error:
            raise self.error
        return self.result


def xmlrpc_client(proxy: FakeProxy) -> OdooXmlRpcClient:
    return OdooXmlRpcClient(
        base_url=URL, database="db", username="bot", api_key="key",
        app_env=AppEnv.TEST, odoo_env=AppEnv.TEST, proxy_factory=lambda _url: proxy,
    )  # fmt: skip


def test_xmlrpc_calls_execute_kw():
    proxy = FakeProxy(result=[5])
    assert xmlrpc_client(proxy).find_partner("501234560", None) == 5
    db, uid, key, model, method, args, kwargs = proxy.calls[0]
    assert (db, uid, key, model, method, args) == ("db", 2, "key", "res.partner", "search", [])
    assert kwargs["limit"] == 1


def test_xmlrpc_passes_ids_positionally():
    proxy = FakeProxy(result=True)
    xmlrpc_client(proxy).call("account.move", "read", ids=[1, 2], fields=["id"])
    assert proxy.calls[0][5] == [[1, 2]]


def test_xmlrpc_failed_login():
    with pytest.raises(OdooError, match="authentication"):
        xmlrpc_client(FakeProxy(uid=False)).purchase_taxes()


def test_xmlrpc_fault_and_network():
    fault = xmlrpc.client.Fault(1, "Traceback...\nAccessError: denied")
    with pytest.raises(OdooError, match="AccessError: denied"):
        xmlrpc_client(FakeProxy(error=fault)).purchase_taxes()
    with pytest.raises(TransientError):
        xmlrpc_client(FakeProxy(error=ConnectionRefusedError())).purchase_taxes()


@respx.mock
def test_foreign_partner_lookup_and_creation():
    search = respx.post(f"{URL}/json/2/res.partner/search").mock(
        return_value=httpx.Response(200, json=[])
    )
    assert json2().find_partner("IE 1234567QH", None) is None
    assert body(search)["domain"] == [["vat", "in", ["IE1234567QH"]]]
    respx.post(f"{URL}/json/2/res.partner.category/search").mock(
        return_value=httpx.Response(200, json=[7])
    )
    create = respx.post(f"{URL}/json/2/res.partner/create").mock(
        return_value=httpx.Response(200, json=[3])
    )
    json2().create_partner("GB123456789", "UK Ltd")
    assert body(create)["vals_list"][0]["vat"] == "GB123456789"


@respx.mock
def test_invalid_vat_is_neither_searched_nor_created():
    respx.post(f"{URL}/json/2/res.partner.category/search").mock(
        return_value=httpx.Response(200, json=[7])
    )
    assert json2().find_partner("not-a-vat", None) is None
    with pytest.raises(OdooError, match="valid VAT"):
        json2().create_partner("not-a-vat", "X")


@pytest.mark.parametrize(
    ("value", "major"), [(19, 19), ("19", 19), ("saas~20", 20), ("saas~18.4", 18)]
)
def test_parse_major_version(value, major):
    from receipt_flow.adapters.odoo import parse_major_version  # noqa: PLC0415

    assert parse_major_version(value) == major


def test_parse_major_version_rejects_garbage():
    from receipt_flow.adapters.odoo import parse_major_version  # noqa: PLC0415

    with pytest.raises(OdooError, match="unrecognised"):
        parse_major_version("master")


@respx.mock
def test_known_vat_not_in_odoo_never_falls_back_to_name():
    search = respx.post(f"{URL}/json/2/res.partner/search").mock(
        return_value=httpx.Response(200, json=[])
    )
    assert json2().find_partner("501234560", "Some Name") is None
    assert search.call_count == 1
    assert body(search)["domain"][0][0] == "vat"


@respx.mock
def test_name_lookup_only_without_vat():
    search = respx.post(f"{URL}/json/2/res.partner/search").mock(
        return_value=httpx.Response(200, json=[9])
    )
    assert json2().find_partner(None, "Loja") == 9
    assert body(search)["domain"] == [["name", "=ilike", "Loja"]]


def _draft():
    from datetime import date  # noqa: PLC0415
    from decimal import Decimal  # noqa: PLC0415

    from receipt_flow.pipeline.records import BillDraft, BillLine  # noqa: PLC0415

    return BillDraft(
        partner_id=5, reference="FT 1", invoice_date=date(2026, 12, 1),
        lines=(BillLine("Compra", Decimal(10), (3,)),), note="n",
        attachment_name="fatura", attachment=b"%PDF", attachment_mime="application/pdf",
    )  # fmt: skip


@pytest.mark.parametrize(("fields", "content"), [({"datas": {}}, "datas"), ({"raw": {}}, "raw")])
@respx.mock
def test_attachment_without_mimetype_and_with_extension(fields, content):
    respx.post(f"{URL}/json/2/ir.attachment/fields_get").mock(
        return_value=httpx.Response(200, json=fields)
    )
    respx.post(f"{URL}/json/2/account.move/create").mock(return_value=httpx.Response(200, json=[7]))
    attach = respx.post(f"{URL}/json/2/ir.attachment/create").mock(
        return_value=httpx.Response(200, json=[1])
    )
    assert json2().create_draft_bill(_draft()) == 7
    vals = body(attach)["vals_list"][0]
    assert "mimetype" not in vals
    assert vals["name"] == "fatura.pdf"
    assert vals[content] == "JVBERg=="


@respx.mock
def test_failed_attachment_removes_the_fresh_draft():
    respx.post(f"{URL}/json/2/ir.attachment/fields_get").mock(
        return_value=httpx.Response(200, json={"raw": {}})
    )
    respx.post(f"{URL}/json/2/account.move/create").mock(return_value=httpx.Response(200, json=[7]))
    respx.post(f"{URL}/json/2/ir.attachment/create").mock(
        return_value=httpx.Response(400, json={"name": "builtins.AssertionError", "message": "x"})
    )
    unlink = respx.post(f"{URL}/json/2/account.move/unlink").mock(
        return_value=httpx.Response(200, json=True)
    )
    with pytest.raises(OdooError):
        json2().create_draft_bill(_draft())
    assert body(unlink)["ids"] == [7]
