import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import UUID

import httpx2
import pytest
from anthropic import Anthropic
from pydantic import SecretStr

from agent.case import AlertRule, Case
from agent.config import Settings
from agent.llm.anthropic import AnthropicProvider
from agent.llm.factory import make_provider
from agent.loop import Budget, investigate
from agent.tools.registry import Registry

CASE = Case(
    case_id=UUID(int=10),
    client_id=UUID(int=11),
    payment_id=UUID(int=12),
    alert_ts=datetime(2026, 11, 20, 3, 15, tzinfo=UTC),
    rule=AlertRule.BURST,
)
START = {
    "type": "message_start",
    "message": {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 5000, "output_tokens": 1},
    },
}
TOOL = {"type": "tool_use", "id": "toolu_1", "name": "velocity", "input": {}}
THINKING = {"type": "thinking", "thinking": "", "signature": ""}
STOP_BLOCK = {"type": "content_block_stop", "index": 0}


class NoRows:
    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        return []


def registry() -> Registry:
    return Registry(NoRows(), CASE.scope())


def sse(*events: dict[str, Any]) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


def block(content: dict[str, Any]) -> dict[str, Any]:
    return {"type": "content_block_start", "index": 0, "content_block": content}


def delta(content: dict[str, Any]) -> dict[str, Any]:
    return {"type": "content_block_delta", "index": 0, "delta": content}


def arguments(partial_json: str) -> dict[str, Any]:
    return delta({"type": "input_json_delta", "partial_json": partial_json})


def end(stop_reason: str) -> bytes:
    return sse(
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 50},
        },
        {"type": "message_stop"},
    )


def answering(body: Callable[[], httpx2.Response]) -> AnthropicProvider:
    client = Anthropic(
        api_key="sk-ant-fake",
        base_url="http://fake",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(lambda _: body())),
    )
    return AnthropicProvider(client, "claude-opus-5-5")


@pytest.mark.parametrize("text", ['{"minutes": 30,,}', "{minutes: 30}", "[1, 2]"])
def test_tool_input_that_is_not_a_json_object_fails_the_investigation(text: str) -> None:
    body = sse(START, block(TOOL), arguments(text), STOP_BLOCK) + end("tool_use")
    headers = {"content-type": "text/event-stream"}
    provider = answering(lambda: httpx2.Response(200, headers=headers, content=body))
    result = investigate(CASE, provider, registry())
    assert result.status == "failed"
    assert (result.failure or "").startswith("unreadable reply from Anthropic")


def test_a_connection_lost_mid_reply_fails_the_investigation() -> None:
    class Broken(httpx2.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield sse(START)
            raise httpx2.RemoteProtocolError("peer closed connection")

    headers = {"content-type": "text/event-stream"}
    provider = answering(lambda: httpx2.Response(200, headers=headers, stream=Broken()))
    result = investigate(CASE, provider, registry())
    assert result.status == "failed"
    assert "peer closed connection" in (result.failure or "")


@contextmanager
def slow_server(
    first: list[dict[str, Any]], repeated: dict[str, Any], seconds: float
) -> Iterator[str]:
    class Slow(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return None

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["content-length"]))
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            until = time.monotonic() + seconds
            try:
                self.wfile.write(sse(START, *first))
                while time.monotonic() < until:
                    self.wfile.write(sse(repeated))
                    self.wfile.flush()
                    time.sleep(0.02)
                self.wfile.write(sse(STOP_BLOCK) + end("max_tokens"))
            except OSError:
                return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("first", "repeated"),
    [
        ([block(THINKING)], delta({"type": "thinking_delta", "thinking": "hm"})),
        ([block(TOOL), arguments('{"minutes": ')], arguments("1")),
        ([block(THINKING)], {"type": "ping"}),
    ],
    ids=["thinking", "tool input", "only pings"],
)
def test_time_budget_holds_while_the_reply_has_no_text(
    first: list[dict[str, Any]], repeated: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    with slow_server(first, repeated, seconds=3) as url:
        monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
        settings = Settings(
            _env_file=None,
            ch_url="http://localhost:8123/antifraud",
            ch_agent_user="agent_ro",
            ch_agent_password=SecretStr("agent"),
            llm_provider="anthropic",
            llm_model="claude-opus-5-5",
            anthropic_api_key=SecretStr("sk-ant-fake"),
            agent_max_seconds=0.3,
            knowledge_ro_password=SecretStr("x"),
            knowledge_memory_password=SecretStr("x"),
        )
        result = investigate(CASE, make_provider(settings), registry(), Budget(max_seconds=0.3))
    assert (result.failure or "").startswith("time budget of 0.3 s is used up")
    assert result.elapsed_ms < 1_500
