from decimal import Decimal

from receipt_flow.domain.models import ErrorReason
from receipt_flow.pipeline.notifications import error_alert, format_eur, message_link

MISSING = ErrorReason.MISSING_TOTAL


def test_message_links_only_for_supergroups():
    assert message_link(-1001234, 5) == "https://t.me/c/1234/5"
    assert message_link(-5429, 5) is None


def test_format_eur():
    assert format_eur(Decimal("1234.5")) == "1 234,50 €"


def test_error_alert_masks_nif():
    text = error_alert(
        MISSING, chat_id=-5429, message_id=7, supplier_nif="501234560", total=Decimal("9.9")
    )
    assert "Fornecedor: ******560 · Total: 9,90 €" in text
    assert "Mensagem n.º 7 no grupo de faturas" in text
    plain = error_alert(MISSING, chat_id=-1001, message_id=7, supplier_nif=None, total=None)
    assert "Fornecedor" not in plain
