import time

import pytest
from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import DatabaseError

from generator.sink import ClickHouseSettings, count_rows

MAX_RESULT_ROWS = 10_000
MAX_EXECUTION_SECONDS = 5

pytestmark = pytest.mark.integration


def test_agent_reads_payments(agent: Client) -> None:
    assert count_rows(agent, "payments") > MAX_RESULT_ROWS, "run make gen first"


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO payments SELECT * FROM payments WHERE 0",
        "ALTER TABLE payments DELETE WHERE 0",
        "CREATE TABLE agent_probe (x UInt8) ENGINE = Memory",
    ],
)
def test_agent_cannot_write(agent: Client, statement: str) -> None:
    with pytest.raises(DatabaseError, match=r"ACCESS_DENIED|READONLY"):
        agent.command(statement)


@pytest.mark.parametrize(
    "table",
    ["{truth}.fraud_labels", "default.goose_db_version"],
)
def test_agent_cannot_read_outside_antifraud(
    agent: Client, agent_settings: ClickHouseSettings, table: str
) -> None:
    with pytest.raises(DatabaseError, match="ACCESS_DENIED"):
        agent.query(f"SELECT count() FROM {table.format(truth=agent_settings.truth_database)}")


def test_agent_cannot_raise_limits(agent: Client) -> None:
    with pytest.raises(DatabaseError, match="READONLY"):
        agent.command("SET max_execution_time = 1000")
    with pytest.raises(DatabaseError, match="readonly"):
        agent.query("SELECT 1", settings={"max_execution_time": 1000})


def test_agent_result_is_capped(agent: Client) -> None:
    with pytest.raises(DatabaseError, match="TOO_MANY_ROWS_OR_BYTES"):
        agent.query("SELECT id FROM payments")


def test_heavy_query_fails_by_limit(agent: Client) -> None:
    started = time.monotonic()
    with pytest.raises(DatabaseError, match=r"TIMEOUT_EXCEEDED|MEMORY_LIMIT_EXCEEDED"):
        agent.query("SELECT count() FROM payments AS a CROSS JOIN payments AS b")
    assert time.monotonic() - started < MAX_EXECUTION_SECONDS * 2
