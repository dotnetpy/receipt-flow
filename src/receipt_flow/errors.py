"""Exception hierarchy.

Every error raised by ReceiptFlow derives from :class:`ReceiptFlowError`, so callers at the
edges (Function triggers, CLI) can tell our failures apart from bugs in third-party code.
The split between *transient* and *data* errors drives retry behaviour (brief §8.6).
"""


class ReceiptFlowError(Exception):
    """Base class for all ReceiptFlow errors."""


class ConfigError(ReceiptFlowError):
    """Configuration is missing or inconsistent."""


class ExtractionError(ReceiptFlowError):
    """A document or message could not be parsed into receipt data."""


class QrPayloadError(ExtractionError):
    """An AT QR payload is malformed or misses mandatory fields."""


class ValidationError(ReceiptFlowError):
    """Extracted data breaks a deterministic business rule."""


class TransientError(ReceiptFlowError):
    """A temporary failure (network, quota, service down); safe to retry later."""


class OdooError(ReceiptFlowError):
    """Odoo rejected a request or returned an unexpected response."""


class QuotaExceededError(TransientError):
    """A free-tier quota is exhausted; the next layer (or the next run) should handle it."""


class ProductionWriteError(OdooError):
    """Refused to write to production Odoo outside ``APP_ENV=prod``."""
