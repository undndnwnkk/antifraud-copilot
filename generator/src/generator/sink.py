"""Writes generated payments and fraud labels to ClickHouse."""

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from itertools import batched
from typing import NamedTuple, Protocol
from uuid import UUID

import clickhouse_connect
from clickhouse_connect.driver.client import Client
from pydantic import BaseModel, ConfigDict, Field

from generator.models import FraudLabel, FraudScenario, Payment

BATCH_SIZE = 10_000

PAYMENTS_TABLE = "payments"
LABELS_TABLE = "fraud_labels"
PAYMENT_COLUMNS = (
    "id",
    "ts",
    "client_id",
    "card_id",
    "merchant_id",
    "device_id",
    "operation",
    "counterparty_id",
    "amount_kopecks",
    "currency",
    "country",
    "mcc",
)
LABEL_COLUMNS = ("payment_id", "scenario", "case_id", "client_id")

ENV_VARS = {
    "host": "CLICKHOUSE_HOST",
    "port": "CLICKHOUSE_HTTP_PORT",
    "username": "CLICKHOUSE_USER",
    "password": "CLICKHOUSE_PASSWORD",
    "database": "CLICKHOUSE_DB",
    "truth_database": "CLICKHOUSE_TRUTH_DB",
}

type PaymentRow = tuple[
    UUID, datetime, UUID, UUID, UUID, UUID | None, str, UUID | None, int, str, str, str
]
type LabelRow = tuple[UUID, str, UUID, UUID]


class ClickHouseSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    host: str = "localhost"
    port: int = Field(default=8123, ge=1, le=65535)
    username: str = "default"
    password: str = "clickhouse"
    database: str = "antifraud"
    truth_database: str = "antifraud_truth"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "ClickHouseSettings":
        """Unset or blank variables fall back to defaults; malformed ones raise ValidationError."""
        values = {
            field: env[var].strip() for field, var in ENV_VARS.items() if env.get(var, "").strip()
        }
        return cls.model_validate(values)


class Inserter(Protocol):
    """The part of the ClickHouse client the writers need; lets tests pass a fake."""

    def insert(
        self, table: str, data: Sequence[Sequence[object]], column_names: Sequence[str]
    ) -> object: ...


class Written(NamedTuple):
    payments: int
    labels: int


class ScenarioStats(NamedTuple):
    scenario: FraudScenario
    episodes: int
    payments: int


def get_clickhouse_client(settings: ClickHouseSettings) -> Client:
    """Opens an HTTP client; fails right away on a wrong host or password."""
    return clickhouse_connect.get_client(
        host=settings.host,
        port=settings.port,
        username=settings.username,
        password=settings.password,
        database=settings.database,
    )


def payment_to_tuple(payment: Payment) -> PaymentRow:
    """Values in PAYMENT_COLUMNS order. UUID and aware datetime go to the client as is."""
    return (
        payment.id,
        payment.ts,
        payment.client_id,
        payment.card_id,
        payment.merchant_id,
        payment.device_id,
        payment.operation,
        payment.counterparty_id,
        payment.amount_kopecks,
        payment.currency,
        payment.country,
        payment.mcc,
    )


def label_to_tuple(label: FraudLabel) -> LabelRow:
    """Values in LABEL_COLUMNS order."""
    return (label.payment_id, label.scenario, label.case_id, label.client_id)


def write_payments(client: Inserter, payments: Iterable[Payment]) -> int:
    """Appends payments in batches of BATCH_SIZE. Returns the number of rows written."""
    rows = (payment_to_tuple(p) for p in payments)
    return _write(client, PAYMENTS_TABLE, PAYMENT_COLUMNS, rows)


def labels_table(truth_database: str) -> str:
    """Labels live apart from payments, so read access to the payments database hides them."""
    return f"{truth_database}.{LABELS_TABLE}"


def write_labels(client: Inserter, labels: Iterable[FraudLabel], truth_database: str) -> int:
    """Appends fraud labels in batches of BATCH_SIZE. Returns the number of rows written."""
    rows = (label_to_tuple(label) for label in labels)
    return _write(client, labels_table(truth_database), LABEL_COLUMNS, rows)


def truncate(client: Client, truth_database: str) -> None:
    for table in (PAYMENTS_TABLE, labels_table(truth_database)):
        client.command(f"TRUNCATE TABLE {table}")


def replace_dataset(
    client: Client,
    payments: Iterable[Payment],
    labels: Iterable[FraudLabel],
    truth_database: str,
) -> Written:
    """Empties both tables, then writes, so a rerun does not duplicate rows.

    Payments go first: a run that dies halfway leaves labels empty, not pointing at
    payments that were never written. Rerun the generator to recover.
    """
    truncate(client, truth_database)
    return Written(write_payments(client, payments), write_labels(client, labels, truth_database))


def count_rows(client: Client, table: str) -> int:
    return int(client.query(f"SELECT count() FROM {table}").result_rows[0][0])


def fraud_by_scenario(client: Client, truth_database: str) -> list[ScenarioStats]:
    """Labels joined to their payments: a label without its payment is not counted."""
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


def _write(
    client: Inserter, table: str, columns: Sequence[str], rows: Iterable[Sequence[object]]
) -> int:
    written = 0
    for batch in batched(rows, BATCH_SIZE):
        client.insert(table, batch, column_names=columns)
        written += len(batch)
    return written
