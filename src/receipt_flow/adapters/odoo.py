"""Odoo clients: JSON-2 (Odoo ≥ 19) and XML-RPC (older), behind one interface.

Both implement :class:`receipt_flow.ports.Accounting`. The business operations live in
:class:`OdooAccounting`; subclasses only provide ``_execute`` (one model method call).

Safeguard (brief §8.5): when the configured Odoo is production, every write is refused
unless ``APP_ENV=prod``.
"""

import base64
import logging
import re
import time
import xmlrpc.client
from abc import ABC, abstractmethod
from collections.abc import Callable
from decimal import Decimal
from typing import Any, Protocol

import httpx

from receipt_flow.adapters.http import send_with_retry
from receipt_flow.config import AppEnv
from receipt_flow.domain.vat_id import parse_vat_id
from receipt_flow.errors import OdooError, ProductionWriteError, ReceiptFlowError, TransientError
from receipt_flow.pipeline.records import BillDraft, PurchaseTax

logger = logging.getLogger(__name__)

JSON2_MIN_VERSION = 19
WRITE_METHODS = frozenset({"create", "write", "unlink"})
PARTNER_TAG = "Criado via Telegram"

type OdooValue = Any  # JSON-compatible values exchanged with Odoo


class OdooAccounting(ABC):
    """Odoo operations used by the pipeline.

    Args:
        app_env: Environment this code runs in.
        odoo_env: Environment of the Odoo instance it talks to.
    """

    def __init__(self, *, app_env: AppEnv, odoo_env: AppEnv) -> None:
        self._app_env = app_env
        self._odoo_env = odoo_env
        self._content_field: str | None = None

    @abstractmethod
    def _execute(
        self, model: str, method: str, ids: list[int] | None, params: dict[str, OdooValue]
    ) -> OdooValue:
        """Call ``model.method`` with keyword ``params`` (and record ``ids``)."""

    def call(
        self,
        model: str,
        method: str,
        ids: list[int] | None = None,
        **params: OdooValue,
    ) -> OdooValue:
        """Call a model method, enforcing the production write guard.

        Raises:
            ProductionWriteError: A write to production Odoo outside ``APP_ENV=prod``.
        """
        if (
            method in WRITE_METHODS
            and self._odoo_env is AppEnv.PROD
            and self._app_env is not AppEnv.PROD
        ):
            msg = f"refusing {model}.{method} on production Odoo with APP_ENV={self._app_env}"
            raise ProductionWriteError(msg)
        return self._execute(model, method, ids, params)

    def purchase_taxes(self) -> list[PurchaseTax]:
        """Active percentage purchase taxes."""
        rows = self.call(
            "account.tax",
            "search_read",
            domain=[["type_tax_use", "=", "purchase"], ["amount_type", "=", "percent"]],
            fields=["id", "name", "amount"],
        )
        return [PurchaseTax(row["id"], row["name"], Decimal(str(row["amount"]))) for row in rows]

    def find_partner(self, nif: str | None, name: str | None) -> int | None:
        """Find a partner by ``vat``; by exact name only when there is no valid VAT id.

        Portuguese NIFs are matched with and without the ``PT`` prefix (production stores
        ``PT#########``); foreign VAT ids are matched as given (``IE…``, ``NL…B..``). A
        known VAT id that is not in Odoo means a new supplier: matching by name then could
        attach the bill to someone else.
        """
        domains = []
        parsed = parse_vat_id(nif) if nif else None
        if parsed is not None:
            variants = (
                [f"PT{parsed.number}", parsed.number]
                if parsed.country == "PT"
                else [parsed.canonical]
            )
            domains.append([["vat", "in", variants]])
        if name and parsed is None:
            domains.append([["name", "=ilike", name]])
        for domain in domains:
            ids = self.call("res.partner", "search", domain=domain, limit=1)
            if ids:
                return int(ids[0])
        return None

    def create_partner(self, nif: str, name: str) -> int:
        """Create a company partner tagged as created via Telegram."""
        tag_id = self._ensure_partner_tag()
        (partner_id,) = self.call(
            "res.partner",
            "create",
            vals_list=[
                {
                    "name": name,
                    "is_company": True,
                    "vat": _odoo_vat(nif),
                    "category_id": [[4, tag_id]],
                }
            ],
        )
        return int(partner_id)

    def bill_exists(self, partner_id: int, reference: str) -> bool:
        """Vendor bill (any state) with the same partner and reference."""
        count = self.call(
            "account.move",
            "search_count",
            domain=[
                ["move_type", "=", "in_invoice"],
                ["partner_id", "=", partner_id],
                ["ref", "=", reference],
            ],
        )
        return int(count) > 0

    def create_draft_bill(self, draft: BillDraft) -> int:
        """Create a draft ``in_invoice`` with one line per rate and the original attachment.

        Tags are written into the narration until Phase 3 maps them to an Odoo field.
        """
        note = draft.note + (f"\nEtiquetas: {', '.join(draft.tags)}" if draft.tags else "")
        lines = [
            [
                0,
                0,
                {
                    "name": line.description,
                    "quantity": 1,
                    "price_unit": float(line.amount),
                    "tax_ids": [[6, 0, list(line.tax_ids)]],
                },
            ]
            for line in draft.lines
        ]
        (bill_id,) = self.call(
            "account.move",
            "create",
            vals_list=[
                {
                    "move_type": "in_invoice",
                    "partner_id": draft.partner_id,
                    "ref": draft.reference,
                    "invoice_date": draft.invoice_date.isoformat(),
                    "narration": note,
                    "invoice_line_ids": lines,
                }
            ],
        )
        if draft.attachment is not None:
            try:
                self._attach(int(bill_id), draft)
            except ReceiptFlowError:
                # Never leave a bill without its document: remove our own fresh draft so
                # the next run retries cleanly instead of seeing a duplicate.
                self.call("account.move", "unlink", [int(bill_id)])
                raise
        return int(bill_id)

    def _attachment_content_field(self) -> str:
        """``datas`` up to Odoo 19, ``raw`` from Odoo 20 (``datas`` was removed)."""
        if self._content_field is None:
            fields = self.call("ir.attachment", "fields_get", attributes=["type"])
            self._content_field = "datas" if "datas" in fields else "raw"
        return self._content_field

    def _attach(self, bill_id: int, draft: BillDraft) -> None:
        # Odoo infers the mimetype from the content and name (it is readonly from v18).
        self.call(
            "ir.attachment",
            "create",
            vals_list=[
                {
                    "name": _attachment_name(draft),
                    self._attachment_content_field(): base64.b64encode(
                        draft.attachment or b""
                    ).decode(),
                    "res_model": "account.move",
                    "res_id": bill_id,
                }
            ],
        )

    def _ensure_partner_tag(self) -> int:
        ids = self.call("res.partner.category", "search", domain=[["name", "=", PARTNER_TAG]])
        if ids:
            return int(ids[0])
        (tag_id,) = self.call("res.partner.category", "create", vals_list=[{"name": PARTNER_TAG}])
        return int(tag_id)


