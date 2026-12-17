import re
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from clickhouse_connect.driver.exceptions import DatabaseError, OperationalError
from pydantic import ValidationError

from generator import sink
from generator.behavior import generate_payments
from generator.clock import START
from generator.models import FraudLabel, FraudScenario, Operation, Payment, PaymentStatus
from generator.scenarios import inject_fraud
from generator.sink import (
    LABEL_COLUMNS,
    PAYMENT_COLUMNS,
    ClickHouseSettings,
    DryRunSink,
    count_rows,
    describe_error,
    fraud_by_scenario,
    get_clickhouse_client,
    label_to_tuple,
    labels_table,
    payment_to_tuple,
    replace_dataset,
    write_labels,
    write_payments,
)
from generator.world import build_world, stage_rng

REPO_ROOT = Path(__file__).resolve().parents[2]
PAYMENTS_SQL = REPO_ROOT / "migrations" / "clickhouse" / "00002_payments.sql"


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[Sequence[object]], list[str]]] = []

    def insert(
        self, table: str, data: Sequence[Sequence[object]], column_names: Sequence[str]
    ) -> object:
        self.calls.append((table, list(data), list(column_names)))
        return None


def make_payment(device_id: UUID | None = None, counterparty_id: UUID | None = None) -> Payment:
    return Payment(
        id=uuid4(),
        ts=datetime(2026, 11, 3, 1, 2, 3, tzinfo=UTC),
        client_id=uuid4(),
        card_id=uuid4(),
        merchant_id=uuid4(),
        device_id=device_id,
        operation=Operation.TRANSFER_OUT,
        status=PaymentStatus.DECLINED,
        counterparty_id=counterparty_id,
        amount_kopecks=150_000,
        currency="RUB",
        country="RU",
        mcc="4829",
    )


def make_label() -> FraudLabel:
    return FraudLabel(
        payment_id=uuid4(), scenario=FraudScenario.ATO, case_id=uuid4(), client_id=uuid4()
    )


def test_columns_follow_model_fields() -> None:
    assert list(PAYMENT_COLUMNS) == list(Payment.model_fields)
    assert set(LABEL_COLUMNS) == set(FraudLabel.model_fields)


def schema_column(name: str) -> str:
    match = re.search(rf"^\s+{name} (.+?),?$", PAYMENTS_SQL.read_text(), re.MULTILINE)
    assert match
    return match.group(1)


@pytest.mark.parametrize(("column", "enum"), [("operation", Operation), ("status", PaymentStatus)])
def test_schema_enum_matches_model(column: str, enum: type[StrEnum]) -> None:
    values = re.findall(r"'(\w+)' = \d+", schema_column(column))
    assert sorted(values) == sorted(enum)


def test_schema_payment_id_has_no_default() -> None:
    assert schema_column("id") == "UUID"


@pytest.mark.parametrize("device_id", [None, uuid4()])
def test_payment_to_tuple_puts_each_field_under_its_column(device_id: UUID | None) -> None:
    payment = make_payment(device_id=device_id, counterparty_id=uuid4())
    assert dict(zip(PAYMENT_COLUMNS, payment_to_tuple(payment), strict=True)) == (
        payment.model_dump()
    )


def test_payment_to_tuple_keeps_python_types() -> None:
    row = payment_to_tuple(make_payment())
    assert isinstance(row[0], UUID)
    assert row[1].tzinfo is UTC
    assert row[5] is None
    assert type(row[9]) is int


def test_label_to_tuple_puts_each_field_under_its_column() -> None:
    label = make_label()
    assert dict(zip(LABEL_COLUMNS, label_to_tuple(label), strict=True)) == label.model_dump()


def test_write_payments_inserts_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sink, "BATCH_SIZE", 2)
    payments = [make_payment() for _ in range(5)]
    client = FakeClient()

    assert write_payments(client, payments) == 5

    assert [len(data) for _, data, _ in client.calls] == [2, 2, 1]
    assert {table for table, _, _ in client.calls} == {"payments"}
    assert all(columns == list(PAYMENT_COLUMNS) for _, _, columns in client.calls)
    assert [row for _, data, _ in client.calls for row in data] == [
        payment_to_tuple(p) for p in payments
    ]


