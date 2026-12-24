import time
from collections.abc import Callable, Iterator
from typing import Literal, cast

import httpx2
from anthropic import Anthropic, APIError, omit
from anthropic.types.beta import (
    BetaContentBlockParam,
    BetaMessage,
    BetaMessageParam,
    BetaToolParam,
    BetaToolResultBlockParam,
    BetaUsage,
)

from agent.llm.base import (
    Completed,
    LLMError,
    Message,
    Response,
    StopReason,
    StreamEvent,
    StreamProgress,
    TextDelta,
    ToolCall,
    ToolCallStarted,
    ToolSpec,
    Usage,
)

MAX_TOKENS = 16_000
STREAM_MAX_TOKENS = 32_000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

type Effort = Literal["low", "medium", "high", "xhigh", "max"]


def to_anthropic_messages(messages: list[Message]) -> list[BetaMessageParam]:
    pending: list[BetaContentBlockParam] = []
    result: list[BetaMessageParam] = []

    for message in messages:
        match message.role:
            case "user":
                if pending:
                    result.append({"role": "user", "content": pending})
                    pending = []
                result.append({"role": "user", "content": message.text})
            case "assistant":
                if pending:
                    result.append({"role": "user", "content": pending})
                    pending = []
                result.append({"role": "assistant", "content": assistant_blocks(message)})
            case "tool":
                if message.tool_call_id is None:
                    raise ValueError("tool message without tool_call_id")
                tool_result: BetaToolResultBlockParam = {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": message.text,
                }
                if message.is_error:
                    tool_result["is_error"] = True
                pending.append(tool_result)

    if pending:
        result.append({"role": "user", "content": pending})
    return result


def assistant_blocks(message: Message) -> list[BetaContentBlockParam]:
    if message.provider_state:
        return cast(list[BetaContentBlockParam], message.provider_state)
    blocks: list[BetaContentBlockParam] = []
    if message.text:
        blocks.append({"type": "text", "text": message.text})
    for call in message.tool_calls:
        blocks.append(
            {"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments}
        )
    return blocks


def to_anthropic_tool(tool: ToolSpec) -> BetaToolParam:
    return {"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}


def anthropic_stop_reason_convert(stop_reason: str | None) -> StopReason:
    match stop_reason:
        case "end_turn" | "stop_sequence":
            return "end_turn"
        case "tool_use":
            return "tool_use"
        case "max_tokens" | "model_context_window_exceeded":
            return "max_tokens"
        case "refusal":
            return "refusal"
        case _:
            raise LLMError(f"unsupported stop_reason from Anthropic: {stop_reason}")


def from_anthropic_usage(usage: BetaUsage) -> Usage:
    return Usage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
    )


def from_anthropic(reply: BetaMessage) -> Response:
    texts: list[str] = []
    tool_calls: list[ToolCall] = []
    for block in reply.content:
        match block.type:
            case "text":
                texts.append(block.text)
            case "tool_use":
                tool_calls.append(ToolCall(id=block.id, name=block.name, arguments=block.input))
    return Response(
        stop_reason=anthropic_stop_reason_convert(reply.stop_reason),
        text="".join(texts) or None,
        tool_calls=tool_calls,
        provider_state=[block.to_dict() for block in reply.content],
        model=reply.model,
        usage=from_anthropic_usage(reply.usage),
    )


class DeadlineStream(httpx2.SyncByteStream):
    def __init__(
        self, inner: httpx2.SyncByteStream, max_seconds: float, clock: Callable[[], float]
    ) -> None:
        self._inner = inner
        self._max_seconds = max_seconds
        self._clock = clock
        self._deadline = clock() + max_seconds

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._inner:
            if self._clock() > self._deadline:
                raise httpx2.ReadTimeout(f"the reply took longer than {self._max_seconds:g} s")
            yield chunk

    def close(self) -> None:
        self._inner.close()


def limit_reply_time(
    max_seconds: float, clock: Callable[[], float] = time.monotonic
) -> Callable[[httpx2.Response], None]:
    def limit(response: httpx2.Response) -> None:
        response.stream = DeadlineStream(
            cast(httpx2.SyncByteStream, response.stream), max_seconds, clock
        )

    return limit


class AnthropicProvider:
    def __init__(self, client: Anthropic, model_name: str, effort: Effort = "medium") -> None:
        self._client = client
        self._model = model_name
        self._effort: Effort = effort

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        try:
            return from_anthropic(self._create(system, messages, tools))
        except APIError as err:
            raise LLMError(f"Anthropic request failed: {err}") from err

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        try:
            yield from self._stream(system, messages, tools)
        except (APIError, httpx2.HTTPError) as err:
            raise LLMError(f"Anthropic request failed: {err}") from err
        except ValueError as err:
            raise LLMError(f"unreadable reply from Anthropic: {type(err).__name__}") from err

    def _create(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> BetaMessage:
        return self._client.beta.messages.create(
            model=self._model,
            max_tokens=MAX_TOKENS,
            system=system or omit,
            messages=to_anthropic_messages(messages),
            tools=[to_anthropic_tool(tool) for tool in tools] or omit,
            output_config={"effort": self._effort},
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )

    def _stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        with self._client.beta.messages.stream(
            model=self._model,
            max_tokens=STREAM_MAX_TOKENS,
            system=system or omit,
            messages=to_anthropic_messages(messages),
            tools=[to_anthropic_tool(tool) for tool in tools] or omit,
            output_config={"effort": self._effort},
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            for event in stream:
                if event.type == "text":
                    yield TextDelta(text=event.text)
                elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                    yield ToolCallStarted(id=event.content_block.id, name=event.content_block.name)
                else:
                    yield StreamProgress()
            reply = stream.get_final_message()
        yield Completed(response=from_anthropic(reply))
