"""Daily processing run (brief §8.2-§8.6).

Takes every pending message, groups and classifies them, runs the extraction cascade,
validates, and posts draft bills to Odoo. Data errors are reported as replies in the
group; transient failures are retried on later runs; quota exhaustion defers the record
to the next run without counting as a failure. Every run ends with the daily report.

Idempotency: messages leave ``PENDING`` only after their outcome is stored, and bills
are checked against posted keys and Odoo before creation, so re-running is safe.
"""

import hashlib
import json
import logging
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum, auto
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

from receipt_flow.domain.models import (
    DocumentKind,
    ErrorReason,
    ErrorStatus,
    ExtractedField,
    ExtractionSource,
    MergeResult,
    MessageStatus,
    ReceiptData,
    SupplyType,
    ValidationIssue,
)
from receipt_flow.domain.nif import mask_nif
from receipt_flow.domain.policies import (
    MissingBuyerNifPolicy,
    ProcessingPolicies,
    TextOnlyPolicy,
)
from receipt_flow.domain.validation import (
    BOOKING_CURRENCY,
    ValidationSettings,
    duplicate_keys,
    supplier_regime,
    validate_receipt,
)
from receipt_flow.domain.vat_id import TaxRegime, parse_vat_id
from receipt_flow.errors import (
    ConfigError,
    ExtractionError,
    OdooError,
    QuotaExceededError,
    ReceiptFlowError,
    TransientError,
    ValidationError,
)
from receipt_flow.extraction.cascade import CascadeResult, ExtractionCascade
from receipt_flow.extraction.text_rules import LIKELY, extract_from_text
from receipt_flow.pipeline.bills import TaxMap, build_lines
from receipt_flow.pipeline.classify import classify
from receipt_flow.pipeline.grouping import MessageGroup, group_messages
from receipt_flow.pipeline.notifications import (
    AlertContext,
    duplicate_notice,
    error_alert,
    error_reply,
    resolved_notice,
    unsupported_notice,
)
from receipt_flow.pipeline.records import (
    BillDraft,
    IngestedMessage,
    PipelineError,
    PurchaseTax,
    RunSummary,
)
from receipt_flow.pipeline.report import LISBON, XLSX_MIME, build_report, day_totals, message_link
from receipt_flow.ports import (
    Accounting,
    ErrorStore,
    FileStore,
    MessageStore,
    Messenger,
    PostedStore,
    RunStore,
)

logger = logging.getLogger(__name__)

TAG_TELEGRAM = "Criado via Telegram"
TAG_NO_DOCUMENT = "Sem documento"
TAG_NO_BUYER_NIF = "Sem NIF do adquirente"
TAG_REVIEW_SUPPLY = "Rever: bens ou serviços (intracomunitária)"
# Reply values must be explicit (not the message-date fallback) to override a document.
CORRECTION_CONFIDENCE = LIKELY
SIMILAR_TOTAL_RATIO = Decimal("0.01")

TELEGRAM_CAPTION_LIMIT = 1024


class Outcome(StrEnum):
    """What happened to one group."""

    POSTED = auto()
    ERROR = auto()
    IGNORED = auto()
    DEFERRED = auto()
    RETRY = auto()


@dataclass(frozen=True, slots=True)
class ProcessorConfig:
    """Run parameters derived from :class:`receipt_flow.config.Settings`."""

    errors_chat_id: int
    grouping_window: timedelta = timedelta(minutes=5)
    max_transient_retries: int = 3
    validation: ValidationSettings = field(default_factory=ValidationSettings)
    policies: ProcessingPolicies = field(default_factory=ProcessingPolicies)
    tax_map: TaxMap | None = None  # None: only rates held by a single Odoo tax
    default_supply: SupplyType = SupplyType.GOODS
    # Owner decision (ADR-0008): the invoices group stays silent; errors, duplicates and
    # resolutions go to the errors group, and corrections are new submissions.
    invoices_group_replies: bool = False
    # Lisbon hour from which a run sends the day's report (frequent schedules in test).
    daily_report_hour: int = 0
    # Team timezone: schedule window, report hour and times shown in messages.
    local_tz: ZoneInfo = LISBON
    # Inclusive local hours in which runs do work (``None``: always).
    processing_hours: tuple[int, int] | None = None
    # A group still waiting (quota) after this long becomes an error.
    max_pending: timedelta = timedelta(hours=24)


