from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

type StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal"]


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
    provider_state: list[dict[str, Any]] = Field(default_factory=list)


class Response(BaseModel):
    model_config = ConfigDict(frozen=True)

    stop_reason: StopReason
    text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    provider_state: list[dict[str, Any]] = Field(default_factory=list)


class LLMProvider(Protocol):
    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response: ...
