from types import SimpleNamespace
from typing import Any, Literal, cast

import pytest
from anthropic import Anthropic, omit
from anthropic.types.beta import BetaMessage
from pydantic import SecretStr

from agent.config import Settings
from agent.llm.anthropic import (
    AnthropicProvider,
    anthropic_stop_reason_convert,
    from_anthropic,
    to_anthropic_messages,
    to_anthropic_tool,
)
from agent.llm.base import Message, ToolCall, ToolSpec
from agent.llm.factory import make_provider

THINKING = {"type": "thinking", "thinking": "", "signature": "sig"}
TOOL_USE = {"type": "tool_use", "id": "toolu_1", "name": "velocity", "input": {"minutes": 30}}


def settings(provider: Literal["anthropic", "ollama"], api_key: str | None) -> Settings:
    return Settings(
        _env_file=None,
        ch_url="http://localhost:8123/antifraud",
        ch_agent_user="agent_ro",
        ch_agent_password=SecretStr("agent"),
        llm_provider=provider,
        llm_model="claude-opus-5-5",
        anthropic_api_key=None if api_key is None else SecretStr(api_key),
    )


def reply(content: list[dict[str, Any]], stop_reason: str) -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
    )


def test_factory_makes_anthropic_provider() -> None:
    assert isinstance(make_provider(settings("anthropic", "sk-ant-test")), AnthropicProvider)


def test_factory_limits_anthropic_client() -> None:
    limited = settings("anthropic", "sk-ant-test").model_copy(
        update={"llm_timeout_seconds": 15, "llm_max_retries": 1}
    )
    provider = make_provider(limited)
    assert isinstance(provider, AnthropicProvider)
    assert provider._client.timeout == 15
    assert provider._client.max_retries == 1


def test_factory_fails_for_ollama() -> None:
    with pytest.raises(NotImplementedError, match="ollama is not implemented yet"):
        make_provider(settings("ollama", None))


def test_tool_spec_becomes_anthropic_tool() -> None:
    schema = {"type": "object", "properties": {"minutes": {"type": "integer"}}}
    tool = ToolSpec(name="velocity", description="payments per window", input_schema=schema)
    assert to_anthropic_tool(tool) == {
        "name": "velocity",
        "description": "payments per window",
        "input_schema": schema,
    }


def test_tool_results_in_a_row_become_one_user_message() -> None:
    history = [
        Message(role="user", text="check client 42"),
        Message(
            role="assistant",
            text="checking",
            tool_calls=[
                ToolCall(id="a", name="velocity", arguments={"minutes": 30}),
                ToolCall(id="b", name="geo_jumps", arguments={}),
            ],
        ),
        Message(role="tool", tool_call_id="a", text="[]"),
        Message(role="tool", tool_call_id="b", text="[]"),
    ]
    assert to_anthropic_messages(history) == [
        {"role": "user", "content": "check client 42"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "checking"},
                {"type": "tool_use", "id": "a", "name": "velocity", "input": {"minutes": 30}},
                {"type": "tool_use", "id": "b", "name": "geo_jumps", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "a", "content": "[]"},
                {"type": "tool_result", "tool_use_id": "b", "content": "[]"},
            ],
        },
    ]


def test_pending_results_are_flushed_before_next_message() -> None:
    history = [
        Message(role="assistant", tool_calls=[ToolCall(id="a", name="velocity", arguments={})]),
        Message(role="tool", tool_call_id="a", text="[]"),
        Message(role="user", text="and devices?"),
    ]
    assert [message["role"] for message in to_anthropic_messages(history)] == [
        "assistant",
        "user",
        "user",
    ]


def test_tool_message_needs_call_id() -> None:
    with pytest.raises(ValueError, match="tool_call_id"):
        to_anthropic_messages([Message(role="tool", text="[]")])


def test_reply_with_tool_call() -> None:
    response = from_anthropic(reply([THINKING, TOOL_USE], "tool_use"))
    assert response.stop_reason == "tool_use"
    assert response.text is None
    assert response.tool_calls == [
        ToolCall(id="toolu_1", name="velocity", arguments={"minutes": 30})
    ]


def test_reply_with_text() -> None:
    response = from_anthropic(reply([{"type": "text", "text": "card testing"}], "end_turn"))
    assert response.stop_reason == "end_turn"
    assert response.text == "card testing"
    assert response.tool_calls == []


def test_assistant_turn_is_sent_back_with_thinking() -> None:
    response = from_anthropic(reply([THINKING, TOOL_USE], "tool_use"))
    assistant = Message(
        role="assistant", tool_calls=response.tool_calls, provider_state=response.provider_state
    )
    assert to_anthropic_messages([assistant]) == [
        {"role": "assistant", "content": [THINKING, TOOL_USE]}
    ]


@pytest.mark.parametrize(
    ("anthropic_reason", "expected"),
    [
        ("end_turn", "end_turn"),
        ("stop_sequence", "end_turn"),
        ("tool_use", "tool_use"),
        ("max_tokens", "max_tokens"),
        ("model_context_window_exceeded", "max_tokens"),
        ("refusal", "refusal"),
    ],
)
def test_stop_reason_convert(anthropic_reason: str, expected: str) -> None:
    assert anthropic_stop_reason_convert(anthropic_reason) == expected


@pytest.mark.parametrize("anthropic_reason", ["pause_turn", None])
def test_unsupported_stop_reason_fails(anthropic_reason: str | None) -> None:
    with pytest.raises(ValueError, match="unsupported stop_reason"):
        anthropic_stop_reason_convert(anthropic_reason)


class FakeMessages:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> BetaMessage:
        self.requests.append(request)
        return reply([{"type": "text", "text": "ok"}], "end_turn")


def fake_provider() -> tuple[AnthropicProvider, FakeMessages]:
    messages = FakeMessages()
    client = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    return AnthropicProvider(cast(Anthropic, client), "claude-opus-5-5"), messages


def test_complete_sends_system_prompt() -> None:
    provider, sent = fake_provider()
    response = provider.complete(
        "You suggest, the analyst decides.", [Message(role="user", text="check client 42")], []
    )
    assert response.text == "ok"
    (request,) = sent.requests
    assert request["system"] == "You suggest, the analyst decides."
    assert request["messages"] == [{"role": "user", "content": "check client 42"}]
    assert request["tools"] is omit


def test_complete_omits_empty_system_prompt() -> None:
    provider, sent = fake_provider()
    provider.complete("", [Message(role="user", text="hi")], [])
    assert sent.requests[0]["system"] is omit
