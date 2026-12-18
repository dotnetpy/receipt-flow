"""Environment configuration (pydantic-settings).

Values come from environment variables (``.env`` locally, app settings in Azure). Secrets
are ``SecretStr`` so they never show up in ``repr`` or logs.
"""

from decimal import Decimal
from enum import StrEnum

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from receipt_flow.domain.models import SupplyType
from receipt_flow.domain.policies import (
    MissingBuyerNifPolicy,
    ProcessingPolicies,
    TextOnlyPolicy,
)
from receipt_flow.errors import ConfigError


class AppEnv(StrEnum):
    """Deployment environment."""

    TEST = "test"
    PROD = "prod"


class Settings(BaseSettings):
    """All runtime settings for one environment."""

    # Empty values (e.g. a freshly copied .env.example) mean "not set", not "invalid".
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", frozen=True, env_ignore_empty=True
    )

    app_env: AppEnv = AppEnv.TEST

    telegram_bot_token: SecretStr = SecretStr("")
    telegram_webhook_secret: SecretStr = SecretStr("")
    telegram_invoices_chat_id: int = 0
    telegram_errors_chat_id: int = 0

    odoo_url: str = ""
    odoo_database: str = ""
    odoo_username: str = ""
    odoo_api_key: SecretStr = SecretStr("")
    odoo_env: AppEnv = AppEnv.TEST

    cosmos_endpoint: str = ""
    cosmos_key: SecretStr = SecretStr("")
    cosmos_database: str = "receipt-flow"
    blob_connection_string: SecretStr = SecretStr("")
    docintel_endpoint: str = ""
    docintel_key: SecretStr = SecretStr("")

    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""

    grouping_window_minutes: int = Field(default=5, ge=0)
    # Schedule and displayed times follow the team's timezone; accounting dates stay Lisbon.
    local_timezone: str = "Europe/Rome"
    processing_hours: str = Field(default="8-20", pattern=r"^\d{1,2}-\d{1,2}$")
    daily_report_hour: int = Field(default=20, ge=0, le=23)  # local; first run from then on
    confidence_threshold: float = Field(default=0.8, ge=0.0, le=1.0)
    max_transient_retries: int = Field(default=3, ge=0)
    total_tolerance: Decimal = Decimal("0.02")
    max_document_age_days: int = Field(default=365, ge=1)
    text_only_policy: TextOnlyPolicy = TextOnlyPolicy.REPORT
    missing_buyer_nif_policy: MissingBuyerNifPolicy = MissingBuyerNifPolicy.REPORT
    extract_project_site: bool = False

    # Odoo purchase taxes (ids differ between test and prod; see bills.TaxMap).
    purchase_tax_map: str = ""  # "23:5,13:6,6:7,22:22,12:23,5:24,16:34,9:35,4:36,0:8"
    intra_eu_goods_tax_id: int | None = None
    intra_eu_services_tax_id: int | None = None
    non_eu_tax_id: int | None = None
    intra_eu_default_supply: SupplyType = SupplyType.GOODS
    # false: the invoices group stays silent and every notice goes to the errors group.
    invoices_group_replies: bool = False

    @property
    def policies(self) -> ProcessingPolicies:
        """Client policies as a domain object."""
        return ProcessingPolicies(
            text_only=self.text_only_policy,
            missing_buyer_nif=self.missing_buyer_nif_policy,
            extract_project_site=self.extract_project_site,
        )


def processing_window(value: str) -> tuple[int, int]:
    """``"8-20"`` → ``(8, 20)`` (inclusive local hours)."""
    start, end = (int(part) for part in value.split("-"))
    if not (0 <= start <= end <= 23):  # noqa: PLR2004 - hours
        msg = f"invalid PROCESSING_HOURS {value!r}"
        raise ConfigError(msg)
    return start, end
