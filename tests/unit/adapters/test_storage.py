from datetime import UTC, datetime
from decimal import Decimal

import pytest
from azure.core.exceptions import (
    HttpResponseError,
    ResourceNotFoundError,
    ServiceRequestError,
)
from azure.cosmos.exceptions import (
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from receipt_flow.adapters.blob import BlobFileStore, BlobStorageError
from receipt_flow.adapters.cosmos import (
    SCHEMA_VERSION,
    CosmosErrorStore,
    CosmosMessageStore,
    CosmosPostedStore,
    CosmosRunStore,
    CosmosStorageError,
)
from receipt_flow.domain.models import DuplicateKeys, ErrorReason, ErrorStatus, MessageStatus
from receipt_flow.errors import TransientError
from receipt_flow.pipeline.records import PipelineError, RunSummary
from tests.fixtures.pipeline import CHAT_ID, message

NOW = datetime(2024, 6, 30, tzinfo=UTC)


class FakeContainer:
    """Records documents; queries are answered from a canned list."""

    def __init__(self, query_result=None, error=None):
        self.docs: dict[str, dict] = {}
        self.queries: list[tuple[str, dict]] = []
        self.query_result = query_result if query_result is not None else []
        self.error = error

    def _fail(self):
        if self.error:
            raise self.error

    def create_item(self, body):
        self._fail()
        if body["id"] in self.docs:
            raise CosmosResourceExistsError(message="exists")
        self.docs[body["id"]] = body | {"_rid": "x", "_ts": 1}
        return body

    def upsert_item(self, body):
        self._fail()
        self.docs[body["id"]] = body | {"_etag": "e"}
        return body

    def read_item(self, item, partition_key):
        self._fail()
        if item not in self.docs:
            raise CosmosResourceNotFoundError(message="missing")
        return self.docs[item]

    def query_items(self, query, **kwargs):
        self._fail()
        self.queries.append((query, kwargs))
        return iter(self.query_result)


def test_message_round_trip_and_idempotent_insert():
    container = FakeContainer()
    store = CosmosMessageStore(container)
    original = message(1, text="olá")
    assert store.add_if_new(original)
    assert not store.add_if_new(original)
    stored = container.docs[f"{CHAT_ID}:1"]
    assert (stored["schema_version"], stored["status"], stored["sent_at"]) == (
        SCHEMA_VERSION, "PENDING", "2024-06-30T10:00:00Z",
    )  # fmt: skip
    assert store.get(CHAT_ID, 1) == original
    assert store.get(CHAT_ID, 2) is None


def test_pending_query_and_save():
    original = message(1)
    container = FakeContainer()
    store = CosmosMessageStore(container)
    store.save(original)
    container.query_result = list(container.docs.values())
    assert store.pending() == [original]
    query, kwargs = container.queries[0]
    assert "c.status IN" in query
    assert kwargs["enable_cross_partition_query"] is True
    assert {p["value"] for p in kwargs["parameters"]} == {
        MessageStatus.PENDING,
        MessageStatus.RETRY,
    }


def test_error_store_round_trip():
    error = PipelineError(
        CHAT_ID, 1, (1, 2), 5, ErrorReason.MISSING_TOTAL, ErrorStatus.OPEN, NOW, NOW,
        notification_message_id=9, total=Decimal("12.30"),
    )  # fmt: skip
    container = FakeContainer()
    store = CosmosErrorStore(container)
    store.save(error)
    stored = container.docs[f"{CHAT_ID}:1"]
    assert stored["total"] == "12.30"
    container.query_result = [stored]
    assert store.find_by_message(CHAT_ID, 9) == error
    assert container.queries[-1][1]["partition_key"] == CHAT_ID
    assert store.unresolved() == [error]
    container.query_result = []
    assert store.find_by_message(CHAT_ID, 3) is None


def test_posted_store_queries_only_known_keys():
    container = FakeContainer(query_result=[1])
    store = CosmosPostedStore(container, CHAT_ID)
    assert store.is_duplicate(DuplicateKeys(atcud="A-1", supplier_document=("501234560", "FT 1")))
    query, kwargs = container.queries[0]
    assert "c.atcud = @atcud" in query
    assert "c.file_sha256" not in query
    assert kwargs["partition_key"] == CHAT_ID
    assert not store.is_duplicate(DuplicateKeys())
    container.query_result = [0]
    assert not store.is_duplicate(DuplicateKeys(file_sha256="h"))


def test_posted_store_add():
    container = FakeContainer()
    CosmosPostedStore(container, CHAT_ID).add(
        DuplicateKeys("h", ("501234560", "FT 1"), "A-1"), 99, [1, 2]
    )
    doc = container.docs["bill-99"]
    assert (doc["chat_id"], doc["supplier_nif"], doc["document_number"], doc["message_ids"]) == (
        CHAT_ID, "501234560", "FT 1", [1, 2],
    )  # fmt: skip


def test_run_store_partitions_by_month():
    container = FakeContainer()
    CosmosRunStore(container).save(RunSummary("r1", NOW, NOW, by_source={"qr": 1}))
    assert container.docs["r1"]["month"] == "2024-06"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (CosmosHttpResponseError(status_code=429, message="busy"), TransientError),
        (CosmosHttpResponseError(status_code=503, message="down"), TransientError),
        (ServiceRequestError("dns"), TransientError),
        (CosmosHttpResponseError(status_code=400, message="bad"), CosmosStorageError),
    ],
)
def test_cosmos_error_mapping(error, expected):
    store = CosmosMessageStore(FakeContainer(error=error))
    with pytest.raises(expected):
        store.save(message(1))


@pytest.mark.parametrize("call", ["add", "get"])
def test_cosmos_other_errors_propagate(call):
    store = CosmosMessageStore(
        FakeContainer(error=CosmosHttpResponseError(status_code=401, message="x"))
    )
    with pytest.raises(CosmosStorageError):
        store.add_if_new(message(1)) if call == "add" else store.get(CHAT_ID, 1)


class FakeDownloader:
    def __init__(self, data):
        self.data = data

    def readall(self):
        return self.data


class FakeBlobs:
    def __init__(self, error=None):
        self.blobs: dict[str, tuple[bytes, str]] = {}
        self.error = error

    def upload_blob(self, name, data, *, overwrite, content_settings):
        if self.error:
            raise self.error
        assert overwrite
        self.blobs[name] = (data, content_settings.content_type)

    def download_blob(self, blob):
        if blob not in self.blobs:
            raise ResourceNotFoundError("missing")
        return FakeDownloader(self.blobs[blob][0])


def test_blob_put_get():
    blobs = FakeBlobs()
    store = BlobFileStore(blobs)
    store.put("raw/1.jpg", b"x", "image/jpeg")
    assert blobs.blobs["raw/1.jpg"] == (b"x", "image/jpeg")
    assert store.get("raw/1.jpg") == b"x"
    with pytest.raises(BlobStorageError, match="not found"):
        store.get("raw/2.jpg")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ServiceRequestError("dns"), TransientError),
        (HttpResponseError(message="busy", response=None), BlobStorageError),
    ],
)
def test_blob_error_mapping(error, expected):
    with pytest.raises(expected):
        BlobFileStore(FakeBlobs(error=error)).put("a", b"", "text/plain")


def test_blob_server_error_is_transient():
    error = HttpResponseError(message="down")
    error.status_code = 503
    with pytest.raises(TransientError):
        BlobFileStore(FakeBlobs(error=error)).put("a", b"", "text/plain")
