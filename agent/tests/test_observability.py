import socket
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from agent.case import AlertRule, Case
from agent.llm.base import Completed, Message, Response, StreamEvent, ToolCall, ToolSpec, Usage
from agent.loop import Investigation, investigate
from agent.observability.metrics import AgentMetrics
from agent.observability.setup import Observability
from agent.observability.tracing import Tracing
from agent.prompts import SUBMIT_DOSSIER
from agent.tools.base import Tool
from agent.tools.catalog import CATALOG, BoundSqlTool
from agent.tools.registry import registry_for

CASE = Case(
    case_id=UUID(int=1),
    client_id=UUID(int=2),
    payment_id=UUID(int=3),
    alert_ts=datetime(2026, 11, 7, 3, 1, tzinfo=UTC),
    rule=AlertRule.BURST,
)
DOSSIER = {
    "recommendation": "likely_fraud",
    "scenario": "card_testing",
    "risk_score": 90,
    "summary": "burst",
    "evidence": [{"ref": "E1", "claim": "7 payments, 5 declined"}],
}


class Runner:
    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        return [
            {
                "payments_cnt": 7,
                "declined_cnt": 5,
                "sum_kopecks": 12_300,
                "approved_kopecks": 2_100,
                "merchants": 3,
                "cards": 1,
                "first_ts": datetime(2026, 11, 7, 2, 54),
                "last_ts": datetime(2026, 11, 7, 3, 1),
            }
        ]


class Provider:
    def __init__(self) -> None:
        self._turns = [
            [
                ToolCall(id="v", name="velocity", arguments={}),
                ToolCall(id="x", name="velocity", arguments={"minutes": 0}),
            ],
            [ToolCall(id="s", name=SUBMIT_DOSSIER, arguments=DOSSIER)],
        ]

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        raise AssertionError

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        yield Completed(
            response=Response(
                stop_reason="tool_use",
                tool_calls=self._turns.pop(0),
                model="claude-opus-5-5",
                usage=Usage(input_tokens=100, output_tokens=20, cache_read_tokens=50),
            )
        )


class FakeObservation:
    def __init__(self, log: list[tuple[str, str, int]], name: str, depth: int) -> None:
        self.fields: dict[str, Any] = {}
        self._log = log
        self._name = name
        self._depth = depth

    def update(self, **fields: Any) -> None:
        self.fields.update(fields)


class FakeTraceClient:
    def __init__(self) -> None:
        self.log: list[tuple[str, str, int]] = []
        self.observations: list[FakeObservation] = []
        self.flushed = False
        self._depth = 0

    @contextmanager
    def start_as_current_observation(self, **fields: Any) -> Iterator[FakeObservation]:
        observation = FakeObservation(self.log, fields["name"], self._depth)
        observation.fields.update(fields)
        self.log.append((fields["as_type"], fields["name"], self._depth))
        self.observations.append(observation)
        self._depth += 1
        try:
            yield observation
        finally:
            self._depth -= 1

    def flush(self) -> None:
        self.flushed = True


def run_with(observability: Observability) -> Investigation:
    tools: list[Tool] = [BoundSqlTool(tool, Runner()) for tool in CATALOG]

    def attempt(provider: Any, used_tools: list[Tool]) -> Investigation:
        return investigate(CASE, provider, registry_for(CASE.scope(), used_tools, 10))

    return observability.run(CASE, Provider(), tools, attempt)


def test_without_backends_the_investigation_runs_unchanged() -> None:
    result = run_with(Observability())
    assert result.status == "completed"


def test_tracing_nests_llm_and_tool_observations_under_the_investigation() -> None:
    client = FakeTraceClient()
    observability = Observability(tracing=Tracing(client))
    result = run_with(observability)
    observability.close()

    assert result.status == "completed"
    assert client.log == [
        ("agent", "investigation", 0),
        ("generation", "llm", 1),
        ("tool", "velocity", 1),
        ("generation", "llm", 1),
    ]
    root, first_llm, tool, _ = client.observations
    assert root.fields["output"]["recommendation"] == "likely_fraud"
    assert root.fields["metadata"]["status"] == "completed"
    assert first_llm.fields["model"] == "claude-opus-5-5"
    assert first_llm.fields["usage_details"]["input"] == 100
    assert first_llm.fields["cost_details"]["total"] > 0
    assert tool.fields["output"] == {"rows": 1, "truncated": False}
    assert client.flushed


def test_metrics_count_investigations_tokens_and_tools() -> None:
    metrics = AgentMetrics(frozenset({"velocity"}))
    result = run_with(Observability())
    metrics.observe(result)
    value = metrics.registry.get_sample_value
    model = "claude-opus-5-5"

    assert (
        value(
            "agent_investigations_total",
            {"model": model, "status": "completed", "recommendation": "likely_fraud"},
        )
        == 1
    )
    assert value("agent_llm_tokens_total", {"model": model, "kind": "input"}) == 200
    assert value("agent_llm_tokens_total", {"model": model, "kind": "cache_read"}) == 100
    assert value("agent_tool_calls_total", {"tool": "velocity", "outcome": "ok"}) == 1
    assert value("agent_tool_calls_total", {"tool": "velocity", "outcome": "error"}) == 1
    assert value("agent_llm_cost_nano_usd_total", {"model": model}) == result.cost_nano_usd
    assert value("agent_tool_calls_total", {"tool": SUBMIT_DOSSIER, "outcome": "ok"}) is None


def test_push_failure_is_logged_not_raised() -> None:
    metrics = AgentMetrics()
    metrics.push("http://127.0.0.1:9")


def test_tool_names_outside_the_catalog_share_one_label() -> None:
    metrics = AgentMetrics(frozenset({"client_history"}))
    metrics.observe(run_with(Observability()))
    value = metrics.registry.get_sample_value
    assert value("agent_tool_calls_total", {"tool": "unknown", "outcome": "ok"}) == 1
    assert value("agent_tool_calls_total", {"tool": "velocity", "outcome": "ok"}) is None


def test_a_gateway_that_does_not_speak_http_is_only_a_warning() -> None:
    server = socket.create_server(("127.0.0.1", 0))

    def answer() -> None:
        conn, _ = server.accept()
        with conn:
            conn.recv(65536)
            conn.sendall(b"this is not http\r\n\r\n")

    threading.Thread(target=answer, daemon=True).start()
    try:
        AgentMetrics().push(f"http://127.0.0.1:{server.getsockname()[1]}")
    finally:
        server.close()
