"""User-facing texts (pt-PT) sent by the bot to the Telegram groups."""

from decimal import Decimal

from receipt_flow.domain.models import ErrorReason
from receipt_flow.domain.nif import mask_nif

_ASK_REPLY = "Por favor, responda a esta mensagem com a correção ou um novo documento."

ERROR_MESSAGES: dict[ErrorReason, str] = {
    ErrorReason.UNREADABLE: "Não consegui ler este documento.",
    ErrorReason.NOT_AN_INVOICE: "Este ficheiro não parece ser uma fatura ou recibo.",
    ErrorReason.MISSING_SUPPLIER: "Não consegui identificar o fornecedor (NIF ou nome).",
    ErrorReason.INVALID_SUPPLIER_NIF: "O NIF / número de IVA do fornecedor não é válido.",
    ErrorReason.MISSING_BUYER_NIF: "A fatura não tem o NIF da empresa.",
    ErrorReason.INVALID_BUYER_NIF: "O NIF da empresa na fatura não é válido.",
    ErrorReason.MISSING_DATE: "Não encontrei a data da fatura.",
    ErrorReason.DATE_IN_FUTURE: "A data da fatura está no futuro.",
    ErrorReason.DATE_TOO_OLD: "A fatura é demasiado antiga para ser lançada automaticamente.",
    ErrorReason.MISSING_TOTAL: "Não encontrei o valor total.",
    ErrorReason.MISSING_VAT: "Não encontrei o IVA.",
    ErrorReason.UNKNOWN_VAT_RATE: "A taxa de IVA não corresponde a nenhuma taxa configurada.",
    ErrorReason.TOTALS_MISMATCH: "Os valores não batem certo (base + IVA ≠ total).",
    ErrorReason.CONFLICTING_VALUES: "Li valores diferentes no mesmo documento.",
    ErrorReason.DUPLICATE: "Esta fatura já foi lançada anteriormente.",
    ErrorReason.TEXT_ONLY: "Recebi a descrição da compra, mas falta a fatura.",
    ErrorReason.FOREIGN_CURRENCY: "A fatura não está em euros.",
    ErrorReason.FOREIGN_VAT_CHARGED: (
        "Fatura estrangeira com IVA de outro país: vai ser lançada manualmente."
    ),
    ErrorReason.PROCESSING_FAILED: (
        "Não foi possível processar este registo após várias tentativas."
    ),
}

_NO_REPLY_NEEDED = frozenset({ErrorReason.DUPLICATE, ErrorReason.FOREIGN_VAT_CHARGED})
_CUSTOM_ASK: dict[ErrorReason, str] = {
    ErrorReason.FOREIGN_CURRENCY: (
        "Por favor, responda a esta mensagem com o valor efetivamente pago em euros "
        "(ex.: «pago 45,90€»)."
    ),
}


def error_reply(reason: ErrorReason) -> str:
    """Reply posted under the original message.

    Args:
        reason: Why the record could not be posted.

    Returns:
        The text, asking for a correction when one makes sense.
    """
    text = ERROR_MESSAGES[reason]
    if reason in _NO_REPLY_NEEDED:
        return text
    return f"⚠️ {text}\n{_CUSTOM_ASK.get(reason, _ASK_REPLY)}"


def message_link(chat_id: int, message_id: int) -> str | None:
    """Link to a message in a supergroup (``-100…`` ids); basic groups have no links."""
    prefix = "-100"
    text = str(chat_id)
    if not text.startswith(prefix):
        return None
    return f"https://t.me/c/{text.removeprefix(prefix)}/{message_id}"


def error_alert(
    reason: ErrorReason,
    *,
    chat_id: int,
    message_id: int,
    supplier_nif: str | None,
    total: Decimal | None,
) -> str:
    """Alert for the errors group, sent as soon as an error is found (NIF masked)."""
    lines = ["🚨 Erro numa fatura", f"Motivo: {ERROR_MESSAGES[reason]}"]
    details = []
    if supplier_nif:
        details.append(f"Fornecedor: {mask_nif(supplier_nif)}")
    if total is not None:
        details.append(f"Total: {format_eur(total)}")
    if details:
        lines.append(" · ".join(details))
    link = message_link(chat_id, message_id)
    lines.append(f"Mensagem: {link}" if link else f"Mensagem n.º {message_id} no grupo de faturas")
    return "\n".join(lines)


def format_eur(amount: Decimal) -> str:
    """``1234.5`` → ``1 234,50 €`` (pt-PT)."""
    text = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{text} €"
