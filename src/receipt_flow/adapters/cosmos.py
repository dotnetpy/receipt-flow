"""Cosmos DB for NoSQL stores (free tier, shared database throughput).

Containers per environment: ``{env}-messages``, ``{env}-errors``, ``{env}-posted``
(partition key ``/chat_id``) and ``{env}-runs`` (partition key ``/month``). See ADR-0004
for the partition-key choice. Every document carries ``schema_version``.

Documents are (de)serialized with pydantic ``TypeAdapter`` over the frozen dataclasses,
so the storage format follows the domain types instead of hand-written mappings.
"""

from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from azure.core.exceptions import ServiceRequestError, ServiceResponseError
from azure.cosmos.exceptions import (
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)
from pydantic import TypeAdapter

from receipt_flow.domain.models import DuplicateKeys, ErrorStatus, MessageStatus
from receipt_flow.errors import ReceiptFlowError, TransientError
from receipt_flow.pipeline.records import IngestedMessage, PipelineError, RunSummary

SCHEMA_VERSION = 1
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500

type Document = dict[str, Any]

_MESSAGE = TypeAdapter(IngestedMessage)
_ERROR = TypeAdapter(PipelineError)
_RUN = TypeAdapter(RunSummary)
_COSMOS_FIELDS = frozenset(
    {"id", "schema_version", "_rid", "_self", "_etag", "_attachments", "_ts"}
)

LISBON = ZoneInfo("Europe/Lisbon")


class CosmosStorageError(ReceiptFlowError):
    """Cosmos DB rejected a request."""


class Container(Protocol):
    """The subset of ``azure.cosmos.ContainerProxy`` used here (fakes implement it)."""

    def create_item(self, body: Document) -> Document:
        """Insert; raise ``CosmosResourceExistsError`` when the id exists."""
        ...

    def upsert_item(self, body: Document) -> Document:
        """Insert or replace."""
        ...

    def read_item(self, item: str, partition_key: Any) -> Document:  # noqa: ANN401 - SDK type
        """Point read."""
        ...

    def query_items(self, query: str, **kwargs: Any) -> Iterable[Any]:  # noqa: ANN401
        """SQL query."""
        ...


def _iso_z(moment: datetime) -> str:
    """UTC ISO string as stored by pydantic (``…Z``), for range queries."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _guard[T](call: Callable[[], T]) -> T:
    try:
        return call()
    except (ServiceRequestError, ServiceResponseError) as err:
        msg = f"cosmos unavailable: {type(err).__name__}"
        raise TransientError(msg) from err
    except CosmosHttpResponseError as err:
        status = err.status_code or 0
        if status == HTTP_TOO_MANY_REQUESTS or status >= HTTP_SERVER_ERROR:
            msg = f"cosmos unavailable: HTTP {status}"
            raise TransientError(msg) from err
        msg = f"cosmos request failed: HTTP {status}"
        raise CosmosStorageError(msg) from err


def _strip(document: Document) -> Document:
    return {key: value for key, value in document.items() if key not in _COSMOS_FIELDS}


class CosmosMessageStore:
    """Implements :class:`receipt_flow.ports.MessageStore`."""

    def __init__(self, container: Container) -> None:
        self._container = container

    def add_if_new(self, message: IngestedMessage) -> bool:
        """Insert; False when the message was already stored (webhook retries)."""
        try:
            _guard(lambda: self._container.create_item(self._document(message)))
        except CosmosStorageError as err:
            if isinstance(err.__cause__, CosmosResourceExistsError):
                return False
            raise
        return True

    def received_between(self, start: datetime, end: datetime) -> list[IngestedMessage]:
        """Messages sent in ``[start, end)`` (cross-partition; a day is small)."""
        rows = _guard(
            lambda: list(
                self._container.query_items(
                    "SELECT * FROM c WHERE c.sent_at >= @start AND c.sent_at < @end",
                    parameters=[
                        {"name": "@start", "value": _iso_z(start)},
                        {"name": "@end", "value": _iso_z(end)},
                    ],
                    enable_cross_partition_query=True,
                )
            )
        )
        return [_MESSAGE.validate_python(_strip(row)) for row in rows]

    def pending(self) -> list[IngestedMessage]:
        """Messages in ``PENDING`` or ``RETRY``."""
        query = "SELECT * FROM c WHERE c.status IN (@pending, @retry)"
        parameters = [
            {"name": "@pending", "value": MessageStatus.PENDING.value},
            {"name": "@retry", "value": MessageStatus.RETRY.value},
        ]
        rows = _guard(
            lambda: list(
                self._container.query_items(
                    query, parameters=parameters, enable_cross_partition_query=True
                )
            )
        )
        return [_MESSAGE.validate_python(_strip(row)) for row in rows]

    def get(self, chat_id: int, message_id: int) -> IngestedMessage | None:
        """Point read."""
        try:
            row = _guard(lambda: self._container.read_item(f"{chat_id}:{message_id}", chat_id))
        except CosmosStorageError as err:
            if isinstance(err.__cause__, CosmosResourceNotFoundError):
                return None
            raise
        return _MESSAGE.validate_python(_strip(row))

    def save(self, message: IngestedMessage) -> None:
        """Upsert."""
        _guard(lambda: self._container.upsert_item(self._document(message)))

    @staticmethod
    def _document(message: IngestedMessage) -> Document:
        return {
            "id": message.key,
            "schema_version": SCHEMA_VERSION,
            **_MESSAGE.dump_python(message, mode="json"),
        }


class CosmosErrorStore:
    """Implements :class:`receipt_flow.ports.ErrorStore`."""

    def __init__(self, container: Container) -> None:
        self._container = container

    def save(self, error: PipelineError) -> None:
        """Upsert."""
        document = {
            "id": error.key,
            "schema_version": SCHEMA_VERSION,
            **_ERROR.dump_python(error, mode="json"),
        }
        _guard(lambda: self._container.upsert_item(document))

    def find_by_message(self, chat_id: int, message_id: int) -> PipelineError | None:
        """Error whose messages or notification include ``message_id``."""
        query = (
            "SELECT * FROM c WHERE ARRAY_CONTAINS(c.message_ids, @id) "
            "OR c.notification_message_id = @id"
        )
        rows = self._query(query, [{"name": "@id", "value": message_id}], chat_id)
        return rows[0] if rows else None

    def find_by_alert(self, alert_message_id: int) -> PipelineError | None:
        """Cross-partition: the alert lives in the errors group, not the error's chat."""
        rows = self._query(
            "SELECT * FROM c WHERE c.alert_message_id = @id",
            [{"name": "@id", "value": alert_message_id}],
            None,
        )
        return rows[0] if rows else None

    def unresolved(self) -> list[PipelineError]:
        """``OPEN`` or ``RESUBMITTED`` errors."""
        query = "SELECT * FROM c WHERE c.status IN (@open, @resubmitted)"
        parameters = [
            {"name": "@open", "value": ErrorStatus.OPEN.value},
            {"name": "@resubmitted", "value": ErrorStatus.RESUBMITTED.value},
        ]
        return self._query(query, parameters, None)

    def _query(
        self, query: str, parameters: list[Document], chat_id: int | None
    ) -> list[PipelineError]:
        scope: dict[str, Any] = (
            {"enable_cross_partition_query": True}
            if chat_id is None
            else {"partition_key": chat_id}
        )
        rows = _guard(
            lambda: list(self._container.query_items(query, parameters=parameters, **scope))
        )
        return [_ERROR.validate_python(_strip(row)) for row in rows]


