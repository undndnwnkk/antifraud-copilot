import json
import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, ValidationError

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

ERROR_PREFIX = "ERROR: "


class OllamaFunction(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class OllamaToolCall(BaseModel):
    function: OllamaFunction


class OllamaMessage(BaseModel):
    content: str = ""
    thinking: str = ""
    tool_calls: list[OllamaToolCall] = Field(default_factory=list)


class OllamaChunk(BaseModel):
    message: OllamaMessage = Field(default_factory=OllamaMessage)
    done: bool = False
    done_reason: str | None = None
    prompt_eval_count: int = 0
    eval_count: int = 0
    error: str | None = None


def to_ollama_messages(system: str, messages: list[Message]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
    names: dict[str, str] = {}
    for message in messages:
        match message.role:
            case "user":
                result.append({"role": "user", "content": message.text})
            case "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": message.text}
                if message.tool_calls:
                    entry["tool_calls"] = [
                        {"function": {"name": call.name, "arguments": call.arguments}}
                        for call in message.tool_calls
                    ]
                    names.update({call.id: call.name for call in message.tool_calls})
                result.append(entry)
            case "tool":
                if message.tool_call_id is None or message.tool_call_id not in names:
                    raise ValueError("tool message without a matching tool call")
                text = ERROR_PREFIX + message.text if message.is_error else message.text
                result.append(
                    {"role": "tool", "content": text, "tool_name": names[message.tool_call_id]}
                )
    return result


def to_ollama_tool(tool: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema,
        },
    }


def stop_reason(done_reason: str | None, tool_calls: list[ToolCall]) -> StopReason:
    if tool_calls:
        return "tool_use"
    if done_reason == "length":
        return "max_tokens"
    return "end_turn"


class OllamaProvider:
    def __init__(
        self,
        client: httpx.Client,
        model_name: str,
        num_ctx: int = 16_384,
        think: bool = True,
        num_thread: int | None = None,
        num_predict: int = 4096,
        request_seconds: float = 600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._num_predict = num_predict
        self._request_seconds = request_seconds
        self._clock = clock
        self._model = model_name
        self._num_ctx = num_ctx
        self._think = think
        self._num_thread = num_thread

    def _options(self) -> dict[str, int]:
        options = {
            "num_ctx": self._num_ctx,
            "num_predict": self._num_predict,
            "temperature": 0,
        }
        if self._num_thread is not None:
            options["num_thread"] = self._num_thread
        return options

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        for event in self.stream(system, messages, tools):
            if isinstance(event, Completed):
                return event.response
        raise LLMError("Ollama stream ended without a response")

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        body = {
            "model": self._model,
            "messages": to_ollama_messages(system, messages),
            "tools": [to_ollama_tool(tool) for tool in tools],
            "stream": True,
            "think": self._think,
            "options": self._options(),
        }
        texts: list[str] = []
        calls: list[ToolCall] = []
        deadline = self._clock() + self._request_seconds
        try:
            with self._client.stream("POST", "/api/chat", json=body) as response:
                if response.status_code >= 400:
                    response.read()
                    raise LLMError(
                        f"Ollama returned HTTP {response.status_code}: {response.text[:200]}"
                    )
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    if self._clock() > deadline:
                        raise LLMError(
                            f"Ollama request took longer than {self._request_seconds:g} s"
                        )
                    chunk = OllamaChunk.model_validate_json(line)
                    if chunk.error:
                        raise LLMError(f"Ollama failed: {chunk.error}")
                    if chunk.message.thinking:
                        yield ThinkingDelta(chars=len(chunk.message.thinking))
                    if chunk.message.content:
                        texts.append(chunk.message.content)
                        yield TextDelta(text=chunk.message.content)
                    for raw in chunk.message.tool_calls:
                        call = ToolCall(
                            id=f"call_{uuid4().hex[:12]}",
                            name=raw.function.name,
                            arguments=raw.function.arguments,
                        )
                        calls.append(call)
                        yield ToolCallStarted(id=call.id, name=call.name)
                    if chunk.done:
                        yield Completed(
                            response=Response(
                                stop_reason=stop_reason(chunk.done_reason, calls),
                                text="".join(texts) or None,
                                tool_calls=calls,
                                model=self._model,
                                usage=Usage(
                                    input_tokens=chunk.prompt_eval_count,
                                    output_tokens=chunk.eval_count,
                                ),
                            )
                        )
                        return
        except httpx.HTTPError as err:
            raise LLMError(f"Ollama request failed: {type(err).__name__}: {err}") from err
        except (ValidationError, json.JSONDecodeError) as err:
            raise LLMError(f"unexpected Ollama response: {err}") from err
        raise LLMError("Ollama stream ended without done")
