import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import anyio
import mcp_types as types
from mcp import Client

from agent.mcp_server import build_server

CLIENT_ID = "8ea02346-092c-4801-698f-04f86747d24a"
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


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        self.calls.append(dict(parameters))
        return [VELOCITY_ROW]


def text_of(result: types.CallToolResult) -> str:
    (block,) = result.content
    assert isinstance(block, types.TextContent)
    return block.text


def test_lists_tools_that_need_client_and_moment() -> None:
    async def main() -> types.ListToolsResult:
        async with Client(build_server(FakeRunner())) as client:
            return await client.list_tools()

    tools = {tool.name: tool for tool in anyio.run(main).tools}
    assert set(tools) == {
        "client_history",
        "client_baseline",
        "velocity",
        "new_entities",
        "geo_jumps",
        "in_then_out",
    }
    schema = tools["velocity"].input_schema
    assert {"client_id", "at"} <= set(schema["required"])
    assert schema["additionalProperties"] is False


def test_call_runs_the_query_for_the_given_client() -> None:
    runner = FakeRunner()

    async def main() -> types.CallToolResult:
        async with Client(build_server(runner)) as client:
            return await client.call_tool(
                "velocity",
                {"client_id": CLIENT_ID, "at": "2026-11-20T06:15:00+03:00", "minutes": 15},
            )

    result = anyio.run(main)
    assert not result.is_error
    body = json.loads(text_of(result))
    assert body["tool"] == "velocity"
    assert body["arguments"] == {"at": "2026-11-20T03:15:00Z", "minutes": 15}
    assert str(runner.calls[0]["client_id"]) == CLIENT_ID
    assert runner.calls[0]["at"] == datetime(2026, 11, 20, 3, 15)


def test_invalid_arguments_are_a_tool_error() -> None:
    runner = FakeRunner()

    async def main() -> types.CallToolResult:
        async with Client(build_server(runner)) as client:
            return await client.call_tool("velocity", {"client_id": CLIENT_ID, "minutes": 15})

    result = anyio.run(main)
    assert result.is_error
    assert text_of(result).startswith("invalid arguments for velocity: at: Field required")
    assert runner.calls == []


def test_unknown_tool_is_a_tool_error() -> None:
    async def main() -> types.CallToolResult:
        async with Client(build_server(FakeRunner())) as client:
            return await client.call_tool("drop_table", {})

    result = anyio.run(main)
    assert result.is_error
    assert "unknown tool 'drop_table'" in text_of(result)
