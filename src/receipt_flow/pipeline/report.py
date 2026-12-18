"""Daily report for the errors group (brief §8.6): pt-PT summary + XLSX.

Sent even with zero errors so the group sees the pipeline is alive (heartbeat).
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook

from receipt_flow.domain.models import MessageStatus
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


def day_totals(runs: list[RunSummary]) -> RunSummary:
    """Sum the runs of one day (frequent schedules run many times a day)."""
    first = min(runs, key=lambda r: r.started_at)
    sources: dict[str, int] = {}
    for run in runs:
        for source, count in run.by_source.items():
            sources[source] = sources.get(source, 0) + count
    return RunSummary(
        run_id=first.run_id,
        started_at=first.started_at,
        finished_at=max(r.finished_at for r in runs),
        groups=sum(r.groups for r in runs),
        posted=sum(r.posted for r in runs),
        errors=sum(r.errors for r in runs),
        ignored=sum(r.ignored for r in runs),
        deferred=runs[-1].deferred,  # still waiting now, not summed
        by_source=sources,
        resolved=sum(r.resolved for r in runs),
    )


def build_report(
    run: RunSummary,
    unresolved: list[PipelineError],
    now: datetime,
    tz: ZoneInfo = LISBON,
    *,
    received: Counter[MessageStatus] | None = None,
    waiting: int = 0,
) -> DailyReport:
    """Render the summary message and the XLSX of open errors.

    Args:
        run: Totals of the day's runs (see :func:`day_totals`).
        unresolved: Errors still open or resubmitted.
        tz: Team timezone for the date shown and error ages.
        received: Status of every message received today (reconciliation).
        waiting: Messages of any day still waiting for a run.
        now: Current time (tz-aware).

    Returns:
        The report.
    """
    today = now.astimezone(tz).date()
    ages = [(today - error.created_at.astimezone(tz).date()).days for error in unresolved]
    new = sum(1 for age in ages if age == 0)
    lines = [
        f"📊 <b>RELATÓRIO DIÁRIO · {today:%d/%m/%Y}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"Faturas processadas hoje: {run.posted + run.errors + run.ignored}",
        f"  ✅ lançadas (rascunho): {run.posted}",
        f"  🚨 com erro: {run.errors}",
        f"  ℹ️ ignoradas (duplicadas): {run.ignored}",  # noqa: RUF001 - emoji
        f"Novos erros: {new}",
        f"Erros em aberto: {len(unresolved)}"
        + (f" (o mais antigo tem {max(ages)} dias)" if ages else ""),
        f"Resolvidos hoje: {run.resolved}",
    ]
    if run.deferred:
        lines.append(f"Adiados para amanhã (quota esgotada): {run.deferred}")
    if received is not None:
        lines += _reconciliation(received, waiting)
    return DailyReport(today, "\n".join(lines), _xlsx(unresolved, ages))


def _reconciliation(received: Counter[MessageStatus], waiting: int) -> list[str]:
    """Every message received today must have an outcome: say so, or say what waits."""
    total = sum(received.values())
    pending = received[MessageStatus.PENDING] + received[MessageStatus.RETRY]
    lines = [
        "",
        f"📨 Mensagens recebidas hoje: {total}",
        f"  ✅ lançadas: {received[MessageStatus.POSTED]}"
        f" · 🚨 com erro: {received[MessageStatus.ERROR]}"
        f" · ℹ️ ignoradas: {received[MessageStatus.IGNORED]}"  # noqa: RUF001 - emoji
        f" · ⏳ a aguardar: {pending}",
    ]
    if waiting:
        lines.append(
            f"⚠️ {waiting} mensagem(ns) ainda por verificar: nova tentativa automática; "
            "ao fim de 24 h passam a erro."
        )
    else:
        lines.append("✅ Todas as mensagens recebidas foram verificadas.")
    return lines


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
