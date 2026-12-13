from typing import cast

from anthropic import Anthropic, omit
from anthropic.types.beta import (
    BetaContentBlockParam,
    BetaMessage,
    BetaMessageParam,
    BetaToolParam,
    BetaToolResultBlockParam,
)

from agent.llm.base import Message, Response, StopReason, ToolCall, ToolSpec

MAX_TOKENS = 16_000
FALLBACK_BETA = "server-side-fallback-2026-07-01"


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
            raise ValueError(f"unsupported stop_reason from Anthropic: {stop_reason}")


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
    )


class AnthropicProvider:
    def __init__(self, client: Anthropic, model_name: str) -> None:
        self._client = client
        self._model = model_name

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        reply = self._client.beta.messages.create(
            model=self._model,
            max_tokens=MAX_TOKENS,
            system=system or omit,
            messages=to_anthropic_messages(messages),
            tools=[to_anthropic_tool(tool) for tool in tools] or omit,
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        return from_anthropic(reply)
