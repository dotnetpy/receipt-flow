"""Phase 3: read-only discovery of the TEST Odoo instance.

Reads what the pipeline needs to know (version, required bill fields, purchase journals,
purchase taxes, expense accounts, partner VAT format, tags, analytic accounts) and writes:

* ``docs/odoo-discovery.md``: anonymized findings, safe to commit;
* ``odoo-discovery.local.json``: real values, gitignored (``*.local.*``).

Safety: every call goes through :class:`ReadOnlyOdoo`, which refuses any method outside
an allow-list of read methods, and the script refuses to run unless ``ODOO_ENV=test``.

Usage: ``uv run python -m scripts.odoo_discovery``
"""

import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from receipt_flow.adapters.odoo import detect_major_version
from receipt_flow.bootstrap import build_odoo, http_client, missing_settings
from receipt_flow.config import AppEnv, Settings
from receipt_flow.errors import OdooError, ReceiptFlowError

READ_METHODS = frozenset({"search", "search_read", "search_count", "read", "fields_get"})
ROOT = Path(__file__).resolve().parent.parent
DOC_PATH = ROOT / "docs" / "odoo-discovery.md"
LOCAL_PATH = ROOT / "odoo-discovery.local.json"
VAT_SAMPLE = 500


class OdooCaller(Protocol):
    """Anything with Odoo's ``call`` (the real client, or a fake in tests)."""

    def call(self, model: str, method: str, **params: Any) -> Any:  # noqa: ANN401, D102
        ...


class ReadOnlyOdoo:
    """Wraps an Odoo client and allows only read methods."""

    def __init__(self, odoo: OdooCaller) -> None:
        self._odoo = odoo

    def call(self, model: str, method: str, **params: Any) -> Any:  # noqa: ANN401 - JSON
        """Call a read method.

        Raises:
            PermissionError: The method is not a read method.
        """
        if method not in READ_METHODS:
            msg = f"discovery is read-only; refused {model}.{method}"
            raise PermissionError(msg)
        return self._odoo.call(model, method, **params)

    def try_call(self, model: str, method: str, **params: Any) -> Any:  # noqa: ANN401 - JSON
        """Like :meth:`call`, returning an error marker instead of raising Odoo errors."""
        try:
            return self.call(model, method, **params)
        except OdooError as err:
            return {"error": str(err)}


def vat_pattern(vat: str) -> str:
    """Shape of a VAT value with digits masked, e.g. ``PT#########``."""
    return re.sub(r"\d", "#", vat.replace(" ", "␣"))


def discover(odoo: ReadOnlyOdoo, major: int) -> dict[str, Any]:
    """Collect raw findings (real values; never committed)."""
    move_fields = odoo.call(
        "account.move", "fields_get", attributes=["type", "required", "string", "relation"]
    )
    line_fields = odoo.call(
        "account.move.line", "fields_get", attributes=["type", "required", "string", "relation"]
    )
    account_fields = odoo.call("account.account", "fields_get", attributes=["type"])
    expense_domain = (
        [["account_type", "in", ["expense", "expense_direct_cost"]]]
        if "account_type" in account_fields
        else [["internal_group", "=", "expense"]]
    )
    vats = odoo.call(
        "res.partner",
        "search_read",
        domain=[["vat", "!=", False]],
        fields=["vat"],
        limit=VAT_SAMPLE,
    )
    return {
        "discovered_at": datetime.now(UTC).isoformat(),
        "major_version": major,
        "api": "json-2" if major >= 19 else "xml-rpc",  # noqa: PLR2004 - JSON-2 since 19
        "move_required_fields": sorted(
            name for name, spec in move_fields.items() if spec.get("required")
        ),
        "move_many2many_fields": {
            name: spec.get("relation")
            for name, spec in move_fields.items()
            if spec.get("type") == "many2many"
        },
        "line_has_analytic_distribution": "analytic_distribution" in line_fields,
        "purchase_journals": odoo.call(
            "account.journal",
            "search_read",
            domain=[["type", "=", "purchase"]],
            fields=["id", "name", "code", "company_id"],
        ),
        "purchase_taxes": odoo.call(
            "account.tax",
            "search_read",
            domain=[["type_tax_use", "=", "purchase"]],
            fields=["id", "name", "amount", "amount_type", "price_include", "active", "company_id"],
        ),
        "expense_accounts": odoo.try_call(
            "account.account", "search_read", domain=expense_domain, fields=["id", "code", "name"]
        ),
        "partner_vat_patterns": dict(Counter(vat_pattern(row["vat"]) for row in vats)),
        "partner_categories": odoo.call(
            "res.partner.category", "search_read", domain=[], fields=["id", "name"]
        ),
        "companies": odoo.call(
            "res.company", "search_read", domain=[], fields=["id", "name", "vat", "currency_id"]
        ),
        "analytic_accounts": odoo.try_call("account.analytic.account", "search_count", domain=[]),
        "draft_vendor_bills": odoo.call(
            "account.move",
            "search_count",
            domain=[["move_type", "=", "in_invoice"], ["state", "=", "draft"]],
        ),
    }


