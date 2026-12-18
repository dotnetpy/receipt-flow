"""Daily report for the errors group (brief §8.6): pt-PT summary + XLSX.

Sent even with zero errors so the group sees the pipeline is alive (heartbeat).
"""

from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook

from receipt_flow.pipeline.notifications import ERROR_MESSAGES
from receipt_flow.pipeline.records import PipelineError, RunSummary

LISBON = ZoneInfo("Europe/Lisbon")
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HEADERS = ("Mensagem", "Motivo", "Estado", "Dias em aberto", "Criado em", "Ligação")


@dataclass(frozen=True, slots=True)
class DailyReport:
    """Rendered report."""

    business_date: date
    text: str
    xlsx: bytes

    @property
    def filename(self) -> str:
        """File name for the XLSX attachment."""
        return f"relatorio-{self.business_date.isoformat()}.xlsx"


def message_link(chat_id: int, message_id: int) -> str:
    """Link to a message in a private supergroup, or ``""`` when not applicable."""
    text = str(chat_id)
    return f"https://t.me/c/{text[4:]}/{message_id}" if text.startswith("-100") else ""


def build_report(
    run: RunSummary, unresolved: list[PipelineError], resolved_today: int, now: datetime
) -> DailyReport:
    """Render the summary message and the XLSX of open errors.

    Args:
        run: Metrics of the run that just finished.
        unresolved: Errors still open or resubmitted.
        resolved_today: Errors resolved during the run.
        now: Current time (tz-aware).

    Returns:
        The report.
    """
    today = now.astimezone(LISBON).date()
    ages = [(today - error.created_at.astimezone(LISBON).date()).days for error in unresolved]
    new = sum(1 for age in ages if age == 0)
    lines = [
        f"📊 <b>RELATÓRIO DIÁRIO · {today:%d/%m/%Y}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"Faturas lançadas (rascunho): {run.posted}",
        f"Novos erros: {new}",
        f"Erros em aberto: {len(unresolved)}"
        + (f" (o mais antigo tem {max(ages)} dias)" if ages else ""),
        f"Resolvidos hoje: {resolved_today}",
    ]
    if run.deferred:
        lines.append(f"Adiados para amanhã (quota esgotada): {run.deferred}")
    return DailyReport(today, "\n".join(lines), _xlsx(unresolved, ages))


def _xlsx(unresolved: list[PipelineError], ages: list[int]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    if sheet is None:  # pragma: no cover - a new workbook always has an active sheet
        msg = "workbook without a sheet"
        raise RuntimeError(msg)
    sheet.title = "Erros em aberto"
    sheet.append(HEADERS)
    for error, age in zip(unresolved, ages, strict=True):
        sheet.append(
            (
                error.message_id,
                ERROR_MESSAGES[error.reason],
                error.status.value,
                age,
                error.created_at.astimezone(LISBON).strftime("%Y-%m-%d %H:%M"),
                message_link(error.chat_id, error.message_id),
            )
        )
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
