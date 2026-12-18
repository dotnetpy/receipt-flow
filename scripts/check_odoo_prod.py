"""Read-only connectivity check against the PRODUCTION Odoo (JSON-2, Odoo ≥ 19).

What it does:

a) reads the server version (public route);
b) counts vendor bills (``account.move`` with ``move_type = in_invoice``);
c) fetches the 3 most recent and prints only each field's type and whether it is filled,
   never values, names or NIFs;
d) attempts a ``write`` and shows that the read-only client refused it locally, with no
   HTTP request sent.

Safety:

* every model call goes through :class:`ReadOnlyOdoo`, which refuses anything except
  ``search_read``, ``read``, ``search``, ``search_count``, ``fields_get`` and
  ``name_search`` before sending;
* the API key is a ``SecretStr`` and is never printed; errors show only the HTTP status
  and Odoo's message;
* nothing is written to disk.

Settings (``.env``, gitignored): ``ODOO_PROD_URL``, ``ODOO_PROD_DB``, ``ODOO_PROD_API_KEY``.

Usage: ``uv run python scripts/check_odoo_prod.py``
"""

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

import httpx
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

if __package__ in {None, ""}:  # allow `python scripts/check_odoo_prod.py`
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from receipt_flow.adapters.http import DEFAULT_TIMEOUT
from receipt_flow.adapters.odoo import (
    OdooJson2Client,
    ReadOnlyOdoo,
    ReadOnlyViolationError,
    fetch_version_info,
)
from receipt_flow.config import AppEnv
from receipt_flow.errors import ReceiptFlowError

# Fields our Odoo adapter writes when posting a draft bill (adapters/odoo.py).
ADAPTER_WRITES: dict[str, tuple[str, ...]] = {
    "account.move": (
        "move_type",
        "partner_id",
        "ref",
        "invoice_date",
        "narration",
        "invoice_line_ids",
    ),
    "account.move.line": ("name", "quantity", "price_unit", "tax_ids"),
    "ir.attachment": ("name", "datas", "res_model", "res_id", "mimetype"),
    "res.partner": ("name", "is_company", "vat", "category_id"),
}
SPEC_ATTRIBUTES = ["type", "required", "readonly", "relation", "selection"]
BILL_FIELDS = ("partner_id", "ref", "invoice_date", "amount_total", "currency_id", "state")
VENDOR_BILLS = [["move_type", "=", "in_invoice"]]


