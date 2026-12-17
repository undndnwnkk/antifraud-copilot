from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from decimal import Decimal
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from agent.case import Case
from agent.llm.base import (
    Completed,
    LLMError,
    LLMProvider,
    Message,
    Response,
    StreamEvent,
    ToolSpec,
)
from agent.loop import Investigation
from agent.pricing import NANO_USD_PER_USD, cost_nano_usd
from agent.tools.base import Tool, ToolData, ToolError
from agent.tools.models import CaseScope

type ObservationType = Literal["agent", "generation", "tool"]
type Level = Literal["DEFAULT", "WARNING", "ERROR"]


class Observation(Protocol):
    def update(
        self,
        *,
        output: Any = None,
        metadata: Any = None,
        level: Level | None = None,
        status_message: str | None = None,
        model: str | None = None,
        usage_details: dict[str, int] | None = None,
        cost_details: dict[str, float] | None = None,
    ) -> object: ...


class TraceClient(Protocol):
    def start_as_current_observation(
        self,
        *,
        name: str,
        as_type: ObservationType,
        input: Any = None,
        metadata: Any = None,
    ) -> AbstractContextManager[Observation]: ...

    def flush(self) -> None: ...


def usd(nano_usd: int) -> float:
    return float(Decimal(nano_usd) / NANO_USD_PER_USD)


def last_user_text(messages: list[Message]) -> str:
    for message in reversed(messages):
        if message.role in ("user", "tool"):
            return message.text[:4000]
    return ""


class TracedProvider:
    def __init__(self, inner: LLMProvider, client: TraceClient) -> None:
        self._inner = inner
        self._client = client

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        for event in self.stream(system, messages, tools):
            if isinstance(event, Completed):
                return event.response
        raise LLMError("provider stream ended without a response")

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        with self._client.start_as_current_observation(
            name="llm", as_type="generation", input=last_user_text(messages)
        ) as generation:
            for event in self._inner.stream(system, messages, tools):
                if isinstance(event, Completed):
                    record_generation(generation, event.response)
                yield event


def record_generation(generation: Observation, response: Response) -> None:
    usage = response.usage
    cost = cost_nano_usd(response.model, usage)
    generation.update(
        model=response.model,
        output={
            "text": response.text,
            "tool_calls": [call.model_dump() for call in response.tool_calls],
            "stop_reason": response.stop_reason,
        },
        usage_details={
            "input": usage.input_tokens,
            "output": usage.output_tokens,
            "cache_read_input_tokens": usage.cache_read_tokens,
            "cache_creation_input_tokens": usage.cache_write_tokens,
        },
        cost_details=None if cost is None else {"total": usd(cost)},
    )


class TracedTool:
    def __init__(self, inner: Tool, client: TraceClient) -> None:
        self._inner = inner
        self._client = client

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def description(self) -> str:
        return self._inner.description

    @property
    def input_model(self) -> type[BaseModel]:
        return self._inner.input_model

    def run(self, scope: CaseScope, args: BaseModel) -> ToolData:
        with self._client.start_as_current_observation(
            name=self.name, as_type="tool", input=args.model_dump(mode="json")
        ) as observation:
            try:
                data = self._inner.run(scope, args)
            except ToolError as err:
                observation.update(level="ERROR", status_message=str(err))
                raise
            observation.update(
                output={"rows": len(data.rows), "truncated": data.truncated},
                metadata={"source": data.source},
            )
            return data


class Tracing:
    def __init__(self, client: TraceClient, mode: str = "live") -> None:
        self._client = client
        self._mode = mode

    def provider(self, inner: LLMProvider) -> LLMProvider:
        return TracedProvider(inner, self._client)

    def tools(self, tools: list[Tool]) -> list[Tool]:
        return [TracedTool(tool, self._client) for tool in tools]

    @contextmanager
    def investigation(self, case: Case) -> Iterator[Observation]:
        with self._client.start_as_current_observation(
            name="investigation",
            as_type="agent",
            input=case.model_dump(mode="json"),
            metadata={"case_id": str(case.case_id), "rule": case.rule.value, "mode": self._mode},
        ) as span:
            yield span

    @staticmethod
    def finish(span: Observation, investigation: Investigation) -> None:
        dossier = investigation.dossier
        span.update(
            output=dossier.model_dump(mode="json")
            if dossier
            else {"failure": investigation.failure},
            level="DEFAULT" if investigation.status == "completed" else "WARNING",
            metadata={
                "status": investigation.status,
                "steps": investigation.steps,
                "tool_calls": len(investigation.tool_calls),
            },
        )

    def flush(self) -> None:
        self._client.flush()
