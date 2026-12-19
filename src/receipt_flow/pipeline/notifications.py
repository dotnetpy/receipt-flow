"""User-facing texts (pt-PT) sent by the bot to the Telegram groups."""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from html import escape, unescape
from zoneinfo import ZoneInfo

from receipt_flow.domain.models import ErrorReason
from receipt_flow.domain.nif import mask_nif

LISBON = ZoneInfo("Europe/Lisbon")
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
    ErrorReason.UNSUPPORTED_FILE: "Este tipo de ficheiro não é uma fatura (use PDF ou imagem).",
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
    return f"🚨 <b>ERRO:</b> {escape(text)}\n{escape(_CUSTOM_ASK.get(reason, _ASK_REPLY))}"


def message_link(chat_id: int, message_id: int) -> str | None:
    """Link to a message in a supergroup (``-100…`` ids); basic groups have no links."""
    prefix = "-100"
    text = str(chat_id)
    if not text.startswith(prefix):
        return None
    return f"https://t.me/c/{text.removeprefix(prefix)}/{message_id}"


_RESEND = "➡️ Reenvie no grupo de faturas a fatura correta (ou uma foto mais legível)."
_NEXT_STEP: dict[ErrorReason, str] = {
    ErrorReason.FOREIGN_CURRENCY: (
        "➡️ Reenvie a fatura no grupo de faturas com o valor pago em euros na legenda "
        "(ex.: «pago 45,90€»)."
    ),
    ErrorReason.FOREIGN_VAT_CHARGED: "➡️ Lançar manualmente no Odoo (não é preciso reenviar).",
    ErrorReason.DATE_TOO_OLD: "➡️ Lançar manualmente no Odoo (não é preciso reenviar).",
    ErrorReason.TEXT_ONLY: "➡️ Envie a fatura (foto ou PDF) no grupo de faturas.",
    ErrorReason.MISSING_BUYER_NIF: (
        "➡️ Peça ao fornecedor uma fatura com o NIF da empresa e envie-a no grupo de faturas."
    ),
    ErrorReason.INVALID_BUYER_NIF: (
        "➡️ Peça ao fornecedor uma fatura com o NIF da empresa e envie-a no grupo de faturas."
    ),
    ErrorReason.PROCESSING_FAILED: (
        "➡️ Reenvie no grupo de faturas; se voltar a falhar, lançar manualmente."
    ),
}


@dataclass(frozen=True, slots=True)
class AlertContext:
    """Where the failed submission is, so people can find it without a link."""

    chat_id: int
    message_id: int
    sender: str
    sent_at: datetime
    supplier_nif: str | None = None
    total: Decimal | None = None
    document_number: str | None = None
    file_name: str | None = None


def error_alert(reason: ErrorReason, where: AlertContext, tz: ZoneInfo = LISBON) -> str:
    """Alert for the errors group (Telegram HTML, NIF masked), with the next step."""
    local = where.sent_at.astimezone(tz).strftime("%d/%m/%Y %H:%M")
    lines = [
        "🚨 <b>ERRO · Fatura não lançada</b>",
        f"<b>Motivo:</b> {escape(ERROR_MESSAGES[reason])}",
        f"<b>Enviada por:</b> {escape(where.sender or 'desconhecido')} · {local}",
    ]
    if where.file_name:
        lines.append(f"<b>Ficheiro:</b> {escape(where.file_name)}")
    if where.document_number:
        lines.append(f"<b>Documento:</b> {escape(where.document_number)}")
    if where.supplier_nif:
        lines.append(f"<b>Fornecedor:</b> {mask_nif(where.supplier_nif)}")
    if where.total is not None:
        lines.append(f"<b>Total:</b> {format_eur(where.total)}")
    link = message_link(where.chat_id, where.message_id)
    lines.append(
        f'<b>Original:</b> <a href="{link}">abrir a fatura enviada</a>'
        if link
        else f"<b>Original:</b> mensagem n.º {where.message_id}"
    )
    lines.append(f"\n<i>{escape(_NEXT_STEP.get(reason, _RESEND))}</i>")
    lines.append("↩️ <i>Ou responda a este alerta com a fatura certa ou a correção.</i>")
    return "\n".join(lines)


def duplicate_notice(where: AlertContext, tz: ZoneInfo = LISBON) -> str:
    """Information for the errors group: a resent invoice was ignored (Telegram HTML)."""
    local = where.sent_at.astimezone(tz).strftime("%d/%m/%Y %H:%M")
    number = f" ({escape(where.document_number)})" if where.document_number else ""
    return (
        "ℹ️ <b>INFO · Fatura duplicada ignorada</b>"  # noqa: RUF001 - emoji
        f"{number}\nEnviada por {escape(where.sender or 'desconhecido')} · {local}: "
        "já tinha sido lançada."
    )


def unsupported_notice(where: AlertContext, file_name: str, tz: ZoneInfo = LISBON) -> str:
    """Errors group: a file that cannot be an invoice was received and ignored."""
    local = where.sent_at.astimezone(tz).strftime("%d/%m/%Y %H:%M")
    return (
        "ℹ️ <b>INFO · Ficheiro ignorado</b>"  # noqa: RUF001 - emoji
        f"\n{escape(file_name)}, enviado por {escape(where.sender or 'desconhecido')} · {local}: "
        "não é PDF nem imagem, por isso não foi analisado."
    )


def resolved_notice(where: AlertContext, *, certain: bool) -> str:
    """Errors group: an earlier error was fixed by a new submission (Telegram HTML)."""
    state = "Erro resolvido" if certain else "Erro provavelmente resolvido (confirmar)"
    return (
        f"✅ <b>RESOLVIDO · {state}</b>\n"
        f"A fatura enviada por {escape(where.sender or 'desconhecido')} "
        f"(mensagem n.º {where.message_id}) foi reenviada e lançada."
    )


def to_plain_text(text: str) -> str:
    """Telegram HTML → plain text (terminal output, logs-free previews)."""
    return unescape(re.sub(r"<[^>]+>", "", text))


def format_eur(amount: Decimal) -> str:
    """``1234.5`` → ``1 234,50 €`` (pt-PT)."""
    text = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{text} €"
