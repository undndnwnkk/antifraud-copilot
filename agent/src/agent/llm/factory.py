from typing import assert_never

import httpx
from anthropic import Anthropic, DefaultHttpxClient

from agent.config import Settings
from agent.llm.anthropic import AnthropicProvider, limit_reply_time
from agent.llm.base import LLMProvider
from agent.llm.ollama import OllamaProvider


def make_provider(settings: Settings) -> LLMProvider:
    match settings.llm_provider:
        case "anthropic":
            if settings.anthropic_api_key is None:
                raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
            client = Anthropic(
                api_key=settings.anthropic_api_key.get_secret_value(),
                timeout=settings.llm_timeout_seconds,
                max_retries=settings.llm_max_retries,
                http_client=DefaultHttpxClient(
                    timeout=settings.llm_timeout_seconds,
                    event_hooks={"response": [limit_reply_time(settings.agent_max_seconds)]},
                ),
            )
            return AnthropicProvider(client, settings.llm_model, settings.llm_effort)
        case "ollama":
            http = httpx.Client(base_url=settings.ollama_url, timeout=settings.llm_timeout_seconds)
            return OllamaProvider(
                http,
                settings.llm_model,
                settings.ollama_num_ctx,
                settings.ollama_think,
                settings.ollama_num_thread,
                settings.ollama_num_predict,
                settings.ollama_request_seconds,
            )
        case _:
            assert_never(settings.llm_provider)