_EXTENSIONS = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}


def _attachment_name(draft: BillDraft) -> str:
    """File name with an extension, so Odoo detects the type."""
    name = draft.attachment_name or "documento"
    extension = _EXTENSIONS.get(draft.attachment_mime or "", "")
    return name if not extension or name.lower().endswith(extension) else name + extension


def _odoo_vat(raw: str) -> str:
    """VAT as Odoo stores it: always with the country prefix."""
    parsed = parse_vat_id(raw)
    if parsed is None:
        msg = "cannot create a partner without a valid VAT id"
        raise OdooError(msg)
    return f"{parsed.country}{parsed.number}"


class OdooJson2Client(OdooAccounting):
    """JSON-2 API: ``POST /json/2/<model>/<method>`` with a bearer API key.

    Args:
        base_url: Odoo URL.
        api_key: API key of the integration user.
        database: Sent as ``X-Odoo-Database`` (needed when the server hosts several).
        client: Shared ``httpx.Client``.
        app_env: Environment this code runs in.
        odoo_env: Environment of the Odoo instance.
        sleep: Backoff sleep, injected for tests.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        database: str,
        client: httpx.Client,
        app_env: AppEnv,
        odoo_env: AppEnv,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(app_env=app_env, odoo_env=odoo_env)
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"bearer {api_key}", "X-Odoo-Database": database}
        self._client = client
        self._sleep = sleep

    def _execute(
        self, model: str, method: str, ids: list[int] | None, params: dict[str, OdooValue]
    ) -> OdooValue:
        body = dict(params)
        if ids is not None:
            body["ids"] = ids
        url = f"{self._base_url}/json/2/{model}/{method}"
        response = send_with_retry(
            lambda: self._client.post(url, json=body, headers=self._headers),
            service="odoo",
            sleep=self._sleep,
        )
        if response.status_code != httpx.codes.OK:
            raise OdooError(_json2_error(model, method, response))
        return response.json()


def _json2_error(model: str, method: str, response: httpx.Response) -> str:
    """Status plus Odoo's error name and message (never request headers or the API key)."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    name = body.get("name", "") if isinstance(body, dict) else ""
    message = body.get("message", "") if isinstance(body, dict) else ""
    detail = " — ".join(part for part in (name, message) if part)
    return f"odoo {model}.{method} failed: HTTP {response.status_code} {detail}".strip()


