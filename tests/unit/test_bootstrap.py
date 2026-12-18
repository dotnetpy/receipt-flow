from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr

from receipt_flow.adapters.odoo import OdooJson2Client, OdooXmlRpcClient
from receipt_flow.bootstrap import build_odoo, build_processor, missing_settings, tax_map
from receipt_flow.config import AppEnv, Settings
from receipt_flow.domain.policies import TextOnlyPolicy
from receipt_flow.errors import ConfigError

URL = "https://odoo.example.invalid"


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_defaults_and_policies():
    config = settings(text_only_policy="draft_tagged")
    assert config.app_env is AppEnv.TEST
    assert config.policies.text_only is TextOnlyPolicy.DRAFT_TAGGED
    assert "s3cr3t-value" not in repr(settings(odoo_api_key="s3cr3t-value"))


def test_missing_settings_lists_env_names():
    assert missing_settings(settings(), ("odoo_url", "odoo_api_key")) == [
        "ODOO_URL",
        "ODOO_API_KEY",
    ]
    assert (
        missing_settings(
            settings(odoo_url=URL, odoo_api_key=SecretStr("k")), ("odoo_url", "odoo_api_key")
        )
        == []
    )


def test_build_processor_refuses_incomplete_settings():
    with pytest.raises(ConfigError, match="TELEGRAM_BOT_TOKEN"), httpx.Client() as client:
        build_processor(settings(), client)


@pytest.mark.parametrize(("major", "expected"), [(19, OdooJson2Client), (17, OdooXmlRpcClient)])
@respx.mock
def test_odoo_client_follows_version(major, expected):
    respx.post(f"{URL}/web/webclient/version_info").mock(
        return_value=httpx.Response(200, json={"result": {"server_version_info": [major, 0]}})
    )
    with httpx.Client() as client:
        assert isinstance(build_odoo(settings(odoo_url=URL), client), expected)


def test_copied_env_example_loads(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(Path(__file__).resolve().parents[2].joinpath(".env.example").read_text())
    monkeypatch.chdir(tmp_path)
    loaded = Settings()
    assert loaded.telegram_invoices_chat_id == 0
    assert loaded.odoo_env is AppEnv.TEST


def test_tax_map_from_settings():
    assert tax_map(settings()) is None
    configured = tax_map(
        settings(purchase_tax_map="23:5,0:8", intra_eu_goods_tax_id=13, non_eu_tax_id=12)
    )
    assert configured is not None
    assert configured.domestic == {Decimal(23): 5, Decimal(0): 8}
    assert (configured.intra_eu_goods, configured.intra_eu_services, configured.non_eu) == (
        13,
        None,
        12,
    )
