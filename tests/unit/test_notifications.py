from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from receipt_flow.domain.models import ErrorReason
from receipt_flow.pipeline.notifications import (
    AlertContext,
    duplicate_notice,
    error_alert,
    format_eur,
    message_link,
    resolved_notice,
    to_plain_text,
)

MISSING = ErrorReason.MISSING_TOTAL


def test_message_links_only_for_supergroups():
    assert message_link(-1001234, 5) == "https://t.me/c/1234/5"
    assert message_link(-5429, 5) is None


def test_format_eur():
    assert format_eur(Decimal("1234.5")) == "1 234,50 €"


WHERE = AlertContext(
    chat_id=-5429, message_id=7, sender="Ana Silva",
    sent_at=datetime(2026, 12, 18, 15, 30, tzinfo=UTC),
    supplier_nif="501234560", total=Decimal("9.9"), document_number="FT A/1",
)  # fmt: skip


def test_error_alert_masks_nif_and_says_what_to_do():
    text = to_plain_text(error_alert(MISSING, WHERE))
    assert "Enviada por: Ana Silva · 18/12/2026 15:30" in text
    assert "Documento: FT A/1\nFornecedor: ******560\nTotal: 9,90 €" in text
    assert "Original: mensagem n.º 7" in text
    assert "➡️ Reenvie no grupo de faturas a fatura correta (ou uma foto mais legível)." in text
    assert text.endswith("↩️ Ou responda a este alerta com a fatura certa ou a correção.")
    assert "501234560" not in text


def test_error_alert_minimal_and_specific_next_step():
    where = AlertContext(chat_id=-1001, message_id=7, sender="", sent_at=WHERE.sent_at)
    text = error_alert(ErrorReason.FOREIGN_CURRENCY, where)
    assert "desconhecido" in text
    assert "Fornecedor" not in text
    assert "https://t.me/c/1/7" in text
    assert "valor pago em euros na legenda" in text


def test_duplicate_and_resolved_notices():
    assert "duplicada ignorada (FT A/1)" in to_plain_text(duplicate_notice(WHERE))
    assert "Erro resolvido" in resolved_notice(WHERE, certain=True)
    assert "provavelmente resolvido (confirmar)" in resolved_notice(WHERE, certain=False)


def test_alerts_are_telegram_html_with_escaped_values():
    where = replace(WHERE, sender="<Ana & Co>", document_number="FT <1>")
    text = error_alert(ErrorReason.MISSING_TOTAL, where)
    assert "<b>ERRO · Fatura não lançada</b>" in text
    assert "&lt;Ana &amp; Co&gt;" in text
    assert "FT &lt;1&gt;" in text
    assert "<Ana" not in text
    assert to_plain_text(text).startswith("🚨 ERRO · Fatura não lançada")
