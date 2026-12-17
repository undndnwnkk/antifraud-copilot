import os
from collections.abc import Iterator
from pathlib import Path

import clickhouse_connect
import httpx
import psycopg
import pytest
from clickhouse_connect.driver.client import Client
from dotenv import load_dotenv
from pydantic import SecretStr

from agent.ch import connect
from agent.rag.embeddings import OllamaEmbedder
from agent.rag.store import connect_knowledge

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


def knowledge_connection(user: str, password: str) -> psycopg.Connection[dict[str, object]]:
    url = os.environ.get("KNOWLEDGE_URL", "").strip() or "postgresql://localhost:5433/knowledge"
    return connect_knowledge(
        url,
        user,
        SecretStr(password),
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
        statement_timeout_ms=10_000,
    )


@pytest.fixture
def knowledge_owner() -> Iterator[psycopg.Connection[dict[str, object]]]:
    (password,) = require_env("KNOWLEDGE_DB_PASSWORD")
    user = os.environ.get("KNOWLEDGE_DB_USER", "").strip() or "knowledge"
    with knowledge_connection(user, password) as conn:
        yield conn


@pytest.fixture
def knowledge_reader() -> Iterator[psycopg.Connection[dict[str, object]]]:
    (password,) = require_env("KNOWLEDGE_RO_PASSWORD")
    user = os.environ.get("KNOWLEDGE_RO_USER", "").strip() or "knowledge_ro"
    with knowledge_connection(user, password) as conn:
        yield conn


@pytest.fixture
def knowledge_memory() -> Iterator[psycopg.Connection[dict[str, object]]]:
    (password,) = require_env("KNOWLEDGE_MEMORY_PASSWORD")
    user = os.environ.get("KNOWLEDGE_MEMORY_USER", "").strip() or "knowledge_memory"
    with knowledge_connection(user, password) as conn:
        yield conn


@pytest.fixture
def embedder() -> Iterator[OllamaEmbedder]:
    load_dotenv(REPO_ROOT / ".env")
    url = os.environ.get("OLLAMA_URL", "").strip() or "http://localhost:11434"
    model = os.environ.get("EMBED_MODEL", "").strip() or "bge-m3"
    with httpx.Client(base_url=url, timeout=60) as client:
        yield OllamaEmbedder(client, model)
