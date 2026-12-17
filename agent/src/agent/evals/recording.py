from collections import defaultdict, deque
from collections.abc import Iterator, Sequence
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue

from agent.llm.base import (
    Completed,
    LLMError,
    LLMProvider,
    Message,
    Response,
    StreamEvent,
    TextDelta,
    ToolCallStarted,
    ToolSpec,
)
from agent.loop import Investigation
from agent.tools.base import Tool, ToolData, ToolError
from agent.tools.models import CaseScope


class ReplayMismatchError(Exception):
    pass


class RecordedTool(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    arguments: dict[str, JsonValue] | None = None
    data: ToolData | None = None
    error: str | None = None


class CaseRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: UUID
    responses: list[Response]
    tools: list[RecordedTool]
    investigation: Investigation


class RecordingProvider:
    def __init__(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.responses: list[Response] = []

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        response = self._inner.complete(system, messages, tools)
        self.responses.append(response)
        return response

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        for event in self._inner.stream(system, messages, tools):
            if isinstance(event, Completed):
                self.responses.append(event.response)
            yield event


class RecordingTool:
    def __init__(self, inner: Tool, log: list[RecordedTool]) -> None:
        self._inner = inner
        self._log = log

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
        arguments = args.model_dump(mode="json")
        try:
            data = self._inner.run(scope, args)
        except ToolError as err:
            self._log.append(RecordedTool(name=self.name, arguments=arguments, error=str(err)))
            raise
        self._log.append(RecordedTool(name=self.name, arguments=arguments, data=data))
        return data


class ReplayProvider:
    def __init__(self, responses: Sequence[Response]) -> None:
        self._responses = deque(responses)

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        if not self._responses:
            raise LLMError("the recording has no more model responses")
        return self._responses.popleft()

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        response = self.complete(system, messages, tools)
        if response.text:
            yield TextDelta(text=response.text)
        for call in response.tool_calls:
            yield ToolCallStarted(id=call.id, name=call.name)
        yield Completed(response=response)


class ReplayTool:
    def __init__(self, template: Tool, outputs: Sequence[RecordedTool]) -> None:
        self._template = template
        self._outputs = deque(outputs)

    @property
    def name(self) -> str:
        return self._template.name

    @property
    def description(self) -> str:
        return self._template.description

    @property
    def input_model(self) -> type[BaseModel]:
        return self._template.input_model

    def run(self, scope: CaseScope, args: BaseModel) -> ToolData:
        if not self._outputs:
            raise ReplayMismatchError(f"the recording has no more results for {self.name}")
        output = self._outputs.popleft()
        arguments = args.model_dump(mode="json")
        if output.arguments is not None and output.arguments != arguments:
            raise ReplayMismatchError(
                f"{self.name} was called with {arguments}, recorded with {output.arguments}"
            )
        if output.data is None:
            raise ToolError(output.error or f"{self.name} failed")
        return output.data


def replay_tools(templates: Sequence[Tool], record: CaseRecord) -> list[Tool]:
    by_name: dict[str, list[RecordedTool]] = defaultdict(list)
    for output in record.tools:
        by_name[output.name].append(output)
    return [ReplayTool(template, by_name[template.name]) for template in templates]
