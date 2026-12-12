import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import quote

import pytest
from dotenv import load_dotenv

from generator.sink import ClickHouseSettings, get_clickhouse_client

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = Path(os.environ.get("MIGRATIONS_DIR", REPO_ROOT / "migrations" / "clickhouse"))
TEST_DB = "antifraud_test"
TEST_TRUTH_DB = f"{TEST_DB}_truth"


def run_goose(settings: ClickHouseSettings, *command: str) -> str:
    goose = os.environ.get("GOOSE") or shutil.which("goose")
    if goose is None:
        pytest.fail("goose not found: run tests via make py-test-integration")
    native_port = os.environ.get("CLICKHOUSE_NATIVE_PORT", "9000")
    dsn = (
        f"clickhouse://{quote(settings.username, safe='')}:{quote(settings.password, safe='')}"
        f"@{settings.host}:{native_port}/{settings.database}"
    )
    env = {
        **os.environ,
        "CLICKHOUSE_DB": settings.database,
        "CLICKHOUSE_TRUTH_DB": settings.truth_database,
    }
    result = subprocess.run(
        [goose, "-env=none", "-dir", str(MIGRATIONS_DIR), "clickhouse", dsn, *command],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(f"goose {' '.join(command)} failed:\n{result.stdout}{result.stderr}")
    return result.stdout + result.stderr


@pytest.fixture
def goose() -> Callable[..., str]:
    return run_goose


@pytest.fixture
def migrations() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


@pytest.fixture
def scratch_db() -> Iterator[ClickHouseSettings]:
    """A throwaway copy of the antifraud schema, so the test never touches real data."""
    load_dotenv(REPO_ROOT / ".env")
    settings = ClickHouseSettings.from_env(os.environ).model_copy(
        update={"database": TEST_DB, "truth_database": TEST_TRUTH_DB}
    )
    admin = get_clickhouse_client(settings.model_copy(update={"database": "default"}))

    def drop() -> None:
        for database in (TEST_DB, TEST_TRUTH_DB):
            admin.command(f"DROP DATABASE IF EXISTS {database}")

    drop()
    admin.command(f"CREATE DATABASE {TEST_DB}")
    try:
        run_goose(settings, "up")
        yield settings
    finally:
        drop()
        admin.close()