class _RejectedError(ReceiptFlowError):
    """Internal signal: the group has a data error (never escapes this module)."""

    def __init__(self, reason: ErrorReason, detail: str = "") -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.detail = detail


@dataclass(slots=True)
class _Context:
    """Per-group working state."""

    group: MessageGroup
    linked_error: PipelineError | None = None
    data: ReceiptData | None = None
    sources: tuple[str, ...] = ()
    paid_in_eur_from: str | None = None  # original currency when the EUR amount came by text


class Processor:
    """Runs the daily pipeline over pending messages.

    Args:
        messages: Bronze message store.
        errors: Error store.
        posted: Posted bills (duplicate detection).
        runs: Run metrics.
        files: Blob storage for raw files and reports.
        messenger: Telegram client.
        accounting: Odoo client.
        cascade: Extraction cascade.
        config: Run parameters.
        clock: Returns the current tz-aware time (injected for tests).
    """

    def __init__(
        self,
        *,
        messages: MessageStore,
        errors: ErrorStore,
        posted: PostedStore,
        runs: RunStore,
        files: FileStore,
        messenger: Messenger,
        accounting: Accounting,
        cascade: ExtractionCascade,
        config: ProcessorConfig,
        clock: Callable[[], datetime],
    ) -> None:
        self._messages = messages
        self._errors = errors
        self._posted = posted
        self._runs = runs
        self._files = files
        self._messenger = messenger
        self._accounting = accounting
        self._cascade = cascade
        self._config = config
        self._clock = clock
        self._taxes = TaxMap()
        self._validation = config.validation
        self._resolved = 0
        self._partners: dict[tuple[str | None, str | None], int | None] = {}

    def run(self, *, send_report: bool = True) -> RunSummary:
        """Process everything pending, send the daily report and store the run metrics.

        The daily report goes out at most once per Lisbon business day, even if the timer
        fires again or someone runs it by hand. Pass ``send_report=False`` for ad-hoc runs.

        Returns:
            Run metrics.
        """
        started = self._clock()
        if not self._within_processing_hours(started):
            logger.info("outside processing hours; nothing to do")
            return RunSummary(run_id=uuid.uuid4().hex, started_at=started, finished_at=started)
        self._resolved = 0
        self._partners.clear()
        self._taxes = self._load_tax_map(self._accounting.purchase_taxes())
        self._validation = replace(
            self._config.validation, allowed_vat_rates=frozenset(self._taxes.domestic)
        )
        groups = group_messages(self._messages.pending(), self._config.grouping_window)
        # A sender may still be adding messages to a recent group: leave it for the next run.
        settle = started - self._config.grouping_window
        groups = [g for g in groups if max(m.sent_at for m in g.messages) <= settle]
        outcomes: Counter[Outcome] = Counter()
        sources: Counter[str] = Counter()
        for group in groups:
            context = _Context(group)
            outcome = self._process(context)
            outcomes[outcome] += 1
            if outcome is Outcome.POSTED:
                sources.update(context.sources[-1:])
        summary = RunSummary(
            run_id=uuid.uuid4().hex,
            started_at=started,
            finished_at=self._clock(),
            groups=len(groups),
            posted=outcomes[Outcome.POSTED],
            errors=outcomes[Outcome.ERROR],
            ignored=outcomes[Outcome.IGNORED],
            deferred=outcomes[Outcome.DEFERRED] + outcomes[Outcome.RETRY],
            by_source=dict(sources),
            resolved=self._resolved,
        )
        local_now = self._clock().astimezone(self._config.local_tz)
        today = self._business_date_now()
        report_due = (
            send_report
            and local_now.hour >= self._config.daily_report_hour
            and not self._runs.report_sent_on(today)
        )
        if report_due:
            summary = replace(summary, report_date=today)
        self._runs.save(summary)
        if report_due:
            self._send_report(summary)
        logger.info("run finished", extra={"run": summary.run_id, "groups": summary.groups})
        return summary

    def _load_tax_map(self, odoo_taxes: list[PurchaseTax]) -> TaxMap:
        """Configured map (checked against Odoo), or the unambiguous fallback.

        Raises:
            ConfigError: The map references taxes that are not purchase taxes in Odoo.
        """
        if self._config.tax_map is None:
            return TaxMap.unambiguous(odoo_taxes)
        unknown = self._config.tax_map.configured_ids - {tax.tax_id for tax in odoo_taxes}
        if unknown:
            msg = f"tax map references unknown purchase taxes: {sorted(unknown)}"
            raise ConfigError(msg)
        return self._config.tax_map

    # ------------------------------------------------------------------ per group

    def _process(self, context: _Context) -> Outcome:
        self._link_correction(context)
        group = context.group
        kind = classify(group)
        # A reply in the errors group that is not to an open alert is just conversation.
        stray = group.anchor.chat_id == self._config.errors_chat_id and not context.linked_error
        if kind is DocumentKind.IRRELEVANT or stray:
            return self._ignore(context, quietly=stray)
        try:
            return self._extract_and_post(context, kind)
        except _RejectedError as rejected:
            if rejected.reason is ErrorReason.DUPLICATE:
                # Already booked: tell the sender, keep a trace, but it is not an open error.
                self._report_error(context, rejected.reason, rejected.detail, ErrorStatus.IGNORED)
                return Outcome.IGNORED
            self._report_error(context, rejected.reason, rejected.detail)
            return Outcome.ERROR
        except QuotaExceededError:
            return self._defer_or_fail(context)
        except TransientError as err:
            return self._retry_or_fail(context, err)

    def _defer_or_fail(self, context: _Context) -> Outcome:
        """Wait for the quota, but never forever: past the limit it is a visible error."""
        waited = self._clock() - context.group.messages[0].sent_at
        if waited > self._config.max_pending:
            self._report_error(context, ErrorReason.PROCESSING_FAILED, "quota")
            return Outcome.ERROR
        logger.warning("quota exhausted; group deferred to the next run")
        return Outcome.DEFERRED

    def _ignore(self, context: _Context, *, quietly: bool = False) -> Outcome:
        """Chit-chat is ignored quietly; a file always gets a visible outcome."""
        group = context.group
        if quietly or group.file_message is None:
            self._set_status(group, MessageStatus.IGNORED)
        else:
            self._report_error(
                context, ErrorReason.UNSUPPORTED_FILE, group.file_message.mime_type or "",
                ErrorStatus.IGNORED,
            )  # fmt: skip
        return Outcome.IGNORED

    def _extract_and_post(self, context: _Context, kind: DocumentKind) -> Outcome:
        group = context.group
        policies = self._config.policies
        tags = [TAG_TELEGRAM]
        content: bytes | None = None
        file_message = group.file_message
        if kind is DocumentKind.DOCUMENT and file_message is not None:
            content = self._download(file_message)
            result = self._run_cascade(lambda: self._cascade.from_document(
                content, file_message.mime_type or "", self._check
            ))  # fmt: skip
        else:
            if policies.text_only is TextOnlyPolicy.REPORT:
                raise _RejectedError(ErrorReason.TEXT_ONLY)
            tags.append(TAG_NO_DOCUMENT)
            result = self._run_cascade(lambda: self._cascade.from_text(
                group.text, self._business_date(group.anchor), self._check
            ))  # fmt: skip
        result = self._apply_eur_payment(context, result)
        result = self._apply_correction(context, result)
        context.data = result.data
        context.sources = tuple(source.value for source in result.layers_run)
        if result.data == ReceiptData():
            raise _RejectedError(ErrorReason.UNREADABLE, "nothing extracted")
        if result.merge.conflicts:
            raise _RejectedError(ErrorReason.CONFLICTING_VALUES, ",".join(result.merge.conflicts))
        if issues := self._check(result.data):
            raise _RejectedError(issues[0].reason, "; ".join(i.reason.value for i in issues))
        if result.data.buyer_nif is None and (
            policies.missing_buyer_nif is MissingBuyerNifPolicy.DRAFT_TAGGED
        ):
            tags.append(TAG_NO_BUYER_NIF)
        if context.paid_in_eur_from:
            tags.append(
                f"Valor pago em EUR indicado no Telegram (fatura em {context.paid_in_eur_from})"
            )
        if supplier_regime(result.data) is TaxRegime.INTRA_EU and result.data.supply_type is None:
            tags.append(TAG_REVIEW_SUPPLY)
        sha = None if content is None else hashlib.sha256(content).hexdigest()
        keys = duplicate_keys(result.data, sha)
        if self._posted.is_duplicate(keys):
            raise _RejectedError(ErrorReason.DUPLICATE)
        bill_id = self._post(context, result.data, content, tuple(tags))
        self._posted.add(keys, bill_id, group.message_ids)
        self._set_status(group, MessageStatus.POSTED)
        self._close_errors(context)
        return Outcome.POSTED

    def _apply_eur_payment(self, context: _Context, result: CascadeResult) -> CascadeResult:
        """Book a foreign-currency invoice at the euro amount someone typed.

        A caption or a reply such as "pago 45,90€" gives the amount actually paid, so no
        exchange rate is needed. Without it, validation reports ``FOREIGN_CURRENCY`` and the
        bot asks for it. VAT amounts are in the foreign currency, so they are dropped, unless
        VAT was charged: then validation must still see it (``FOREIGN_VAT_CHARGED``).
        """
        data = result.data
        if data.currency is None or data.currency.value.upper() == BOOKING_CURRENCY:
            return result
        text = context.group.text
        found = extract_from_text(
            text, message_date=self._business_date(context.group.anchor)
        ).total
        if found is None or found.confidence < CORRECTION_CONFIDENCE:
            return result
        lines = () if data.vat_lines is None else data.vat_lines.value
        vat_charged = any(line.vat > 0 for line in lines) or (
            data.total_vat is not None and data.total_vat.value > 0
        )
        context.paid_in_eur_from = data.currency.value.upper()
        euro = ExtractedField(BOOKING_CURRENCY, ExtractionSource.RULES, found.confidence)
        changes: dict[str, object] = {"currency": euro, "total": found}
        if not vat_charged:
            changes |= {"vat_lines": None, "total_vat": None}
        merged = replace(data, **changes)
        conflicts = tuple(c for c in result.merge.conflicts if c != "total")
        return replace(result, merge=MergeResult(merged, conflicts))

    def _apply_correction(self, context: _Context, result: CascadeResult) -> CascadeResult:
        """Let values typed in a reply override what was read from the document.

        People answer an error with e.g. "total 12,30€" or "NIF 5…"; those values are
        explicit and win over OCR, including over conflicts on the same field.
        """
        if context.linked_error is None:
            return result
        replies = [
            m
            for m in context.group.messages
            if m.message_id not in context.linked_error.message_ids
        ]
        text = "\n".join(m.text for m in replies if m.text)
        if not text:
            return result
        found = extract_from_text(text, message_date=self._business_date(replies[-1]))
        overrides = {
            name: value
            for name in ReceiptData.field_names()
            if (value := getattr(found, name)) is not None
            and value.confidence >= CORRECTION_CONFIDENCE
        }
        if not overrides:
            return result
        data = replace(result.data, **overrides)
        conflicts = tuple(c for c in result.merge.conflicts if c not in overrides)
        return replace(result, merge=MergeResult(data, conflicts))

    def _check(self, data: ReceiptData) -> tuple[ValidationIssue, ...]:
        """Validation plus one Odoo-aware rule: an unknown supplier needs a name."""
        issues = validate_receipt(
            data,
            today=self._business_date_now(),
            settings=self._validation,
            policies=self._config.policies,
        )
        if (
            not issues
            and data.supplier_name is None
            and data.supplier_nif is not None
            and self._find_partner(data.supplier_nif.value, None) is None
        ):
            issues = (ValidationIssue(ErrorReason.MISSING_SUPPLIER, "unknown supplier, no name"),)
        return issues

    def _find_partner(self, nif: str | None, name: str | None) -> int | None:
        key = (nif, name)
        if key not in self._partners:
            self._partners[key] = self._accounting.find_partner(nif, name)
        return self._partners[key]

    def _run_cascade(self, run: Callable[[], CascadeResult]) -> CascadeResult:
        try:
            return run()
        except ExtractionError as err:
            raise _RejectedError(ErrorReason.UNREADABLE, type(err).__name__) from err

    def _post(
        self,
        context: _Context,
        data: ReceiptData,
        content: bytes | None,
        tags: tuple[str, ...],
    ) -> int:
        anchor = context.group.anchor
        nif = None if data.supplier_nif is None else data.supplier_nif.value
        name = None if data.supplier_name is None else data.supplier_name.value
        try:
            partner_id = self._find_partner(nif, name)
            if partner_id is None:
                if nif is None or parse_vat_id(nif) is None or not name:
                    raise _RejectedError(ErrorReason.MISSING_SUPPLIER, "unknown supplier")
                partner_id = self._accounting.create_partner(nif, name)
                self._partners[nif, None] = self._partners[nif, name] = partner_id
                logger.info("created supplier", extra={"nif": mask_nif(nif)})
            reference = (
                data.document_number.value
                if data.document_number is not None
                else f"TG-{anchor.message_id}"
            )
            if self._accounting.bill_exists(partner_id, reference):
                raise _RejectedError(ErrorReason.DUPLICATE, "found in odoo")
            lines = build_lines(data, self._taxes, self._config.default_supply)
            if data.issue_date is None:  # validated above; keeps the type checker honest
                raise _RejectedError(ErrorReason.MISSING_DATE)
            return self._accounting.create_draft_bill(
                BillDraft(
                    partner_id=partner_id,
                    reference=reference,
                    invoice_date=data.issue_date.value,
                    lines=lines,
                    note=self._note(anchor, context.sources),
                    attachment_name=self._attachment_name(anchor) if content else None,
                    attachment=content,
                    attachment_mime=anchor.mime_type if content else None,
                    tags=tags,
                )
            )
        except ValidationError as err:
            raise _RejectedError(ErrorReason.UNKNOWN_VAT_RATE, str(err)) from err
        except OdooError as err:
            raise _RejectedError(ErrorReason.PROCESSING_FAILED, type(err).__name__) from err

    # ------------------------------------------------------------------ corrections

    def _link_correction(self, context: _Context) -> None:
        group = context.group
        if group.reply_to is None:
            return
        if group.anchor.chat_id == self._config.errors_chat_id:
            error = self._errors.find_by_alert(group.reply_to)
        else:
            error = self._errors.find_by_message(group.anchor.chat_id, group.reply_to)
        if error is None or error.status not in {ErrorStatus.OPEN, ErrorStatus.RESUBMITTED}:
            return
        originals = [
            message
            for message_id in error.message_ids
            if (message := self._messages.get(error.chat_id, message_id)) is not None
        ]
        context.group = MessageGroup((*originals, *group.messages))
        context.linked_error = replace(
            error, status=ErrorStatus.RESUBMITTED, updated_at=self._clock()
        )
        self._errors.save(context.linked_error)

    def _close_errors(self, context: _Context) -> None:
        now = self._clock()
        if context.linked_error is not None:
            self._errors.save(
                replace(context.linked_error, status=ErrorStatus.RESOLVED, updated_at=now)
            )
            self._resolved += 1
            self._announce_resolved(context.linked_error, certain=True)
        data = context.data
        if data is None:  # pragma: no cover - set before posting
            return
        for error in self._errors.unresolved():
            if error.status is ErrorStatus.OPEN and _similar(error, context, data):
                self._errors.save(
                    replace(error, status=ErrorStatus.PROBABLY_RESOLVED, updated_at=now)
                )
                self._announce_resolved(error, certain=False)

    def _announce_resolved(self, error: PipelineError, *, certain: bool) -> None:
        original = self._messages.get(error.chat_id, error.message_id)
        if original is None:  # pragma: no cover - errors always point at stored messages
            return
        self._notify_errors_group(
            resolved_notice(self._alert_context(error, original), certain=certain)
        )

    # ------------------------------------------------------------------ failures

    def _report_error(
        self,
        context: _Context,
        reason: ErrorReason,
        detail: str,
        status: ErrorStatus = ErrorStatus.OPEN,
    ) -> None:
        group = context.group
        anchor = group.anchor
        now = self._clock()
        data = context.data
        base = context.linked_error or PipelineError(
            chat_id=anchor.chat_id,
            message_id=anchor.message_id,
            message_ids=group.message_ids,
            sender_id=anchor.sender_id,
            reason=reason,
            status=ErrorStatus.OPEN,
            created_at=now,
            updated_at=now,
        )
        error = replace(
            base,
            message_ids=group.message_ids,
            reason=reason,
            status=status,
            updated_at=now,
            detail=detail,
            supplier_nif=None if data is None or data.supplier_nif is None
            else data.supplier_nif.value,
            total=None if data is None or data.total is None else data.total.value,
            document_number=None if data is None or data.document_number is None
            else data.document_number.value,
        )  # fmt: skip
        replies = status is ErrorStatus.OPEN or reason is ErrorReason.DUPLICATE
        if self._config.invoices_group_replies and replies:
            reply_to = group.messages[-1].message_id if context.linked_error else anchor.message_id
            try:
                sent = self._messenger.send_message(anchor.chat_id, error_reply(reason), reply_to)
                error = replace(error, notification_message_id=sent)
            except TransientError:
                logger.warning("could not notify the group about an error", exc_info=True)
        where = self._alert_context(error, group.anchor)
        if error.notification_message_id is not None:
            # The link opens the bot's reply, which quotes the failed invoice right above it.
            where = replace(where, message_id=error.notification_message_id)
        if status is ErrorStatus.OPEN:
            alert = error_alert(reason, where, self._config.local_tz)
            original = group.file_message
            alert_id = (
                self._alert_with_document(original, alert)
                if original is not None and original.chat_id != self._config.errors_chat_id
                else self._notify_errors_group(alert)
            )
            error = replace(error, alert_message_id=alert_id)
        elif reason is ErrorReason.DUPLICATE:
            self._notify_errors_group(duplicate_notice(where, self._config.local_tz))
        elif reason is ErrorReason.UNSUPPORTED_FILE:
            name = (group.file_message.file_name if group.file_message else None) or "ficheiro"
            self._notify_errors_group(unsupported_notice(where, name, self._config.local_tz))
        self._errors.save(error)
        ignored = status is ErrorStatus.IGNORED
        self._set_status(group, MessageStatus.IGNORED if ignored else MessageStatus.ERROR)

    def _alert_with_document(self, original: IngestedMessage, alert: str) -> int | None:
        """The alert as the caption of a copy of the document, so it needs no searching."""
        if len(alert) <= TELEGRAM_CAPTION_LIMIT:
            try:
                return self._messenger.copy_message(
                    self._config.errors_chat_id, original.chat_id, original.message_id, alert
                )
            except ReceiptFlowError:
                logger.warning("could not copy the document; sending the alert alone")
        return self._notify_errors_group(alert)

    def _notify_errors_group(self, text: str) -> int | None:
        """Post to the errors group right away; the daily report still lists errors."""
        try:
            return self._messenger.send_message(self._config.errors_chat_id, text)
        except TransientError:
            logger.warning("could not notify the errors group", exc_info=True)
            return None

    def _alert_context(self, error: PipelineError, anchor: IngestedMessage) -> AlertContext:
        return AlertContext(
            chat_id=error.chat_id,
            message_id=error.message_id,
            sender=_sender_name(anchor),
            sent_at=anchor.sent_at,
            supplier_nif=error.supplier_nif,
            total=error.total,
            document_number=error.document_number,
            file_name=anchor.file_name,
        )

    def _retry_or_fail(self, context: _Context, err: TransientError) -> Outcome:
        group = context.group
        attempts = max(m.attempts for m in group.messages) + 1
        if attempts > self._config.max_transient_retries:
            self._report_error(context, ErrorReason.PROCESSING_FAILED, type(err).__name__)
            return Outcome.ERROR
        for message in group.messages:
            self._messages.save(replace(message, status=MessageStatus.RETRY, attempts=attempts))
        logger.warning("transient failure; will retry", extra={"attempt": attempts})
        return Outcome.RETRY

    # ------------------------------------------------------------------ helpers

    def _download(self, message: IngestedMessage) -> bytes:
        if message.file_id is None:  # pragma: no cover - guarded by classify
            raise _RejectedError(ErrorReason.UNREADABLE, "no file")
        content = self._messenger.download_file(message.file_id)
        path = f"raw/{message.chat_id}/{message.message_id}/{self._attachment_name(message)}"
        self._files.put(path, content, message.mime_type or "application/octet-stream")
        return content

    @staticmethod
    def _attachment_name(message: IngestedMessage) -> str:
        if message.file_name:
            return PurePosixPath(message.file_name).name
        extension = ".pdf" if message.mime_type == "application/pdf" else ".jpg"
        return f"telegram-{message.message_id}{extension}"

    def _note(self, anchor: IngestedMessage, sources: tuple[str, ...]) -> str:
        link = message_link(anchor.chat_id, anchor.message_id)
        origin = f"Telegram ({link})" if link else f"Telegram (mensagem {anchor.message_id})"
        return f"Criado automaticamente a partir de {origin}. Extração: {', '.join(sources)}."

    def _set_status(self, group: MessageGroup, status: MessageStatus) -> None:
        for message in group.messages:
            self._messages.save(replace(message, status=status))

    def _business_date(self, message: IngestedMessage) -> date:
        return message.sent_at.astimezone(LISBON).date()

    def _within_processing_hours(self, now: datetime) -> bool:
        if self._config.processing_hours is None:
            return True
        start, end = self._config.processing_hours
        return start <= now.astimezone(self._config.local_tz).hour <= end

    def _business_date_now(self) -> date:
        return self._clock().astimezone(LISBON).date()

    def _send_report(self, summary: RunSummary) -> None:
        day = summary.report_date or self._business_date_now()
        runs = [r for r in self._runs.runs_on(day) if r.run_id != summary.run_id] + [summary]
        tz = self._config.local_tz
        local_day = self._clock().astimezone(tz).date()
        start = datetime.combine(local_day, time(), tz)
        received = self._messages.received_between(start, start + timedelta(days=1))
        report = build_report(
            day_totals(runs),
            self._errors.unresolved(),
            self._clock(),
            tz,
            received=Counter(m.status for m in received),
            waiting=len(self._messages.pending()),
        )
        self._files.put(f"reports/{report.filename}", report.xlsx, XLSX_MIME)
        try:
            self._messenger.send_message(self._config.errors_chat_id, report.text)
            self._messenger.send_document(
                self._config.errors_chat_id, report.filename, report.xlsx, "Erros em aberto"
            )
        except TransientError:
            logger.warning("could not send the daily report", exc_info=True)


