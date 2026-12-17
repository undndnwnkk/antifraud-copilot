import itertools
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from agent.case import AlertRule, Case
from agent.dossier import Recommendation
from agent.llm.base import (
    Completed,
    LLMError,
    Message,
    Response,
    StopReason,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallStarted,
    ToolSpec,
    Usage,
)
from agent.loop import Budget, LoopEvent, StepStarted, ToolFinished, investigate
from agent.prompts import SUBMIT_DOSSIER
from agent.tools.registry import Registry

CASE = Case(
    case_id=UUID(int=10),
    client_id=UUID(int=11),
    payment_id=UUID(int=12),
    alert_ts=datetime(2026, 11, 20, 3, 15, tzinfo=UTC),
    rule=AlertRule.BURST,
)
VELOCITY_ROW = {
    "payments_cnt": 7,
    "declined_cnt": 5,
    "sum_kopecks": 12_300,
    "approved_kopecks": 2_100,
    "merchants": 3,
    "cards": 1,
    "first_ts": datetime(2026, 11, 20, 3, 1),
    "last_ts": datetime(2026, 11, 20, 3, 15),
}
USAGE = Usage(input_tokens=1000, output_tokens=200, cache_read_tokens=5000, cache_write_tokens=0)
DOSSIER = {
    "recommendation": "likely_fraud",
    "scenario": "card_testing",
    "risk_score": 90,
    "summary": "Burst of declined payments before the alert.",
    "evidence": [
        {"ref": "E1", "claim": "7 payments in 30 minutes, 5 declined"},
        {"ref": "E1", "claim": "alert payment", "payment_ids": [str(CASE.payment_id)]},
    ],
}


class FakeRunner:
    def __init__(self) -> None:
        self.calls = 0

    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        self.calls += 1
        return [VELOCITY_ROW]


def tool_turn(*calls: tuple[str, dict[str, Any]]) -> Response:
    return Response(
        stop_reason="tool_use",
        text="Looking.",
        tool_calls=[
            ToolCall(id=f"call_{n}", name=name, arguments=args)
            for n, (name, args) in enumerate(calls)
        ],
        model="claude-opus-5-5",
        usage=USAGE,
    )


def text_turn(stop_reason: StopReason = "end_turn") -> Response:
    return Response(stop_reason=stop_reason, text="I think it is fraud.", usage=USAGE)


class ScriptedProvider:
    def __init__(self, *script: Response | LLMError) -> None:
        self._script = list(script)
        self.requests: list[list[Message]] = []

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        raise AssertionError("the loop streams")

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        assert SUBMIT_DOSSIER in {tool.name for tool in tools}
        self.requests.append(list(messages))
        step = self._script.pop(0)
        if isinstance(step, LLMError):
            raise step
        if step.text:
            yield TextDelta(text=step.text)
        for call in step.tool_calls:
            yield ToolCallStarted(id=call.id, name=call.name)
        yield Completed(response=step)


def registry() -> Registry:
    return Registry(FakeRunner(), CASE.scope())


def test_investigation_ends_with_a_checked_dossier() -> None:
    provider = ScriptedProvider(
        tool_turn(("velocity", {"minutes": 30})),
        tool_turn((SUBMIT_DOSSIER, DOSSIER)),
    )
    events: list[LoopEvent] = []
    result = investigate(CASE, provider, registry(), on_event=events.append)

    assert result.status == "completed"
    assert result.failure is None
    assert result.dossier is not None
    assert result.dossier.recommendation is Recommendation.LIKELY_FRAUD
    assert result.steps == 2
    assert result.usage == USAGE + USAGE
    assert result.cost_nano_usd == 2 * (1000 * 4_000 + 200 * 20_000 + 5000 * 200)
    assert [r.ref for r in result.results] == ["E1"]
    assert [call.name for call in result.tool_calls] == ["velocity", SUBMIT_DOSSIER]
    assert [type(event) for event in events] == [
        StepStarted,
        TextDelta,
        ToolCallStarted,
        ToolFinished,
        StepStarted,
        TextDelta,
        ToolCallStarted,
        ToolFinished,
    ]


def test_tool_results_go_back_to_the_model() -> None:
    provider = ScriptedProvider(
        tool_turn(("velocity", {"minutes": 30}), ("velocity", {"minutes": 0})),
        tool_turn((SUBMIT_DOSSIER, DOSSIER)),
    )
    investigate(CASE, provider, registry())
    second = provider.requests[1]
    assert [m.role for m in second] == ["user", "assistant", "tool", "tool"]
    assert second[1].provider_state == []
    assert second[2].tool_call_id == "call_0" and not second[2].is_error
    assert '"ref":"E1"' in second[2].text
    assert second[3].is_error
    assert "invalid arguments for velocity" in second[3].text


def test_rejected_dossier_can_be_fixed() -> None:
    wrong = {**DOSSIER, "evidence": [{"ref": "E7", "claim": "made up"}]}
    provider = ScriptedProvider(
        tool_turn(("velocity", {})),
        tool_turn((SUBMIT_DOSSIER, wrong)),
        tool_turn((SUBMIT_DOSSIER, DOSSIER)),
    )
    result = investigate(CASE, provider, registry())
    assert result.status == "completed"
    rejection = provider.requests[2][-1]
    assert rejection.is_error
    assert "E7 is not a ref of a successful tool result" in rejection.text
    assert [call.is_error for call in result.tool_calls] == [False, True, False]


