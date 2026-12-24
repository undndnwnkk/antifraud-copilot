from collections.abc import Iterator
from typing import Any, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field

type StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal"]


class LLMError(Exception):
    pass


class ToolSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    input_schema: dict[str, Any]


class ToolCall(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    arguments: dict[str, Any]


class Message(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: Literal["user", "assistant", "tool"]
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    is_error: bool = False
    provider_state: list[dict[str, Any]] = Field(default_factory=list)


class Usage(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total_input_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens

    def __add__(self, other: Self) -> Self:
        return self.model_copy(
            update={
                "input_tokens": self.input_tokens + other.input_tokens,
                "output_tokens": self.output_tokens + other.output_tokens,
                "cache_read_tokens": self.cache_read_tokens + other.cache_read_tokens,
                "cache_write_tokens": self.cache_write_tokens + other.cache_write_tokens,
            }
        )


class Response(BaseModel):
    model_config = ConfigDict(frozen=True)

    stop_reason: StopReason
    text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    provider_state: list[dict[str, Any]] = Field(default_factory=list)
    model: str = ""
    usage: Usage = Field(default_factory=Usage)


class TextDelta(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["text"] = "text"
    text: str


class ThinkingDelta(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["thinking"] = "thinking"
    chars: int


class ToolCallStarted(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["tool_call"] = "tool_call"
    id: str
    name: str


class StreamProgress(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["progress"] = "progress"


class Completed(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["completed"] = "completed"
    response: Response


type StreamEvent = TextDelta | ThinkingDelta | ToolCallStarted | StreamProgress | Completed


class LLMProvider(Protocol):
    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response: ...

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]: ...