class CosmosPostedStore:
    """Implements :class:`receipt_flow.ports.PostedStore` for one chat."""

    def __init__(self, container: Container, chat_id: int) -> None:
        self._container = container
        self._chat_id = chat_id

    def is_duplicate(self, keys: DuplicateKeys) -> bool:
        """Any posted bill sharing a key."""
        clauses: list[str] = []
        parameters: list[Document] = []
        if keys.file_sha256:
            clauses.append("c.file_sha256 = @sha")
            parameters.append({"name": "@sha", "value": keys.file_sha256})
        if keys.atcud:
            clauses.append("c.atcud = @atcud")
            parameters.append({"name": "@atcud", "value": keys.atcud})
        if keys.supplier_document:
            clauses.append("(c.supplier_nif = @nif AND c.document_number = @number)")
            parameters.append({"name": "@nif", "value": keys.supplier_document[0]})
            parameters.append({"name": "@number", "value": keys.supplier_document[1]})
        if not clauses:
            return False
        query = f"SELECT VALUE COUNT(1) FROM c WHERE {' OR '.join(clauses)}"  # noqa: S608 - fixed clauses, values are parameters
        rows = _guard(
            lambda: list(
                self._container.query_items(
                    query, parameters=parameters, partition_key=self._chat_id
                )
            )
        )
        return bool(rows and int(rows[0]) > 0)

    def add(self, keys: DuplicateKeys, bill_id: int, message_ids: Sequence[int]) -> None:
        """Record a posted bill."""
        nif, number = keys.supplier_document or (None, None)
        document = {
            "id": f"bill-{bill_id}",
            "schema_version": SCHEMA_VERSION,
            "chat_id": self._chat_id,
            "bill_id": bill_id,
            "message_ids": list(message_ids),
            "file_sha256": keys.file_sha256,
            "atcud": keys.atcud,
            "supplier_nif": nif,
            "document_number": number,
        }
        _guard(lambda: self._container.upsert_item(document))


class CosmosRunStore:
    """Implements :class:`receipt_flow.ports.RunStore`."""

    def __init__(self, container: Container) -> None:
        self._container = container

    def save(self, run: RunSummary) -> None:
        """Upsert, partitioned by month for cheap dashboard listings."""
        document = {
            "id": run.run_id,
            "schema_version": SCHEMA_VERSION,
            "month": run.started_at.strftime("%Y-%m"),
            **_RUN.dump_python(run, mode="json"),
        }
        _guard(lambda: self._container.upsert_item(document))

    def runs_on(self, day: date) -> list[RunSummary]:
        """Runs of a Lisbon day (UTC range; the day's month partition)."""
        start = datetime.combine(day, time(), LISBON).astimezone(UTC)
        end = start + timedelta(days=1)
        rows = _guard(
            lambda: list(
                self._container.query_items(
                    "SELECT * FROM c WHERE c.started_at >= @start AND c.started_at < @end",
                    parameters=[
                        {"name": "@start", "value": _iso_z(start)},
                        {"name": "@end", "value": _iso_z(end)},
                    ],
                    enable_cross_partition_query=True,
                )
            )
        )
        return [_RUN.validate_python(_strip(row)) for row in rows]

    def report_sent_on(self, day: date) -> bool:
        """Single-partition query (the day's month)."""
        rows = _guard(
            lambda: list(
                self._container.query_items(
                    "SELECT VALUE COUNT(1) FROM c WHERE c.report_date = @day",
                    parameters=[{"name": "@day", "value": day.isoformat()}],
                    partition_key=day.strftime("%Y-%m"),
                )
            )
        )
        return bool(rows and rows[0])
