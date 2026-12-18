"""Composition root: builds the pipeline from settings with real adapters.

This is the only place that knows which adapter implements which port; Function
triggers and the CLI call these factories.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from azure.cosmos import CosmosClient
from azure.storage.blob import BlobServiceClient

from receipt_flow.adapters.blob import BlobFileStore
from receipt_flow.adapters.cosmos import (
    CosmosErrorStore,
    CosmosMessageStore,
    CosmosPostedStore,
    CosmosRunStore,
)
from receipt_flow.adapters.docintel import DocumentIntelligenceAnalyzer
from receipt_flow.adapters.gemini import GeminiExtractor
from receipt_flow.adapters.http import DEFAULT_TIMEOUT
from receipt_flow.adapters.odoo import (
    JSON2_MIN_VERSION,
    OdooAccounting,
    OdooJson2Client,
    OdooXmlRpcClient,
    detect_major_version,
)
from receipt_flow.adapters.qr_decoder import ZxingQrDecoder
from receipt_flow.adapters.telegram import TelegramBot
from receipt_flow.config import Settings, processing_window
from receipt_flow.domain.validation import ValidationSettings
from receipt_flow.errors import ConfigError
from receipt_flow.extraction.cascade import ExtractionCascade
from receipt_flow.pipeline.bills import TaxMap
from receipt_flow.pipeline.processor import Processor, ProcessorConfig

REQUIRED_FOR_RUN = (
    "telegram_bot_token",
    "telegram_invoices_chat_id",
    "telegram_errors_chat_id",
    "odoo_url",
    "odoo_api_key",
    "cosmos_endpoint",
    "cosmos_key",
    "blob_connection_string",
    "docintel_endpoint",
    "docintel_key",
    "gemini_api_key",
    "gemini_model",
)


def missing_settings(settings: Settings, names: tuple[str, ...] = REQUIRED_FOR_RUN) -> list[str]:
    """Names (as env vars) of required settings that are empty."""
    missing = []
    for name in names:
        value = getattr(settings, name)
        raw = value.get_secret_value() if hasattr(value, "get_secret_value") else value
        if not raw:
            missing.append(name.upper())
    return missing


def build_odoo(settings: Settings, client: httpx.Client) -> OdooAccounting:
    """Pick JSON-2 for Odoo ≥ 19, XML-RPC otherwise."""
    api_key = settings.odoo_api_key.get_secret_value()
    if detect_major_version(settings.odoo_url, client) >= JSON2_MIN_VERSION:
        return OdooJson2Client(
            base_url=settings.odoo_url,
            api_key=api_key,
            database=settings.odoo_database,
            client=client,
            app_env=settings.app_env,
            odoo_env=settings.odoo_env,
        )
    return OdooXmlRpcClient(
        base_url=settings.odoo_url,
        database=settings.odoo_database,
        username=settings.odoo_username,
        api_key=api_key,
        app_env=settings.app_env,
        odoo_env=settings.odoo_env,
    )


def build_message_store(settings: Settings) -> CosmosMessageStore:
    """Message store for the webhook (the only dependency it needs).

    Raises:
        ConfigError: Required settings are missing.
    """
    if missing := missing_settings(settings, ("cosmos_endpoint", "cosmos_key")):
        msg = f"missing settings: {', '.join(missing)}"
        raise ConfigError(msg)
    cosmos = CosmosClient(
        settings.cosmos_endpoint, credential=settings.cosmos_key.get_secret_value()
    )
    database = cosmos.get_database_client(settings.cosmos_database)
    return CosmosMessageStore(database.get_container_client(f"{settings.app_env.value}-messages"))


def tax_map(settings: Settings) -> TaxMap | None:
    """Configured tax map, or ``None`` to fall back to unambiguous Odoo rates."""
    if not settings.purchase_tax_map:
        return None
    return TaxMap.parse(
        settings.purchase_tax_map,
        intra_eu_goods=settings.intra_eu_goods_tax_id,
        intra_eu_services=settings.intra_eu_services_tax_id,
        non_eu=settings.non_eu_tax_id,
    )


def build_processor(settings: Settings, client: httpx.Client) -> Processor:
    """Wire the processor with real adapters.

    Args:
        settings: Environment settings.
        client: Shared HTTP client (caller closes it).

    Raises:
        ConfigError: Required settings are missing.
    """
    if missing := missing_settings(settings):
        msg = f"missing settings: {', '.join(missing)}"
        raise ConfigError(msg)
    env = settings.app_env.value
    cosmos = CosmosClient(
        settings.cosmos_endpoint, credential=settings.cosmos_key.get_secret_value()
    )
    database = cosmos.get_database_client(settings.cosmos_database)
    blobs = BlobServiceClient.from_connection_string(
        settings.blob_connection_string.get_secret_value()
    )
    cascade = ExtractionCascade(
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
    return Processor(
        messages=CosmosMessageStore(database.get_container_client(f"{env}-messages")),
        errors=CosmosErrorStore(database.get_container_client(f"{env}-errors")),
        posted=CosmosPostedStore(
            database.get_container_client(f"{env}-posted"), settings.telegram_invoices_chat_id
        ),
        runs=CosmosRunStore(database.get_container_client(f"{env}-runs")),
        files=BlobFileStore(blobs.get_container_client(f"{env}-files")),
        messenger=TelegramBot(settings.telegram_bot_token.get_secret_value(), client),
        accounting=build_odoo(settings, client),
        cascade=cascade,
        config=ProcessorConfig(
            errors_chat_id=settings.telegram_errors_chat_id,
            grouping_window=timedelta(minutes=settings.grouping_window_minutes),
            max_transient_retries=settings.max_transient_retries,
            validation=ValidationSettings(
                total_tolerance=settings.total_tolerance,
                max_age_days=settings.max_document_age_days,
            ),
            policies=settings.policies,
            tax_map=tax_map(settings),
            default_supply=settings.intra_eu_default_supply,
            invoices_group_replies=settings.invoices_group_replies,
            daily_report_hour=settings.daily_report_hour,
            local_tz=ZoneInfo(settings.local_timezone),
            processing_hours=processing_window(settings.processing_hours),
        ),
        clock=lambda: datetime.now(UTC),
    )


def http_client() -> httpx.Client:
    """HTTP client with the project's default timeouts."""
    return httpx.Client(timeout=DEFAULT_TIMEOUT)
