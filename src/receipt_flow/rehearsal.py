"""Read-only rehearsal over real Telegram messages and real extraction.

Reads the invoices group through ``getUpdates`` (nothing is confirmed, so the messages
stay available), runs the real extraction cascade (QR, Document Intelligence, Gemini) and
the whole pipeline, and prints what *would* happen:

* no Odoo: accounting is in memory, with the configured tax map (or a Portuguese chart);
* no replies: messages the bot would send are printed, never sent;
* no Cosmos or Blob: stores are in memory.

Output shows extracted values with NIFs masked; it goes to the terminal only.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol, TextIO

import httpx

from receipt_flow.adapters.docintel import DocumentIntelligenceAnalyzer
from receipt_flow.adapters.fakes import (
    FakeAccounting,
    FakeErrorStore,
    FakeFileStore,
    FakeMessageStore,
    FakePostedStore,
    FakeRunStore,
)
from receipt_flow.adapters.gemini import GeminiExtractor
from receipt_flow.adapters.qr_decoder import ZxingQrDecoder
from receipt_flow.adapters.telegram import TelegramBot
from receipt_flow.bootstrap import missing_settings, tax_map
from receipt_flow.config import Settings
from receipt_flow.domain.nif import mask_nif
from receipt_flow.domain.validation import ValidationSettings
from receipt_flow.errors import ConfigError
from receipt_flow.extraction.cascade import ExtractionCascade
from receipt_flow.pipeline.bills import TaxMap
from receipt_flow.pipeline.ingestion import TelegramUpdate, to_ingested
from receipt_flow.pipeline.processor import Processor, ProcessorConfig
from receipt_flow.pipeline.records import PurchaseTax
from receipt_flow.ports import Messenger

REQUIRED = ("telegram_bot_token", "telegram_invoices_chat_id", "docintel_endpoint",
            "docintel_key", "gemini_api_key", "gemini_model")  # fmt: skip

# Used when PURCHASE_TAX_MAP is not set: one tax per domestic rate, plus foreign taxes.
_DEFAULT_RATES = (23, 13, 6, 22, 12, 5, 16, 9, 4, 0)
DEFAULT_CHART = [
    PurchaseTax(100 + i, f"{rate}%", Decimal(rate)) for i, rate in enumerate(_DEFAULT_RATES)
]
DEFAULT_MAP = TaxMap(
    {tax.rate: tax.tax_id for tax in DEFAULT_CHART},
    intra_eu_goods=201, intra_eu_services=202, non_eu=203,
)  # fmt: skip
FOREIGN_CHART = [PurchaseTax(201, "EU G", Decimal(0)), PurchaseTax(202, "EU S", Decimal(0)),
                 PurchaseTax(203, "EX", Decimal(0))]  # fmt: skip


class UpdatesBot(Messenger, Protocol):
    """A messenger that can also list recent updates."""

    def get_updates(self) -> list[dict[str, Any]]:
        """Recent updates, unconfirmed."""
        ...


@dataclass
class AssumeKnownSuppliers(FakeAccounting):
    """In-memory Odoo where any supplier with a VAT id already exists.

    Without Odoo there is no partner list; production already holds most suppliers, so a
    QR invoice (which carries no supplier name) should not fail here just for that.
    """

    looked_up: set[str] = field(default_factory=set)

    def find_partner(self, nif: str | None, name: str | None) -> int | None:
        """Pretend every supplier with a VAT id exists."""
        if nif:
            self.looked_up.add(mask_nif(nif))
            return 1
        return super().find_partner(nif, name)


@dataclass
class SilentMessenger:
    """Downloads through the real bot; records what would be sent instead of sending."""

    bot: Messenger
    would_send: list[tuple[int, int | None, str]] = field(default_factory=list)

    def download_file(self, file_id: str) -> bytes:
        """Real download."""
        return self.bot.download_file(file_id)

    def send_message(self, chat_id: int, text: str, reply_to: int | None = None) -> int:
        """Record only."""
        self.would_send.append((chat_id, reply_to, text))
        return -len(self.would_send)

    def send_document(self, chat_id: int, filename: str, content: bytes, caption: str) -> int:
        """Record only."""
        del content
        self.would_send.append((chat_id, None, f"[ficheiro {filename}] {caption}"))
        return -len(self.would_send)


def rehearse(
    settings: Settings,
    client: httpx.Client,
    out: TextIO,
    *,
    cascade: ExtractionCascade | None = None,
    bot: UpdatesBot | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """Run the rehearsal and print the outcome.

    Raises:
        ConfigError: Required settings are missing.
    """
    if missing := missing_settings(settings, REQUIRED):
        msg = f"missing settings: {', '.join(missing)}"
        raise ConfigError(msg)
    bot = bot or TelegramBot(settings.telegram_bot_token.get_secret_value(), client)
    messages = FakeMessageStore()
    for raw in bot.get_updates():
        update = TelegramUpdate.model_validate(raw)
        ingested = to_ingested(
            update, invoices_chat_id=settings.telegram_invoices_chat_id, raw=json.dumps(raw)
        )
        if ingested is not None:
            messages.add_if_new(ingested)
    print(f"mensagens do grupo de faturas: {len(messages.items)}", file=out)
    if not messages.items:
        return 0

    configured = tax_map(settings)
    accounting = AssumeKnownSuppliers(
        taxes=list(DEFAULT_CHART + FOREIGN_CHART) if configured is None
        else [PurchaseTax(i, str(i), Decimal(0)) for i in configured.configured_ids]
    )  # fmt: skip
    messenger = SilentMessenger(bot)
    errors = FakeErrorStore()
    processor = Processor(
        messages=messages,
        errors=errors,
        posted=FakePostedStore(),
        runs=FakeRunStore(),
        files=FakeFileStore(),
        messenger=messenger,
        accounting=accounting,
        cascade=cascade or _cascade(settings, client),
        config=ProcessorConfig(
            errors_chat_id=settings.telegram_errors_chat_id,
            grouping_window=timedelta(minutes=settings.grouping_window_minutes),
            max_transient_retries=0,
            validation=ValidationSettings(
                total_tolerance=settings.total_tolerance,
                max_age_days=settings.max_document_age_days,
            ),
            policies=settings.policies,
            tax_map=configured or DEFAULT_MAP,
            default_supply=settings.intra_eu_default_supply,
            invoices_group_replies=settings.invoices_group_replies,
        ),
        clock=clock,
    )
    summary = processor.run()
    print(
        f"grupos={summary.groups} lançaria={summary.posted} erros={summary.errors} "
        f"ignoradas={summary.ignored} adiadas={summary.deferred} fontes={summary.by_source}",
        file=out,
    )
    if accounting.looked_up:
        print("(fornecedores assumidos como existentes no Odoo: "
              f"{', '.join(sorted(accounting.looked_up))})", file=out)  # fmt: skip
    for bill in accounting.bills.values():
        print(f"\n🧾 fatura (não criada) · ref {bill.reference!r} · {bill.invoice_date}", file=out)
        for line in bill.lines:
            print(
                f"   {line.description:<40} {line.amount:>9} €  impostos={list(line.tax_ids)}",
                file=out,
            )
        for tag in bill.tags:
            print(f"   🏷 {tag}", file=out)
    for error in errors.items.values():
        print(f"\n⚠️ mensagem {error.message_id}: {error.reason} ({error.detail})", file=out)
        if error.supplier_nif:
            print(f"   fornecedor {mask_nif(error.supplier_nif)} · total {error.total}", file=out)
    for chat_id, reply_to, text in messenger.would_send:
        where = "faturas" if chat_id == settings.telegram_invoices_chat_id else "erros"
        target = f" à mensagem {reply_to}" if reply_to else ""
        print(f"\n🤖 responderia em [{where}]{target}:", file=out)
        for line in text.splitlines():
            print(f"   {line}", file=out)
    return 0


def _cascade(settings: Settings, client: httpx.Client) -> ExtractionCascade:
    return ExtractionCascade(
        ZxingQrDecoder(),
        DocumentIntelligenceAnalyzer(
            endpoint=settings.docintel_endpoint,
            key=settings.docintel_key.get_secret_value(),
            client=client,
        ),
        GeminiExtractor.from_api_key(
            settings.gemini_api_key.get_secret_value(), settings.gemini_model
        ),
        threshold=settings.confidence_threshold,
    )
