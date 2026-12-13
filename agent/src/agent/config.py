from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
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

    @field_validator("ch_url")
    @classmethod
    def reject_password_in_url(cls, url: str) -> str:
        if urlsplit(url).password is not None:
            raise ValueError("CH_URL must not contain a password: set CH_AGENT_PASSWORD")
        return url

    @model_validator(mode="after")
    def require_anthropic_key(self) -> Self:
        if self.llm_provider == "anthropic" and self.anthropic_api_key is None:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        return self