def _sender_name(message: IngestedMessage) -> str:
    """Sender's display name from the stored update (shown only in the errors group)."""
    try:
        sender = json.loads(message.raw_update or "{}").get("message", {}).get("from", {})
    except (ValueError, AttributeError):
        return ""
    name = " ".join(part for part in (sender.get("first_name"), sender.get("last_name")) if part)
    return name or (f"@{sender['username']}" if sender.get("username") else "")


def _similar(error: PipelineError, context: _Context, data: ReceiptData) -> bool:
    if error.sender_id != context.group.anchor.sender_id:
        return False
    if error.message_id in context.group.message_ids:
        return False
    # Same supplier and invoice number (a resend, maybe with a EUR amount), or same total
    # (within 1%) and no contradicting supplier.
    if (
        error.document_number is not None
        and data.document_number is not None
        and error.document_number == data.document_number.value
        and error.supplier_nif is not None
        and data.supplier_nif is not None
        and error.supplier_nif == data.supplier_nif.value
    ):
        return True
    same_supplier = (
        error.supplier_nif is None
        or data.supplier_nif is None
        or error.supplier_nif == data.supplier_nif.value
    )
    same_total = (
        error.total is not None
        and data.total is not None
        and abs(error.total - data.total.value) <= abs(error.total) * SIMILAR_TOTAL_RATIO
    )
    return same_supplier and same_total