def test_plain_text_answer_gets_one_nudge() -> None:
    provider = ScriptedProvider(
        tool_turn(("velocity", {})), text_turn(), tool_turn((SUBMIT_DOSSIER, DOSSIER))
    )
    result = investigate(CASE, provider, registry())
    assert result.status == "completed"
    assert provider.requests[2][-1].role == "user"
    assert SUBMIT_DOSSIER in provider.requests[2][-1].text


def test_second_plain_text_answer_fails() -> None:
    result = investigate(CASE, ScriptedProvider(text_turn(), text_turn()), registry())
    assert result.status == "failed"
    assert result.dossier is None
    assert result.failure == "the model ended without submitting a dossier"


def test_refusal_fails_without_running_tools() -> None:
    runner = FakeRunner()
    refusal = tool_turn(("velocity", {})).model_copy(update={"stop_reason": "refusal"})
    result = investigate(CASE, ScriptedProvider(refusal), Registry(runner, CASE.scope()))
    assert result.status == "failed"
    assert result.failure == "the model refused to continue"
    assert runner.calls == 0


def test_max_tokens_fails() -> None:
    result = investigate(CASE, ScriptedProvider(text_turn("max_tokens")), registry())
    assert result.failure == "the model reply hit max_tokens"


def test_step_budget() -> None:
    provider = ScriptedProvider(*[tool_turn(("velocity", {})) for _ in range(3)])
    result = investigate(CASE, provider, registry(), Budget(max_steps=3))
    assert result.status == "failed"
    assert result.failure == "step budget of 3 is used up"
    assert result.steps == 3
    assert len(result.results) == 3


def test_time_budget_stops_between_tool_calls() -> None:
    ticks = itertools.chain([0.0, 0.0], itertools.repeat(400.0))
    runner = FakeRunner()
    provider = ScriptedProvider(tool_turn(("velocity", {}), ("velocity", {})))
    result = investigate(
        CASE,
        provider,
        Registry(runner, CASE.scope()),
        Budget(max_seconds=300),
        clock=lambda: next(ticks),
    )
    assert result.failure == "time budget of 300 s is used up"
    assert result.steps == 1
    assert runner.calls == 0
    assert all(
        call.error == "skipped: time budget of 300 s is used up" for call in result.tool_calls
    )


def test_calls_after_an_accepted_dossier_are_skipped() -> None:
    runner = FakeRunner()
    provider = ScriptedProvider(
        tool_turn(("velocity", {})),
        tool_turn((SUBMIT_DOSSIER, DOSSIER), ("velocity", {})),
    )
    result = investigate(CASE, provider, Registry(runner, CASE.scope()))
    assert result.status == "completed"
    assert runner.calls == 1
    assert result.tool_calls[-1].error == "skipped: the dossier is already accepted"


def test_empty_reply_is_not_sent_back() -> None:
    empty = Response(stop_reason="end_turn", usage=USAGE)
    provider = ScriptedProvider(
        tool_turn(("velocity", {})), empty, tool_turn((SUBMIT_DOSSIER, DOSSIER))
    )
    result = investigate(CASE, provider, registry())
    assert result.status == "completed"
    assert [m.role for m in provider.requests[2]] == ["user", "assistant", "tool", "user"]


def test_cost_is_summed_per_model_and_unknown_when_a_price_is_missing() -> None:
    unknown = tool_turn(("velocity", {})).model_copy(update={"model": "local-model"})
    provider = ScriptedProvider(unknown, tool_turn((SUBMIT_DOSSIER, DOSSIER)))
    result = investigate(CASE, provider, registry())
    assert result.status == "completed"
    assert result.cost_nano_usd is None


def test_llm_error_fails_the_investigation() -> None:
    provider = ScriptedProvider(LLMError("Anthropic request failed: overloaded"))
    result = investigate(CASE, provider, registry())
    assert result.status == "failed"
    assert result.failure == "Anthropic request failed: overloaded"


def test_investigation_round_trips_through_json() -> None:
    provider = ScriptedProvider(tool_turn(("velocity", {})), tool_turn((SUBMIT_DOSSIER, DOSSIER)))
    result = investigate(CASE, provider, registry())
    restored = type(result).model_validate_json(result.model_dump_json())
    assert restored.dossier == result.dossier
    assert restored.results[0].rows == result.results[0].rows


class EndlessThinker:
    def __init__(self) -> None:
        self.closed = False

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        raise AssertionError

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        try:
            while True:
                yield ThinkingDelta(chars=10)
        finally:
            self.closed = True


def test_time_budget_stops_a_turn_that_never_ends() -> None:
    ticks = itertools.count(0.0, 50.0)
    provider = EndlessThinker()
    result = investigate(
        CASE, provider, registry(), Budget(max_seconds=300), clock=lambda: next(ticks)
    )
    assert result.status == "failed"
    assert result.failure == "time budget of 300 s is used up"
    assert provider.closed
