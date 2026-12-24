import time
from collections.abc import Callable
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from agent.case import Case
from agent.dossier import Dossier
from agent.llm.base import (
    Completed,
    LLMError,
    LLMProvider,
    Message,
    Response,
    StreamProgress,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallStarted,
    ToolSpec,
    Usage,
)
from agent.pricing import cost_nano_usd
from agent.prompts import SUBMIT_DOSSIER, SYSTEM_PROMPT, case_brief
from agent.tools.registry import Registry, ToolResult, describe_validation_error

NUDGE = f"Call {SUBMIT_DOSSIER} now with the evidence you have; do not answer in plain text."


class OutOfTimeError(Exception):
    pass


class Budget(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_steps: int = Field(default=12, ge=1)
    max_seconds: float = Field(default=300, gt=0)


class StepStarted(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["step"] = "step"
    step: int


class ToolFinished(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["tool_result"] = "tool_result"
    call_id: str
    name: str
    is_error: bool
    ref: str | None
    rows: int
    truncated: bool
    elapsed_ms: float
    error: str | None


type LoopEvent = TextDelta | ThinkingDelta | ToolCallStarted | StepStarted | ToolFinished
type EventSink = Callable[[LoopEvent], None]


class Investigation(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: UUID
    status: Literal["completed", "failed"]
    dossier: Dossier | None
    failure: str | None
    model: str
    steps: int
    tool_calls: list[ToolFinished]
    results: list[ToolResult]
    usage: Usage
    cost_nano_usd: int | None
    elapsed_ms: float


class _Run:
    def __init__(
        self,
        case: Case,
        provider: LLMProvider,
        registry: Registry,
        budget: Budget,
        on_event: EventSink,
        clock: Callable[[], float],
        model: str,
    ) -> None:
        self.case = case
        self.provider = provider
        self.registry = registry
        self.budget = budget
        self.on_event = on_event
        self.clock = clock
        self.started = clock()
        self.messages = [Message(role="user", text=case_brief(case))]
        self.tools: list[ToolSpec] = [*registry.specs(), submit_dossier_spec()]
        self.usage = Usage()
        self.model = model
        self.steps = 0
        self.calls: list[ToolFinished] = []
        self.dossier: Dossier | None = None
        self.cost: int | None = 0

    def out_of_time(self) -> bool:
        return self.clock() - self.started > self.budget.max_seconds

    def add_cost(self, response: Response) -> None:
        cost = cost_nano_usd(response.model, response.usage)
        self.cost = None if cost is None or self.cost is None else self.cost + cost

    def run(self) -> Investigation:
        nudged = False
        while self.steps < self.budget.max_steps:
            if self.out_of_time():
                return self.finish(self.time_failure())
            self.steps += 1
            self.on_event(StepStarted(step=self.steps))
            try:
                response = self.ask()
            except (LLMError, OutOfTimeError) as err:
                late = isinstance(err, LLMError) and self.out_of_time()
                return self.finish(f"{self.time_failure()}: {err}" if late else str(err))
            self.usage += response.usage
            self.model = response.model or self.model
            self.add_cost(response)
            if response.text or response.tool_calls or response.provider_state:
                self.messages.append(
                    Message(
                        role="assistant",
                        text=response.text or "",
                        tool_calls=response.tool_calls,
                        provider_state=response.provider_state,
                    )
                )
            if response.stop_reason == "refusal":
                return self.finish("the model refused to continue")
            if response.stop_reason == "max_tokens":
                return self.finish("the model reply hit max_tokens")
            if not response.tool_calls:
                if nudged:
                    return self.finish("the model ended without submitting a dossier")
                nudged = True
                self.messages.append(Message(role="user", text=NUDGE))
                continue
            for call in response.tool_calls:
                self.handle(call)
            if self.dossier is not None:
                return self.finish(None)
            if self.out_of_time():
                return self.finish(self.time_failure())
        return self.finish(f"step budget of {self.budget.max_steps} is used up")

    def ask(self) -> Response:
        stream = self.provider.stream(SYSTEM_PROMPT, self.messages, self.tools)
        try:
            for event in stream:
                if isinstance(event, Completed):
                    return event.response
                if self.out_of_time():
                    raise OutOfTimeError(self.time_failure())
                if not isinstance(event, StreamProgress):
                    self.on_event(event)
        finally:
            close = getattr(stream, "close", None)
            if close is not None:
                close()
        raise LLMError("the provider stream ended without a response")

    def time_failure(self) -> str:
        return f"time budget of {self.budget.max_seconds:g} s is used up"

    def handle(self, call: ToolCall) -> None:
        skipped = None
        if self.dossier is not None:
            skipped = "skipped: the dossier is already accepted"
        elif call.name != SUBMIT_DOSSIER and self.out_of_time():
            skipped = f"skipped: {self.time_failure()}"
        if skipped is not None:
            finished = ToolFinished(
                call_id=call.id,
                name=call.name,
                is_error=True,
                ref=None,
                rows=0,
                truncated=False,
                elapsed_ms=0,
                error=skipped,
            )
            is_error, text = True, skipped
        elif call.name == SUBMIT_DOSSIER:
            is_error, text = self.submit(call.arguments)
            finished = ToolFinished(
                call_id=call.id,
                name=call.name,
                is_error=is_error,
                ref=None,
                rows=0,
                truncated=False,
                elapsed_ms=0,
                error=text if is_error else None,
            )
        else:
            outcome = self.registry.execute(call)
            is_error, text = outcome.is_error, outcome.text
            result = outcome.result
            finished = ToolFinished(
                call_id=call.id,
                name=call.name,
                is_error=is_error,
                ref=result.ref if result else None,
                rows=len(result.rows) if result else 0,
                truncated=result.truncated if result else False,
                elapsed_ms=outcome.elapsed_ms,
                error=text if is_error else None,
            )
        self.calls.append(finished)
        self.on_event(finished)
        self.messages.append(
            Message(role="tool", tool_call_id=call.id, text=text, is_error=is_error)
        )

    def submit(self, arguments: dict[str, Any]) -> tuple[bool, str]:
        if self.dossier is not None:
            return True, "a dossier was already accepted for this case"
        context = {"results": self.registry.results, "known_payment_ids": {self.case.payment_id}}
        try:
            self.dossier = Dossier.model_validate(arguments, context=context)
        except ValidationError as err:
            return (
                True,
                f"dossier rejected: {describe_validation_error(err)}. "
                f"Fix it and call {SUBMIT_DOSSIER} again.",
            )
        return False, "dossier accepted; it goes to the analyst for a decision"

    def finish(self, failure: str | None) -> Investigation:
        return Investigation(
            case_id=self.case.case_id,
            status="completed" if failure is None else "failed",
            dossier=self.dossier,
            failure=failure,
            model=self.model,
            steps=self.steps,
            tool_calls=self.calls,
            results=list(self.registry.results.values()),
            usage=self.usage,
            cost_nano_usd=self.cost,
            elapsed_ms=(self.clock() - self.started) * 1000,
        )


def submit_dossier_spec() -> ToolSpec:
    schema: dict[str, JsonValue] = Dossier.model_json_schema()
    return ToolSpec(
        name=SUBMIT_DOSSIER,
        description="Submit the dossier for the analyst. Call it once, at the end. It is checked: "
        "an error explains what to fix.",
        input_schema=schema,
    )


def ignore(_: LoopEvent) -> None:
    return None


def investigate(
    case: Case,
    provider: LLMProvider,
    registry: Registry,
    budget: Budget | None = None,
    on_event: EventSink = ignore,
    clock: Callable[[], float] = time.monotonic,
    model: str = "",
) -> Investigation:
    return _Run(case, provider, registry, budget or Budget(), on_event, clock, model).run()
