import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from itertools import batched
from types import TracebackType
from typing import NamedTuple, Protocol, Self
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID

import clickhouse_connect
from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import ClickHouseError
from pydantic import BaseModel, ConfigDict, Field

from generator.models import FraudLabel, FraudScenario, Payment

BATCH_SIZE = 10_000

PAYMENTS_TABLE = "payments"
CLIENT_DAILY_TABLE = "client_daily"
LABELS_TABLE = "fraud_labels"
PAYMENT_COLUMNS = (
    "id",
    "ts",
    "client_id",
    "card_id",
    "merchant_id",
    "device_id",
    "operation",
    "status",
    "counterparty_id",
    "amount_kopecks",
    "currency",
    "country",
    "mcc",
)
LABEL_COLUMNS = ("payment_id", "scenario", "case_id", "client_id")

type PaymentRow = tuple[
    UUID, datetime, UUID, UUID, UUID, UUID | None, str, str, UUID | None, int, str, str, str
]
type LabelRow = tuple[UUID, str, UUID, UUID]


class ClickHouseSettings(BaseModel):
    model_config = ConfigDict(frozen=True, validate_by_name=True, validate_by_alias=True)

    host: str = Field(default="localhost", validation_alias="CLICKHOUSE_HOST")
    port: int = Field(default=8123, ge=1, le=65535, validation_alias="CLICKHOUSE_HTTP_PORT")
    username: str = Field(default="default", validation_alias="CLICKHOUSE_USER")
    password: str = Field(validation_alias="CLICKHOUSE_PASSWORD")
    database: str = Field(default="antifraud", validation_alias="CLICKHOUSE_DB")
    truth_database: str = Field(default="antifraud_truth", validation_alias="CLICKHOUSE_TRUTH_DB")

    @classmethod
    def from_env(cls, env: Mapping[str, str], url: str | None = None) -> "ClickHouseSettings":
        names = {field.validation_alias for field in cls.model_fields.values()}
        values = {name: value.strip() for name, value in env.items() if name in names}
        values = {name: value for name, value in values.items() if value}
        if url is not None:
            values.update(_url_values(url))
        return cls.model_validate(values)

    def url(self) -> str:
        return f"http://{self.username}@{self.host}:{self.port}/{self.database}"


class Inserter(Protocol):
    def insert(
        self, table: str, data: Sequence[Sequence[object]], column_names: Sequence[str]
    ) -> object: ...


class Stored(NamedTuple):
    payments: int
    labels: int


class Sink(Protocol):
    def write(
        self,
        payments: Sequence[Payment],
        labels: Sequence[FraudLabel],
        timezones: Mapping[UUID, str],
    ) -> Stored | None: ...


