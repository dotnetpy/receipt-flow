"""Blob Storage file store (raw files under ``raw/``, reports under ``reports/``)."""

from collections.abc import Callable
from typing import Protocol

from azure.core.exceptions import (
    HttpResponseError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)
from azure.storage.blob import ContentSettings

from receipt_flow.errors import ReceiptFlowError, TransientError

HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500


class BlobStorageError(ReceiptFlowError):
    """Blob Storage rejected a request or the blob does not exist."""


class _Downloader(Protocol):
    def readall(self) -> bytes: ...


class BlobContainer(Protocol):
    """The subset of ``azure.storage.blob.ContainerClient`` used here."""

    def upload_blob(
        self, name: str, data: bytes, *, overwrite: bool, content_settings: ContentSettings
    ) -> object:
        """Upload."""
        ...

    def download_blob(self, blob: str) -> _Downloader:
        """Download."""
        ...


class BlobFileStore:
    """Implements :class:`receipt_flow.ports.FileStore`."""

    def __init__(self, container: BlobContainer) -> None:
        self._container = container

    def put(self, path: str, content: bytes, content_type: str) -> None:
        """Write, overwriting (re-runs are idempotent)."""
        settings = ContentSettings(content_type=content_type)
        _guard(
            lambda: self._container.upload_blob(
                path, content, overwrite=True, content_settings=settings
            )
        )

    def get(self, path: str) -> bytes:
        """Read a blob."""
        return _guard(lambda: self._container.download_blob(path).readall())


def _guard[T](call: Callable[[], T]) -> T:
    try:
        return call()
    except (ServiceRequestError, ServiceResponseError) as err:
        msg = f"blob storage unavailable: {type(err).__name__}"
        raise TransientError(msg) from err
    except ResourceNotFoundError as err:
        msg = "blob not found"
        raise BlobStorageError(msg) from err
    except HttpResponseError as err:
        status = err.status_code or 0
        if status == HTTP_TOO_MANY_REQUESTS or status >= HTTP_SERVER_ERROR:
            msg = f"blob storage unavailable: HTTP {status}"
            raise TransientError(msg) from err
        msg = f"blob storage request failed: HTTP {status}"
        raise BlobStorageError(msg) from err
