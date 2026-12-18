import pytest

from receipt_flow.adapters.odoo import ReadOnlyOdoo, ReadOnlyViolationError
from receipt_flow.errors import OdooError
from scripts.odoo_discovery import anonymized_markdown, discover, vat_pattern


class FakeOdoo:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def call(self, model, method, ids=None, **params):
        self.calls.append((model, method))
        answer = self.answers.get((model, method))
        if isinstance(answer, Exception):
            raise answer
        return answer


ANSWERS = {
    ("account.move", "fields_get"): {
        "partner_id": {"type": "many2one", "required": False},
        "move_type": {"type": "selection", "required": True},
        "tag_ids": {"type": "many2many", "relation": "account.move.tag"},
    },
    ("account.move.line", "fields_get"): {"analytic_distribution": {"type": "json"}},
    ("account.account", "fields_get"): {"account_type": {"type": "selection"}},
    ("res.partner", "search_read"): [{"vat": "PT501234560"}, {"vat": "509876544"}, {"vat": "PT 1"}],
    ("account.journal", "search_read"): [{"id": 1, "name": "Compras Secretas", "code": "XYZ"}],
    ("account.tax", "search_read"): [
        {
            "id": 3,
            "name": "IVA 23% Nome Privado",
            "amount": 23.0,
            "amount_type": "percent",
            "price_include": False,
            "active": True,
        }
    ],
    ("account.account", "search_read"): OdooError("denied"),
    ("res.partner.category", "search_read"): [{"id": 1, "name": "Criado via Telegram"}],
    ("res.company", "search_read"): [{"id": 1, "name": "Empresa Privada", "vat": "PT501234560"}],
    ("account.analytic.account", "search_count"): 4,
    ("account.move", "search_count"): 2,
}


@pytest.mark.parametrize("method", ["create", "write", "unlink", "action_post", "button_draft"])
def test_only_read_methods_are_allowed(method):
    odoo = FakeOdoo({})
    with pytest.raises(ReadOnlyViolationError):
        ReadOnlyOdoo(odoo).call("account.move", method)
    assert odoo.calls == []


def test_vat_pattern_masks_digits():
    assert vat_pattern("PT 501234560") == "PT␣#########"


def test_markdown_is_anonymized():
    found = discover(ReadOnlyOdoo(FakeOdoo(ANSWERS)), 19)
    text = anonymized_markdown(found)
    for private in ("Compras Secretas", "XYZ", "Nome Privado", "Empresa Privada", "501234560"):
        assert private not in text
    assert "API: json-2" in text
    assert "- `move_type`" in text
    assert "`tag_ids` → `account.move.tag`" in text
    assert "23% (percent, price_include=False): 1" in text
    assert "`PT#########`: 1" in text
    assert "Expense accounts: not readable" in text
    assert "`Criado via Telegram` exists: True" in text