def test_write_labels_inserts_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sink, "BATCH_SIZE", 3)
    client = FakeClient()

    assert write_labels(client, [make_label() for _ in range(3)], "truth") == 3

    assert [(table, len(data)) for table, data, _ in client.calls] == [("truth.fraud_labels", 3)]


def test_write_nothing_makes_no_insert() -> None:
    client = FakeClient()
    assert write_payments(client, []) == 0
    assert client.calls == []


PASSWORD = {"CLICKHOUSE_PASSWORD": "secret"}


def test_settings_defaults_match_env_example() -> None:
    lines = (REPO_ROOT / ".env.example").read_text().splitlines()
    example = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
    password_only = {"CLICKHOUSE_PASSWORD": example["CLICKHOUSE_PASSWORD"]}
    assert ClickHouseSettings.from_env(example) == ClickHouseSettings.from_env(password_only)


@pytest.mark.parametrize("env", [{}, {"CLICKHOUSE_PASSWORD": "  "}])
def test_settings_require_password(env: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="CLICKHOUSE_PASSWORD"):
        ClickHouseSettings.from_env(env)


def test_settings_read_env_and_ignore_blank_values() -> None:
    settings = ClickHouseSettings.from_env(
        {
            **PASSWORD,
            "CLICKHOUSE_HOST": "ch.local",
            "CLICKHOUSE_HTTP_PORT": " 18123 ",
            "CLICKHOUSE_DB": " ",
        }
    )
    assert (settings.host, settings.port, settings.database) == ("ch.local", 18123, "antifraud")
    assert settings.password == "secret"


@pytest.mark.parametrize("port", ["abc", "0", "70000"])
def test_settings_reject_bad_port(port: str) -> None:
    with pytest.raises(ValidationError, match="CLICKHOUSE_HTTP_PORT"):
        ClickHouseSettings.from_env({**PASSWORD, "CLICKHOUSE_HTTP_PORT": port})


def test_ch_url_overrides_env_parts() -> None:
    settings = ClickHouseSettings.from_env(
        {**PASSWORD, "CLICKHOUSE_TRUTH_DB": "antifraud_truth"},
        url="http://reader@ch.local:18123/analytics",
    )
    assert settings.model_dump() == {
        "host": "ch.local",
        "port": 18123,
        "username": "reader",
        "password": "secret",
        "database": "analytics",
        "truth_database": "analytics_truth",
    }
    assert settings.url() == "http://reader@ch.local:18123/analytics"


@pytest.mark.parametrize("url", ["http://reader:p%40ss@ch.local", "http://reader:@ch.local"])
def test_ch_url_rejects_password(url: str) -> None:
    with pytest.raises(ValueError, match="CLICKHOUSE_PASSWORD"):
        ClickHouseSettings.from_env(PASSWORD, url=url)


def test_ch_url_keeps_env_for_parts_it_lacks() -> None:
    env = {**PASSWORD, "CLICKHOUSE_TRUTH_DB": "labels"}
    settings = ClickHouseSettings.from_env(env, url="http://ch.local")
    assert (settings.host, settings.port, settings.password) == ("ch.local", 8123, "secret")
    assert settings.truth_database == "labels"


def test_ch_url_can_name_truth_database() -> None:
    url = "http://ch.local/analytics?truth_database=answers"
    assert ClickHouseSettings.from_env(PASSWORD, url=url).truth_database == "answers"


@pytest.mark.parametrize("url", ["ftp://ch.local", "ch.local:8123", "http://"])
def test_ch_url_must_be_http(url: str) -> None:
    with pytest.raises(ValueError, match="http://"):
        ClickHouseSettings.from_env(PASSWORD, url=url)


