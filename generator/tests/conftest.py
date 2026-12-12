import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest
from clickhouse_connect.driver.client import Client
from dotenv import load_dotenv

from generator.sink import ClickHouseSettings, get_clickhouse_client

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = Path(os.environ.get("MIGRATIONS_DIR", REPO_ROOT / "migrations" / "clickhouse"))


def version_table(settings: ClickHouseSettings) -> str:
    return f"default.goose_{settings.database}"


def run_goose(settings: ClickHouseSettings, *command: str) -> str:
    goose = os.environ.get("GOOSE") or shutil.which("goose")
    if goose is None:
        pytest.fail("goose not found: run tests via make py-test-integration")
    native_port = os.environ.get("CLICKHOUSE_NATIVE_PORT", "9000")
    env = {
        **os.environ,
        "CLICKHOUSE_DB": settings.database,
        "CLICKHOUSE_TRUTH_DB": settings.truth_database,
        "GOOSE_DRIVER": "clickhouse",
        "GOOSE_DBSTRING": (
            f"clickhouse://{quote(settings.username, safe='')}:{quote(settings.password, safe='')}"
            f"@{settings.host}:{native_port}/default"
        ),
        "GOOSE_TABLE": version_table(settings),
    }
    result = subprocess.run(
        [goose, "-env=none", "-dir", str(MIGRATIONS_DIR), *command],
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
    database = f"antifraud_test_{uuid4().hex[:12]}"
    settings = ClickHouseSettings.from_env(os.environ).model_copy(
        update={"database": database, "truth_database": f"{database}_truth"}
    )
    admin = get_clickhouse_client(settings.model_copy(update={"database": "default"}))
    try:
        run_goose(settings, "up")
        yield settings
    finally:
        for db in (settings.database, settings.truth_database):
            admin.command(f"DROP DATABASE IF EXISTS {db}")
        admin.command(f"DROP TABLE IF EXISTS {version_table(settings)}")
        admin.close()


@pytest.fixture
def goose_table(scratch_db: ClickHouseSettings) -> str:
    return version_table(scratch_db)


@pytest.fixture
def admin(scratch_db: ClickHouseSettings) -> Iterator[Client]:
    client = get_clickhouse_client(scratch_db.model_copy(update={"database": "default"}))
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(scope="session")
def owner_settings() -> ClickHouseSettings:
    load_dotenv(REPO_ROOT / ".env")
    return ClickHouseSettings.from_env(os.environ)


@pytest.fixture(scope="session")
def agent_settings(owner_settings: ClickHouseSettings) -> ClickHouseSettings:
    user = os.environ.get("CH_AGENT_USER", "").strip()
    password = os.environ.get("CH_AGENT_PASSWORD", "").strip()
    if not user or not password:
        pytest.fail("set CH_AGENT_USER and CH_AGENT_PASSWORD in .env, see .env.example")
    return owner_settings.model_copy(update={"username": user, "password": password})


@pytest.fixture
def agent(agent_settings: ClickHouseSettings) -> Iterator[Client]:
    client = get_clickhouse_client(agent_settings)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def owner(owner_settings: ClickHouseSettings) -> Iterator[Client]:
    client = get_clickhouse_client(owner_settings)
    try:
        yield client
    finally:
        client.close()