class OdooXmlRpcClient(OdooAccounting):
    """XML-RPC API (``/xmlrpc/2``) for Odoo versions before 19.

    Args:
        base_url: Odoo URL.
        database: Database name.
        username: Integration user login.
        api_key: API key used as password.
        app_env: Environment this code runs in.
        odoo_env: Environment of the Odoo instance.
        proxy_factory: Builds an XML-RPC proxy for an endpoint URL (injected for tests).
    """

    def __init__(
        self,
        *,
        base_url: str,
        database: str,
        username: str,
        api_key: str,
        app_env: AppEnv,
        odoo_env: AppEnv,
        proxy_factory: Callable[[str], Any] = xmlrpc.client.ServerProxy,
    ) -> None:
        super().__init__(app_env=app_env, odoo_env=odoo_env)
        base = base_url.rstrip("/")
        self._common = proxy_factory(f"{base}/xmlrpc/2/common")
        self._models = proxy_factory(f"{base}/xmlrpc/2/object")
        self._database = database
        self._username = username
        self._api_key = api_key
        self._uid: int | None = None

    def _execute(
        self, model: str, method: str, ids: list[int] | None, params: dict[str, OdooValue]
    ) -> OdooValue:
        args: list[OdooValue] = [] if ids is None else [ids]
        uid = self._login()
        return self._rpc(
            lambda: self._models.execute_kw(
                self._database, uid, self._api_key, model, method, args, params
            ),
            f"{model}.{method}",
        )

    def _login(self) -> int:
        if self._uid is None:
            uid = self._rpc(
                lambda: self._common.authenticate(
                    self._database, self._username, self._api_key, {}
                ),
                "authenticate",
            )
            if not uid:
                msg = "odoo authentication failed"
                raise OdooError(msg)
            self._uid = int(uid)
        return self._uid

    @staticmethod
    def _rpc(call: Callable[[], OdooValue], what: str) -> OdooValue:
        try:
            return call()
        except xmlrpc.client.Fault as err:
            msg = (
                f"odoo {what} failed: {err.faultString.splitlines()[-1] if err.faultString else ''}"
            )
            raise OdooError(msg) from err
        except (OSError, xmlrpc.client.ProtocolError) as err:
            msg = f"odoo unavailable: {type(err).__name__}"
            raise TransientError(msg) from err


def fetch_version_info(base_url: str, client: httpx.Client) -> dict[str, OdooValue]:
    """Read the public ``/web/webclient/version_info`` route (JSON-RPC, no auth).

    Returns:
        Odoo's ``result`` object (``server_version``, ``server_version_info``, …).

    Raises:
        OdooError: The endpoint did not answer with version information.
    """
    url = f"{base_url.rstrip('/')}/web/webclient/version_info"
    body = {"jsonrpc": "2.0", "method": "call", "params": {}}
    response = send_with_retry(lambda: client.post(url, json=body), service="odoo")
    try:
        result = response.json()["result"]
        if not result["server_version_info"]:
            raise KeyError("server_version_info")
    except (ValueError, KeyError, IndexError, TypeError) as err:
        msg = f"could not read the Odoo version (HTTP {response.status_code})"
        raise OdooError(msg) from err
    return result


def parse_major_version(value: object) -> int:
    """Major version from ``server_version_info[0]``: ``19`` or ``"saas~20"`` (Odoo Online).

    Raises:
        OdooError: The value holds no version number.
    """
    match = re.search(r"\d+", str(value))
    if match is None:
        msg = f"unrecognised Odoo version: {value!r}"
        raise OdooError(msg)
    return int(match.group())


def detect_major_version(base_url: str, client: httpx.Client) -> int:
    """Odoo's major version (e.g. 19).

    Raises:
        OdooError: The endpoint did not answer with a version.
    """
    try:
        return parse_major_version(fetch_version_info(base_url, client)["server_version_info"][0])
    except (ValueError, TypeError) as err:
        msg = "could not detect the Odoo version"
        raise OdooError(msg) from err


class ReadOnlyViolationError(OdooError):
    """A non-read method was attempted through a read-only client (no request was sent)."""


class ReadOnlyOdoo:
    """Wraps an Odoo client and lets only read methods through.

    The check runs before anything is sent, so a refused call never reaches the network.
    Use it for production checks and discovery.

    Args:
        odoo: Any object with Odoo's ``call(model, method, ids=None, **params)``.
    """

    READ_METHODS = frozenset(
        {"search_read", "read", "search", "search_count", "fields_get", "name_search"}
    )

    def __init__(self, odoo: "OdooCaller") -> None:
        self._odoo = odoo

    def call(
        self, model: str, method: str, ids: list[int] | None = None, **params: OdooValue
    ) -> OdooValue:
        """Call a read method.

        Raises:
            ReadOnlyViolationError: ``method`` is not a read method.
        """
        if method not in self.READ_METHODS:
            msg = f"read-only client refused {model}.{method}"
            raise ReadOnlyViolationError(msg)
        return self._odoo.call(model, method, ids, **params)


class OdooCaller(Protocol):
    """Anything exposing Odoo's ``call`` (the real clients, or fakes in tests)."""

    def call(
        self, model: str, method: str, ids: list[int] | None = None, **params: OdooValue
    ) -> OdooValue:
        """Call ``model.method``."""
        ...