class ProdOdooSettings(BaseSettings):
    """Production Odoo access, read from ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="ODOO_PROD_", extra="ignore", env_ignore_empty=True
    )

    url: str = ""
    db: str = ""
    api_key: SecretStr = SecretStr("")

    def missing(self) -> list[str]:
        """Names of empty settings."""
        values = {"ODOO_PROD_URL": self.url, "ODOO_PROD_DB": self.db,
                  "ODOO_PROD_API_KEY": self.api_key.get_secret_value()}  # fmt: skip
        return [name for name, value in values.items() if not value]


def schema_report(odoo: ReadOnlyOdoo) -> list[str]:
    """Compare what the adapter writes with the production model definitions.

    Prints field types and flags only (no record data), plus aggregate configuration
    the bill builder depends on: purchase journals, purchase tax rates, partner VAT shape.
    """
    out = ["== Bill schema check (fields_get, read-only) =="]
    for model, written in ADAPTER_WRITES.items():
        spec = odoo.call(model, "fields_get", attributes=SPEC_ATTRIBUTES)
        out.append(f"[{model}]")
        for name in written:
            field = spec.get(name)
            if field is None:
                out.append(f"  ✗ {name}: MISSING in this Odoo")
                continue
            flags = [field["type"]]
            if field.get("relation"):
                flags.append(f"→ {field['relation']}")
            if field.get("required"):
                flags.append("required")
            if field.get("readonly"):
                flags.append("READONLY (check it is writable on create)")
            out.append(f"  ✓ {name}: {', '.join(flags)}")
        unfilled = sorted(
            name for name, field in spec.items() if field.get("required") and name not in written
        )
        out.append(
            f"  required fields we do not send (need an Odoo default): {', '.join(unfilled) or '-'}"
        )
        if model == "account.move":
            move_types = [key for key, _label in spec.get("move_type", {}).get("selection", [])]
            out.append(f"  move_type accepts in_invoice: {'in_invoice' in move_types}")
            tag_like = sorted(
                f"{name} → {field.get('relation')}"
                for name, field in spec.items()
                if field.get("type") == "many2many" and "tag" in (field.get("relation") or "")
            )
            out.append(f"  tag-like many2many fields: {', '.join(tag_like) or '-'}")
    journals = odoo.call("account.journal", "search_count", domain=[["type", "=", "purchase"]])
    out.append(f"[config] purchase journals: {journals}")
    taxes = odoo.call(
        "account.tax",
        "search_read",
        domain=[["type_tax_use", "=", "purchase"]],
        fields=["amount", "amount_type", "price_include"],
    )
    rates = sorted(
        {
            f"{t['amount']:g}% {t['amount_type']}{' incl.' if t['price_include'] else ''}"
            for t in taxes
        }
    )
    out.append(f"[config] purchase tax rates ({len(taxes)} taxes): {', '.join(rates) or '-'}")
    vats = odoo.call(
        "res.partner", "search_read", domain=[["vat", "!=", False]], fields=["vat"], limit=200
    )
    shapes = Counter(re.sub(r"[0-9]", "#", row["vat"]).replace(" ", "␣") for row in vats)
    top = ", ".join(f"{shape} x{count}" for shape, count in shapes.most_common(5))
    out.append(f"[config] partner vat formats (sample {len(vats)}, digits masked): {top or '-'}")
    return out


class RequestCounter:
    """httpx request hook counting outgoing requests (proves a blocked call sent nothing)."""

    def __init__(self) -> None:
        self.count = 0

    def __call__(self, request: httpx.Request) -> None:
        """Count one request."""
        del request
        self.count += 1


def build_client(settings: ProdOdooSettings, http: httpx.Client) -> ReadOnlyOdoo:
    """Production client: JSON-2, flagged as prod, wrapped read-only."""
    raw = OdooJson2Client(
        base_url=settings.url,
        api_key=settings.api_key.get_secret_value(),
        database=settings.db,
        client=http,
        app_env=AppEnv.TEST,  # also trips the production write guard underneath
        odoo_env=AppEnv.PROD,
    )
    return ReadOnlyOdoo(raw)


def describe(value: object) -> str:
    """Type and filled flag of a field value, without the value itself."""
    if value is False or value is None or value == "":
        return "empty"
    if isinstance(value, list):
        return f"many2one/list (len {len(value)}), filled"
    return f"{type(value).__name__}, filled"


def run(
    settings: ProdOdooSettings, http: httpx.Client, counter: RequestCounter, out: list[str]
) -> int:
    """Run checks a-d, appending output lines to ``out``."""
    odoo = build_client(settings, http)

    version = fetch_version_info(settings.url, http)
    out.append(
        f"a) Odoo version: {version.get('server_version')} {version.get('server_version_info')}"
    )

    count = odoo.call("account.move", "search_count", domain=VENDOR_BILLS)
    out.append(f"b) vendor bills (in_invoice): {count}")

    rows = odoo.call(
        "account.move",
        "search_read",
        domain=VENDOR_BILLS,
        fields=list(BILL_FIELDS),
        order="invoice_date desc, id desc",
        limit=3,
    )
    out.append(f"c) {len(rows)} most recent bills (types only):")
    for index, row in enumerate(rows, start=1):
        shapes = ", ".join(f"{name}: {describe(row.get(name))}" for name in BILL_FIELDS)
        out.append(f"   #{index}: {shapes}")

    before = counter.count
    try:
        odoo.call("account.move", "write", ids=[0], vals={"ref": "blocked"})
    except ReadOnlyViolationError as err:
        sent = counter.count - before
        out.append(f"d) write blocked locally: {err} (HTTP requests sent: {sent})")
    else:  # pragma: no cover - the wrapper always raises
        out.append("d) ERROR: write was not blocked")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description="Read-only production Odoo check.")
    parser.add_argument(
        "--schema", action="store_true", help="also compare the bill fields we send with Odoo"
    )
    args = parser.parse_args(argv)
    settings = ProdOdooSettings()
    if missing := settings.missing():
        print(f"missing settings in .env: {', '.join(missing)}", file=sys.stderr)
        return 2
    lines: list[str] = []
    try:
        counter = RequestCounter()
        with httpx.Client(timeout=DEFAULT_TIMEOUT, event_hooks={"request": [counter]}) as http:
            code = run(settings, http, counter, lines)
            if args.schema and code == 0:
                lines.extend(schema_report(build_client(settings, http)))
    except ReceiptFlowError as err:
        print("\n".join(lines))
        print(f"error: {err}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
