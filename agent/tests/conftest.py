import os
from collections.abc import Iterator
from pathlib import Path

import clickhouse_connect
import pytest
from clickhouse_connect.driver.client import Client
from dotenv import load_dotenv
from pydantic import SecretStr

from agent.ch import connect

REPO_ROOT = Path(__file__).resolve().parents[2]
CONNECT_TIMEOUT_SECONDS = 5
SEND_RECEIVE_TIMEOUT_SECONDS = 30


def require_env(*names: str) -> list[str]:
    load_dotenv(REPO_ROOT / ".env")
    values = [os.environ.get(name, "").strip() for name in names]
    missing = [name for name, value in zip(names, values, strict=True) if not value]
    if missing:
        pytest.fail(f"set {', '.join(missing)} in .env, see .env.example")
    return values


@pytest.fixture(scope="session")
def truth_database() -> str:
    load_dotenv(REPO_ROOT / ".env")
    return os.environ.get("CLICKHOUSE_TRUTH_DB", "").strip() or "antifraud_truth"


@pytest.fixture
def agent() -> Iterator[Client]:
    url, user, password = require_env("CH_URL", "CH_AGENT_USER", "CH_AGENT_PASSWORD")
    client = connect(
        url,
        user,
        SecretStr(password),
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
        send_receive_timeout=SEND_RECEIVE_TIMEOUT_SECONDS,
    )
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def owner() -> Iterator[Client]:
    (password,) = require_env("CLICKHOUSE_PASSWORD")
    client = clickhouse_connect.get_client(
        host=os.environ.get("CLICKHOUSE_HOST", "").strip() or "localhost",
        port=int(os.environ.get("CLICKHOUSE_HTTP_PORT", "").strip() or "8123"),
        username=os.environ.get("CLICKHOUSE_USER", "").strip() or "default",
        password=password,
        database=os.environ.get("CLICKHOUSE_DB", "").strip() or "antifraud",
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
        send_receive_timeout=SEND_RECEIVE_TIMEOUT_SECONDS,
    )
    try:
        yield client
    finally:
        client.close()