def anonymized_markdown(found: dict[str, Any]) -> str:
    """Render findings without names, codes, ids or VAT numbers."""
    taxes = [t for t in found["purchase_taxes"] if t.get("active", True)]
    rates = Counter(
        f"{t['amount']:g}% ({t['amount_type']}, price_include={t['price_include']})" for t in taxes
    )
    accounts = found["expense_accounts"]
    analytic = found["analytic_accounts"]
    lines = [
        "# Odoo discovery (TEST instance, anonymized)",
        "",
        f"- Date: {found['discovered_at'][:10]}",
        f"- Major version: {found['major_version']} → API: {found['api']}",
        f"- Companies: {len(found['companies'])}",
        f"- Purchase journals: {len(found['purchase_journals'])}",
        f"- Draft vendor bills at discovery time: {found['draft_vendor_bills']}",
        f"- Expense accounts: {len(accounts) if isinstance(accounts, list) else 'not readable'}",
        f"- Analytic accounts: {analytic if isinstance(analytic, int) else 'not readable'}",
        f"- Line field `analytic_distribution`: {found['line_has_analytic_distribution']}",
        "",
        "## Required fields on `account.move`",
        "",
        *[f"- `{name}`" for name in found["move_required_fields"]],
        "",
        "## Many2many fields on `account.move` (tag candidates)",
        "",
        *[
            f"- `{name}` → `{relation}`"
            for name, relation in sorted(found["move_many2many_fields"].items())
        ],
        "",
        "## Active purchase taxes (rates only)",
        "",
        *[f"- {rate}: {count}" for rate, count in sorted(rates.items())],
        "",
        f"## Partner `vat` formats (sample of up to {VAT_SAMPLE}, digits masked)",
        "",
        *[
            f"- `{pattern}`: {count}"
            for pattern, count in Counter(found["partner_vat_patterns"]).most_common()
        ],
        "",
        "## Partner tags",
        "",
        f"- Count: {len(found['partner_categories'])}",
        "- `Criado via Telegram` exists: "
        + str(any(c["name"] == "Criado via Telegram" for c in found["partner_categories"])),
        "",
        "Real values (names, ids, codes) are in the gitignored `odoo-discovery.local.json`.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    """Run discovery against the TEST Odoo configured in ``.env``."""
    settings = Settings()
    if settings.odoo_env is not AppEnv.TEST:
        print("refusing: discovery only runs with ODOO_ENV=test", file=sys.stderr)
        return 2
    if missing := missing_settings(settings, ("odoo_url", "odoo_database", "odoo_api_key")):
        print(f"missing settings: {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        with http_client() as client:
            major = detect_major_version(settings.odoo_url, client)
            found = discover(ReadOnlyOdoo(build_odoo(settings, client)), major)
    except ReceiptFlowError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    LOCAL_PATH.write_text(json.dumps(found, indent=2, ensure_ascii=False, default=str))
    DOC_PATH.write_text(anonymized_markdown(found))
    print(f"wrote {DOC_PATH.relative_to(ROOT)} and {LOCAL_PATH.name} (gitignored)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
