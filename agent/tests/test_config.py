from pathlib import Path

import pytest
from pydantic import ValidationError

from agent.config import Settings

ENV = {
    "CH_URL": "http://localhost:8123/antifraud",
    "CH_AGENT_USER": "agent_ro",
    "CH_AGENT_PASSWORD": "agent-secret-password",
    "LLM_PROVIDER": "anthropic",
    "LLM_MODEL": "claude-opus-5-5",
    "ANTHROPIC_API_KEY": "sk-ant-test-key",
    "KNOWLEDGE_DB_PASSWORD": "knowledge-secret",
    "KNOWLEDGE_RO_PASSWORD": "knowledge-ro-secret",
    "KNOWLEDGE_MEMORY_PASSWORD": "knowledge-memory-secret",
}
TIMEOUTS = (
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_RETRIES",
    "CH_CONNECT_TIMEOUT_SECONDS",
    "CH_SEND_RECEIVE_TIMEOUT_SECONDS",
)


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    for name in TIMEOUTS:
        monkeypatch.delenv(name, raising=False)


def load() -> Settings:
    return Settings(_env_file=None)


def test_reads_settings_from_env() -> None:
    settings = load()
    assert settings.ch_url == ENV["CH_URL"]
    assert settings.ch_agent_password.get_secret_value() == ENV["CH_AGENT_PASSWORD"]
    assert settings.llm_provider == "anthropic"


@pytest.mark.parametrize("value", [None, ""])
def test_fails_without_agent_password(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("CH_AGENT_PASSWORD")
    else:
        monkeypatch.setenv("CH_AGENT_PASSWORD", value)
    with pytest.raises(ValidationError, match=r"ch_agent_password\s+Field required"):
        load()


@pytest.mark.parametrize("value", [None, ""])
def test_anthropic_needs_api_key(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    else:
        monkeypatch.setenv("ANTHROPIC_API_KEY", value)
    with pytest.raises(ValidationError, match="ANTHROPIC_API_KEY is required"):
        load()


def test_ollama_needs_no_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    assert load().anthropic_api_key is None


def test_rejects_unknown_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    with pytest.raises(ValidationError, match="llm_provider"):
        load()


def test_rejects_password_in_ch_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CH_URL", "http://agent_ro:leaked@localhost:8123/antifraud")
    with pytest.raises(ValidationError, match="must not contain a password"):
        load()


def test_repr_hides_secrets() -> None:
    settings = load()
    for shown in (repr(settings), str(settings), settings.model_dump_json()):
        assert ENV["CH_AGENT_PASSWORD"] not in shown
        assert ENV["ANTHROPIC_API_KEY"] not in shown


def test_timeouts_have_defaults() -> None:
    settings = load()
    assert settings.llm_timeout_seconds == 60
    assert settings.llm_max_retries == 2
    assert settings.ch_connect_timeout_seconds == 5
    assert settings.ch_send_receive_timeout_seconds == 10


def test_timeouts_come_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("CH_SEND_RECEIVE_TIMEOUT_SECONDS", "3")
    settings = load()
    assert settings.llm_timeout_seconds == 30
    assert settings.ch_send_receive_timeout_seconds == 3


@pytest.mark.parametrize(
    "name", ["LLM_TIMEOUT_SECONDS", "CH_CONNECT_TIMEOUT_SECONDS", "CH_SEND_RECEIVE_TIMEOUT_SECONDS"]
)
def test_rejects_zero_timeout(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "0")
    with pytest.raises(ValidationError, match="greater than 0"):
        load()


def test_env_file_is_the_repo_one() -> None:
    repo_env = Path(__file__).resolve().parents[2] / ".env"
    assert Settings.model_config["env_file"] == repo_env
