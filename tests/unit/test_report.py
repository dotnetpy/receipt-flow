from datetime import UTC, datetime, timedelta
from io import BytesIO

from openpyxl import load_workbook

from receipt_flow.domain.models import ErrorReason, ErrorStatus
from receipt_flow.pipeline.notifications import ERROR_MESSAGES, error_reply
from receipt_flow.pipeline.records import PipelineError, RunSummary
from receipt_flow.pipeline.report import build_report, day_totals, message_link

NOW = datetime(2024, 6, 30, 20, tzinfo=UTC)
RUN = RunSummary("r", NOW, NOW, posted=3)


def error(message_id: int, age_days: int) -> PipelineError:
    created = NOW - timedelta(days=age_days)
    return PipelineError(
        -1001234567890, message_id, (message_id,), 1, ErrorReason.MISSING_TOTAL,
        ErrorStatus.OPEN, created, created,
    )  # fmt: skip


def rows(xlsx: bytes) -> list[tuple]:
    sheet = load_workbook(BytesIO(xlsx)).active
    assert sheet is not None
    return list(sheet.iter_rows(values_only=True))


def test_heartbeat_with_zero_errors():
    report = build_report(RUN, [], NOW)
    assert "RELATÓRIO DIÁRIO · 30/06/2024" in report.text
    assert "Erros em aberto: 0\n" in report.text
    assert report.filename == "relatorio-2024-06-30.xlsx"
    assert len(rows(report.xlsx)) == 1


def test_counts_new_open_and_oldest():
    report = build_report(
        RunSummary("r", NOW, NOW, deferred=2, resolved=1), [error(1, 0), error(2, 4)], NOW
    )
    assert "Novos erros: 1" in report.text
    assert "Erros em aberto: 2 (o mais antigo tem 4 dias)" in report.text
    assert "Resolvidos hoje: 1" in report.text
    assert "Adiados para amanhã (quota esgotada): 2" in report.text
    third = rows(report.xlsx)[2]
    assert third[:4] == (2, ERROR_MESSAGES[ErrorReason.MISSING_TOTAL], "OPEN", 4)
    assert third[5] == "https://t.me/c/1234567890/2"


def test_message_link_only_for_supergroups():
    assert message_link(-1001234567890, 5) == "https://t.me/c/1234567890/5"
    assert message_link(-12345, 5) == ""


def test_every_reason_has_a_pt_message():
    assert set(ERROR_MESSAGES) == set(ErrorReason)


def test_replies_ask_for_correction_except_duplicates():
    assert "responda a esta mensagem" in error_reply(ErrorReason.MISSING_TOTAL)
    assert "responda" not in error_reply(ErrorReason.DUPLICATE)


def test_day_totals_sum_every_run():
    runs = [
        RunSummary("a", NOW, NOW, groups=4, posted=2, errors=1, ignored=1, by_source={"qr": 2}),
        RunSummary("b", NOW, NOW, groups=2, posted=1, errors=2, resolved=1, by_source={"qr": 1}),
    ]
    total = day_totals(runs)
    assert (total.posted, total.errors, total.ignored, total.resolved) == (3, 3, 1, 1)
    assert total.by_source == {"qr": 3}
    text = build_report(total, [], NOW).text
    assert "Faturas processadas hoje: 7" in text
    assert "lançadas (rascunho): 3" in text
