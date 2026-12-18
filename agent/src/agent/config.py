from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
    )

    ch_url: str
    ch_agent_user: str
    ch_agent_password: SecretStr
    llm_provider: Literal["anthropic", "ollama"]
    llm_model: str
    anthropic_api_key: SecretStr | None = None
    llm_timeout_seconds: float = Field(default=60, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    ollama_num_ctx: int = Field(default=16_384, ge=2048)
    ollama_think: bool = True
    ollama_num_thread: int | None = Field(default=None, ge=1)
    ollama_num_predict: int = Field(default=4096, ge=256)
    ollama_request_seconds: float = Field(default=600, gt=0)
    ch_connect_timeout_seconds: int = Field(default=5, gt=0)
    ch_send_receive_timeout_seconds: int = Field(default=10, gt=0)
    case_store: Literal["fixtures", "api"] = "fixtures"
    case_api_url: str = "http://localhost:8083"
    case_api_timeout_seconds: float = Field(default=10, gt=0)
    oidc_issuer: str = "http://localhost:8180/realms/antifraud"
    agent_client_id: str = "antifraud-agent"
    agent_client_secret: SecretStr | None = None
    kafka_brokers: str = "localhost:9092"
    agent_worker_group: str = "agent"
    agent_worker_max_investigations: int = Field(default=10, ge=0)
    agent_heartbeat_file: Path | None = None
    agent_worker_budget_file: Path | None = None
    case_alerts_path: Path = REPO_ROOT / "generator" / "data" / "alerts.jsonl"
    case_state_dir: Path = REPO_ROOT / "agent" / "data" / "cases"
    agent_max_steps: int = Field(default=12, ge=1)
    agent_max_tool_calls: int = Field(default=30, ge=1)
    agent_max_seconds: float = Field(default=300, gt=0)
    knowledge_url: str = "postgresql://localhost:5433/knowledge"
    knowledge_db_user: str = "knowledge"
    knowledge_db_password: SecretStr | None = None
    knowledge_ro_user: str = "knowledge_ro"
    knowledge_ro_password: SecretStr
    knowledge_memory_user: str = "knowledge_memory"
    knowledge_memory_password: SecretStr
    knowledge_connect_timeout_seconds: int = Field(default=5, gt=0)
    knowledge_statement_timeout_ms: int = Field(default=2000, gt=0)
    ollama_url: str = "http://localhost:11434"
    embed_model: str = "bge-m3"
    embed_timeout_seconds: float = Field(default=30, gt=0)
    embed_query_timeout_seconds: float = Field(default=10, gt=0)
    pushgateway_url: str | None = None
    langfuse_host: str = "http://localhost:3000"
    agent_langfuse_public_key: str | None = None
    agent_langfuse_secret_key: SecretStr | None = None

    @field_validator("ch_url", "knowledge_url")
    @classmethod
    def reject_password_in_url(cls, url: str) -> str:
        parts = urlsplit(url)
        if parts.password is not None or "password=" in parts.query.lower():
            raise ValueError("URLs must not contain a password: set it in its own variable")
        return url

    @model_validator(mode="after")
    def require_agent_secret(self) -> Self:
        if self.case_store == "api" and self.agent_client_secret is None:
            raise ValueError("AGENT_CLIENT_SECRET is required when CASE_STORE=api")
        return self

    @model_validator(mode="after")
    def require_anthropic_key(self) -> Self:
        if self.llm_provider == "anthropic" and self.anthropic_api_key is None:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        return self