class ClickHouseSink:
    def __init__(self, client: Client, truth_database: str) -> None:
        self._client = client
        self._truth_database = truth_database

    @classmethod
    def connect(cls, settings: "ClickHouseSettings") -> Self:
        return cls(get_clickhouse_client(settings), settings.truth_database)

    def write(
        self,
        payments: Sequence[Payment],
        labels: Sequence[FraudLabel],
        timezones: Mapping[UUID, str],
    ) -> Stored:
        replace_dataset(self._client, payments, labels, self._truth_database)
        return Stored(
            count_rows(self._client, PAYMENTS_TABLE),
            count_rows(self._client, labels_table(self._truth_database)),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class DryRunSink:
    def __init__(self) -> None:
        self.payments: list[Payment] = []
        self.labels: list[FraudLabel] = []

    def write(
        self,
        payments: Sequence[Payment],
        labels: Sequence[FraudLabel],
        timezones: Mapping[UUID, str],
    ) -> Stored | None:
        self.payments = list(payments)
        self.labels = list(labels)
        return None


class Written(NamedTuple):
    payments: int
    labels: int


class ScenarioStats(NamedTuple):
    scenario: FraudScenario
    episodes: int
    payments: int


def get_clickhouse_client(settings: ClickHouseSettings) -> Client:
    return clickhouse_connect.get_client(
        host=settings.host,
        port=settings.port,
        username=settings.username,
        password=settings.password,
        database=settings.database,
    )


def payment_to_tuple(payment: Payment) -> PaymentRow:
    return (
        payment.id,
        payment.ts,
        payment.client_id,
        payment.card_id,
        payment.merchant_id,
        payment.device_id,
        payment.operation,
        payment.status,
        payment.counterparty_id,
        payment.amount_kopecks,
        payment.currency,
        payment.country,
        payment.mcc,
    )


def label_to_tuple(label: FraudLabel) -> LabelRow:
    return (label.payment_id, label.scenario, label.case_id, label.client_id)


def write_payments(client: Inserter, payments: Iterable[Payment]) -> int:
    rows = (payment_to_tuple(p) for p in payments)
    return _write(client, PAYMENTS_TABLE, PAYMENT_COLUMNS, rows)


def labels_table(truth_database: str) -> str:
    return f"{truth_database}.{LABELS_TABLE}"


def write_labels(client: Inserter, labels: Iterable[FraudLabel], truth_database: str) -> int:
    rows = (label_to_tuple(label) for label in labels)
    return _write(client, labels_table(truth_database), LABEL_COLUMNS, rows)


def truncate(client: Client, truth_database: str) -> None:
    for table in (PAYMENTS_TABLE, CLIENT_DAILY_TABLE, labels_table(truth_database)):
        client.command(f"TRUNCATE TABLE {table}")


def replace_dataset(
    client: Client,
    payments: Iterable[Payment],
    labels: Iterable[FraudLabel],
    truth_database: str,
) -> Written:
    truncate(client, truth_database)
    return Written(write_payments(client, payments), write_labels(client, labels, truth_database))


def count_rows(client: Client, table: str) -> int:
    return int(client.query(f"SELECT count() FROM {table}").result_rows[0][0])


def fraud_by_scenario(client: Client, truth_database: str) -> list[ScenarioStats]:
    result = client.query(
        f"SELECT l.scenario, uniqExact(l.case_id), count() "
        f"FROM {labels_table(truth_database)} AS l "
        f"INNER JOIN {PAYMENTS_TABLE} AS p ON p.id = l.payment_id "
        f"GROUP BY l.scenario ORDER BY l.scenario"
    )
    return [
        ScenarioStats(FraudScenario(scenario), int(episodes), int(payments))
        for scenario, episodes, payments in result.result_rows
    ]


def describe_error(err: ClickHouseError) -> str:
    text = str(err)
    if match := _NO_CONNECTION.search(text):
        return f"server unreachable ({match.group(1).strip()})"
    if match := _DB_EXCEPTION.search(text):
        message = match.group(1).strip()
        if _MISSING_SCHEMA.search(message):
            return f"{message}; run make migrate"
        return message
    first_line = text.strip().splitlines()[0] if text.strip() else type(err).__name__
    return first_line[:200]


_NO_CONNECTION = re.compile(r"Failed to establish a new connection: \[Errno \d+\] ([^\"')]+)")
_DB_EXCEPTION = re.compile(r"DB::Exception: (.+?)(?: \(for url [^)]*\))?$", re.MULTILINE)
_MISSING_SCHEMA = re.compile(r"\((UNKNOWN_DATABASE|UNKNOWN_TABLE)\)")


def _url_values(url: str) -> dict[str, str]:
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        raise ValueError("ClickHouse URL must look like http://user@host:8123/database")
    if parts.password is not None:
        raise ValueError(
            "ClickHouse URL must not contain a password, it would show in the process list: "
            "set CLICKHOUSE_PASSWORD instead"
        )
    values = {"CLICKHOUSE_HOST": parts.hostname}
    if parts.port is not None:
        values["CLICKHOUSE_HTTP_PORT"] = str(parts.port)
    if parts.username:
        values["CLICKHOUSE_USER"] = unquote(parts.username)
    if database := parts.path.strip("/"):
        values["CLICKHOUSE_DB"] = database
        values["CLICKHOUSE_TRUTH_DB"] = f"{database}_truth"
    if truth := parse_qs(parts.query).get("truth_database"):
        values["CLICKHOUSE_TRUTH_DB"] = truth[-1]
    return values


def _write(
    client: Inserter, table: str, columns: Sequence[str], rows: Iterable[Sequence[object]]
) -> int:
    written = 0
    for batch in batched(rows, BATCH_SIZE):
        client.insert(table, batch, column_names=columns)
        written += len(batch)
    return written
