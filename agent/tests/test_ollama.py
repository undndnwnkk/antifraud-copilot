import json
from typing import Any

import httpx
import pytest

from agent.llm.base import (
    Completed,
    LLMError,
    Message,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallStarted,
    ToolSpec,
    Usage,
)
from agent.llm.ollama import OllamaProvider, to_ollama_messages

TOOL = ToolSpec(
    name="velocity",
    description="payments in a window",
    input_schema={"type": "object", "properties": {"minutes": {"type": "integer"}}},
)


def chunks(*items: dict[str, Any]) -> bytes:
    return "\n".join(json.dumps(item) for item in items).encode()


def provider(handler: Any, sent: list[dict[str, Any]] | None = None) -> OllamaProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            sent.append(json.loads(request.content))
        result: httpx.Response = handler(request)
        return result

    client = httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handle))
    return OllamaProvider(client, "qwen3:8b", num_ctx=8192, think=False, num_thread=4)


def test_history_maps_to_ollama_messages() -> None:
    history = [
        Message(role="user", text="check the alert"),
        Message(
            role="assistant",
            text="checking",
            tool_calls=[ToolCall(id="a", name="velocity", arguments={"minutes": 30})],
        ),
        Message(role="tool", tool_call_id="a", text='{"rows":[]}'),
        Message(role="assistant", tool_calls=[ToolCall(id="b", name="velocity", arguments={})]),
        Message(role="tool", tool_call_id="b", text="invalid arguments", is_error=True),
    ]
    assert to_ollama_messages("be careful", history) == [
        {"role": "system", "content": "be careful"},
        {"role": "user", "content": "check the alert"},
        {
            "role": "assistant",
            "content": "checking",
            "tool_calls": [{"function": {"name": "velocity", "arguments": {"minutes": 30}}}],
        },
        {"role": "tool", "content": '{"rows":[]}', "tool_name": "velocity"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "velocity", "arguments": {}}}],
        },
        {"role": "tool", "content": "ERROR: invalid arguments", "tool_name": "velocity"},
    ]


def test_tool_result_without_call_is_rejected() -> None:
    with pytest.raises(ValueError, match="matching tool call"):
        to_ollama_messages("", [Message(role="tool", tool_call_id="x", text="")])


def test_stream_yields_text_tool_calls_and_usage() -> None:
    sent: list[dict[str, Any]] = []
    body = chunks(
        {"message": {"role": "assistant", "content": "Look"}, "done": False},
        {"message": {"role": "assistant", "content": "ing."}, "done": False},
        {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "velocity", "arguments": {"minutes": 15}}}],
            },
            "done": False,
        },
        {
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 1200,
            "eval_count": 80,
        },
    )
    events = list(
        provider(lambda r: httpx.Response(200, content=body), sent).stream(
            "system", [Message(role="user", text="hi")], [TOOL]
        )
    )
    assert events[:2] == [TextDelta(text="Look"), TextDelta(text="ing.")]
    assert isinstance(events[2], ToolCallStarted) and events[2].name == "velocity"
    final = events[3]
    assert isinstance(final, Completed)
    assert final.response.stop_reason == "tool_use"
    assert final.response.text == "Looking."
    assert final.response.tool_calls[0].arguments == {"minutes": 15}
    assert final.response.tool_calls[0].id == events[2].id
    assert final.response.usage == Usage(input_tokens=1200, output_tokens=80)
    assert final.response.model == "qwen3:8b"
    (request,) = sent
    assert request["stream"] is True
    assert request["think"] is False
    assert request["options"] == {
        "num_ctx": 8192,
        "num_predict": 4096,
        "temperature": 0,
        "num_thread": 4,
    }
    assert request["tools"][0]["function"]["name"] == "velocity"


def test_length_means_max_tokens() -> None:
    body = chunks({"message": {"content": "cut"}, "done": True, "done_reason": "length"})
    response = provider(lambda r: httpx.Response(200, content=body)).complete("", [], [])
    assert response.stop_reason == "max_tokens"


def test_http_error_is_llm_error() -> None:
    with pytest.raises(LLMError, match="HTTP 404"):
        provider(lambda r: httpx.Response(404, text="model not found")).complete("", [], [])


def test_error_chunk_is_llm_error() -> None:
    body = chunks({"error": "out of memory"})
    with pytest.raises(LLMError, match="out of memory"):
        provider(lambda r: httpx.Response(200, content=body)).complete("", [], [])


def test_connection_failure_is_llm_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError, match="ConnectError"):
        provider(refuse).complete("", [], [])


def test_stream_without_done_is_llm_error() -> None:
    body = chunks({"message": {"content": "partial"}, "done": False})
    with pytest.raises(LLMError, match="without done"):
        provider(lambda r: httpx.Response(200, content=body)).complete("", [], [])


def test_thinking_is_reported_without_its_text() -> None:
    body = chunks(
        {"message": {"thinking": "hmm, the device"}, "done": False},
        {"message": {"content": "ok"}, "done": True, "done_reason": "stop"},
    )
    events = list(provider(lambda r: httpx.Response(200, content=body)).stream("", [], []))
    assert events[0] == ThinkingDelta(chars=15)
    assert events[1] == TextDelta(text="ok")


def test_request_has_a_total_deadline() -> None:
    ticks = iter([0.0, 1.0, 700.0])
    body = chunks(
        {"message": {"thinking": "a"}, "done": False},
        {"message": {"thinking": "b"}, "done": False},
        {"message": {"content": "late"}, "done": True},
    )
    client = httpx.Client(
        base_url="http://ollama",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)),
    )
    slow = OllamaProvider(client, "qwen3:8b", request_seconds=600, clock=lambda: next(ticks))
    with pytest.raises(LLMError, match="longer than 600 s"):
        list(slow.stream("", [], []))