@pytest.mark.parametrize(
    ("err", "expected"),
    [
        (
            OperationalError(
                "Error HTTPConnectionPool(host='localhost', port=1): Max retries exceeded "
                "(Caused by NewConnectionError(\"HTTPConnection(host='localhost', port=1): "
                'Failed to establish a new connection: [Errno 111] Connection refused")) '
                "executing HTTP request attempt 1 (http://localhost:1)"
            ),
            "server unreachable (Connection refused)",
        ),
        (
            DatabaseError(
                "Received ClickHouse exception, code: 194, server response: Code: 194. "
                "DB::Exception: default: Authentication failed: password is incorrect\n\n"
                "If you use ClickHouse Cloud, the password can be reset"
            ),
            "default: Authentication failed: password is incorrect",
        ),
        (
            DatabaseError(
                "Received ClickHouse exception, code: 81, server response: Code: 81. "
                "DB::Exception: Database nope does not exist. (UNKNOWN_DATABASE) "
                "(for url http://localhost:8123)"
            ),
            "Database nope does not exist. (UNKNOWN_DATABASE); run make migrate",
        ),
        (
            DatabaseError(
                "Received ClickHouse exception, code: 60, server response: Code: 60. "
                "DB::Exception: Unknown table expression identifier 'payments' in scope "
                "SELECT count() FROM payments. (UNKNOWN_TABLE) (for url http://localhost:8123)"
            ),
            "Unknown table expression identifier 'payments' in scope "
            "SELECT count() FROM payments. (UNKNOWN_TABLE); run make migrate",
        ),
        (DatabaseError("something odd\nmore"), "something odd"),
    ],
)
def test_describe_error_keeps_one_line(err: DatabaseError, expected: str) -> None:
    assert describe_error(err) == expected


def test_dry_run_sink_keeps_dataset_and_stores_nothing() -> None:
    sink = DryRunSink()
    payments, labels = [make_payment()], [make_label()]
    assert sink.write(payments, labels, {}) is None
    assert (sink.payments, sink.labels) == (payments, labels)


@pytest.mark.integration
def test_replace_dataset_round_trip_without_duplicates(
    scratch_db: ClickHouseSettings,
) -> None:
    world = build_world(42, 50)
    honest, profiles = generate_payments(stage_rng(42, "payments"), world, START, 5)
    payments, labels = inject_fraud(stage_rng(42, "fraud"), world, honest, profiles, 0.2, START, 5)
    client = get_clickhouse_client(scratch_db)
    try:
        for _ in range(2):
            written = replace_dataset(client, payments, labels, scratch_db.truth_database)
            assert written == (len(payments), len(labels))
            assert count_rows(client, "payments") == len(payments)
            assert count_rows(client, labels_table(scratch_db.truth_database)) == len(labels)

        by_scenario = fraud_by_scenario(client, scratch_db.truth_database)
        assert sum(s.payments for s in by_scenario) == len(labels)
        tables = client.query(
            "SELECT name FROM system.tables WHERE database = %(db)s",
            parameters={"db": scratch_db.database},
        ).result_rows
        assert sorted(str(name) for (name,) in tables) == [
            "client_daily",
            "client_daily_mv",
            "payments",
        ]

        sample = next(p for p in payments if p.device_id is None)
        stored = client.query(
            f"SELECT {', '.join(PAYMENT_COLUMNS)} FROM payments WHERE id = %(id)s",
            parameters={"id": sample.id},
        ).result_rows
        expected = list(payment_to_tuple(sample))
        expected[1] = sample.ts.replace(tzinfo=None)
        assert [list(row) for row in stored] == [expected]
    finally:
        client.close()


@pytest.mark.integration
def test_payment_without_id_is_rejected(scratch_db: ClickHouseSettings) -> None:
    client = get_clickhouse_client(scratch_db)
    try:
        with pytest.raises(DatabaseError, match="id_is_set"):
            client.insert("payments", [(150_000,)], column_names=["amount_kopecks"])
        assert count_rows(client, "payments") == 0
    finally:
        client.close()
