"""User-facing texts (pt-PT) sent by the bot to the Telegram groups."""

from receipt_flow.domain.models import ErrorReason

_ASK_REPLY = "Por favor, responda a esta mensagem com a correção ou um novo documento."

ERROR_MESSAGES: dict[ErrorReason, str] = {
    ErrorReason.UNREADABLE: "Não consegui ler este documento.",
    ErrorReason.NOT_AN_INVOICE: "Este ficheiro não parece ser uma fatura ou recibo.",
    ErrorReason.MISSING_SUPPLIER: "Não consegui identificar o fornecedor (NIF ou nome).",
    ErrorReason.INVALID_SUPPLIER_NIF: "O NIF do fornecedor não é válido.",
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
    ErrorReason.PROCESSING_FAILED: (
        "Não foi possível processar este registo após várias tentativas."
    ),
}

_NO_REPLY_NEEDED = frozenset({ErrorReason.DUPLICATE})


def error_reply(reason: ErrorReason) -> str:
    """Reply posted under the original message.

    Args:
        reason: Why the record could not be posted.

    Returns:
        The text, asking for a correction when one makes sense.
    """
    text = ERROR_MESSAGES[reason]
    return text if reason in _NO_REPLY_NEEDED else f"⚠️ {text}\n{_ASK_REPLY}"
