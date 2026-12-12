from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from clickhouse_connect.driver.client import Client

from generator.models import Operation, Payment, PaymentStatus
from generator.sink import (
    PAYMENT_COLUMNS,
    ClickHouseSettings,
    count_rows,
    get_clickhouse_client,
    payment_to_tuple,
)

Goose = Callable[..., str]


def payment_at(ts: datetime) -> Payment:
    return Payment(
        id=uuid4(),
        ts=ts,
        client_id=uuid4(),
        card_id=uuid4(),
        merchant_id=uuid4(),
        device_id=None,
        operation=Operation.PURCHASE,
        status=PaymentStatus.APPROVED,
        counterparty_id=None,
        amount_kopecks=50_000,
        currency="RUB",
        country="RU",
        mcc="5411",
    )


def applied_versions(client: Client, table: str) -> list[int]:
    rows = client.query(
        f"SELECT version_id FROM {table} WHERE is_applied AND version_id > 0 ORDER BY version_id"
    ).result_rows
    return [int(version) for (version,) in rows]


def schema(client: Client, settings: ClickHouseSettings) -> list[tuple[str, str]]:
    rows = client.query(
        "SELECT database, name FROM system.tables WHERE database IN (%(db)s, %(truth)s) "
        "ORDER BY database, name",
        parameters={"db": settings.database, "truth": settings.truth_database},
    ).result_rows
    return [(str(database), str(name)) for database, name in rows]


def databases(client: Client, settings: ClickHouseSettings) -> list[str]:
    rows = client.query(
        "SELECT name FROM system.databases WHERE name IN (%(db)s, %(truth)s) ORDER BY name",
        parameters={"db": settings.database, "truth": settings.truth_database},
    ).result_rows
    return [str(name) for (name,) in rows]


def test_migrations_are_numbered_in_order(migrations: list[Path]) -> None:
    versions = [int(path.name.split("_", 1)[0]) for path in migrations]
    assert versions == list(range(1, len(versions) + 1))


@pytest.mark.integration
def test_rerun_applies_nothing(
    scratch_db: ClickHouseSettings,
    goose: Goose,
    goose_table: str,
    admin: Client,
    migrations: list[Path],
) -> None:
    before = admin.query(f"SELECT count() FROM {goose_table}").result_rows
    output = goose(scratch_db, "up")
    assert "no migrations to run" in output
    assert admin.query(f"SELECT count() FROM {goose_table}").result_rows == before
    assert applied_versions(admin, goose_table) == list(range(1, len(migrations) + 1))


@pytest.mark.integration
def test_version_table_stays_outside_app_databases(
    scratch_db: ClickHouseSettings, admin: Client
) -> None:
    assert schema(admin, scratch_db) == [
        (scratch_db.database, "client_daily"),
        (scratch_db.database, "client_daily_mv"),
        (scratch_db.database, "payments"),
        (scratch_db.truth_database, "fraud_labels"),
    ]


@pytest.mark.integration
def test_down_to_zero_and_up_again(
    scratch_db: ClickHouseSettings, goose: Goose, admin: Client
) -> None:
    expected = schema(admin, scratch_db)
    goose(scratch_db, "down-to", "0")
    assert databases(admin, scratch_db) == []
    goose(scratch_db, "up")
    assert schema(admin, scratch_db) == expected


@pytest.mark.integration
def test_payments_are_partitioned_by_month(scratch_db: ClickHouseSettings) -> None:
    client = get_clickhouse_client(scratch_db)
    try:
        payments = [
            payment_at(datetime(2026, 11, 30, 23, 59, tzinfo=UTC)),
            payment_at(datetime(2026, 12, 1, 0, 0, tzinfo=UTC)),
        ]
        client.insert(
            "payments", [payment_to_tuple(p) for p in payments], column_names=PAYMENT_COLUMNS
        )
        partitions = client.query(
            "SELECT DISTINCT partition FROM system.parts "
            "WHERE database = %(db)s AND table = 'payments' AND active ORDER BY partition",
            parameters={"db": scratch_db.database},
        ).result_rows
        assert partitions == [("202611",), ("202612",)]
        assert count_rows(client, "payments") == 2
    finally:
        client.close()
