import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from dotenv import load_dotenv

from generator.sink import ClickHouseSettings, get_clickhouse_client

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_SQL = REPO_ROOT / "deploy" / "clickhouse" / "init" / "001_raw.sql"
TEST_DB = "antifraud_test"
TEST_TRUTH_DB = f"{TEST_DB}_truth"


@pytest.fixture
def scratch_db() -> Iterator[ClickHouseSettings]:
    """A throwaway copy of the antifraud schema, so the test never touches real data."""
    load_dotenv(REPO_ROOT / ".env")
    settings = ClickHouseSettings.from_env(os.environ).model_copy(
        update={"database": TEST_DB, "truth_database": TEST_TRUTH_DB}
    )
    admin = get_clickhouse_client(settings.model_copy(update={"database": "default"}))
    schema = INIT_SQL.read_text().replace("antifraud", TEST_DB)
    for statement in filter(str.strip, schema.split(";")):
        admin.command(statement)
    try:
        yield settings
    finally:
        for database in (TEST_DB, TEST_TRUTH_DB):
            admin.command(f"DROP DATABASE IF EXISTS {database}")
        admin.close()
