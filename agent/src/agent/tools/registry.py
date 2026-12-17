import json
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal
from uuid import UUID

from clickhouse_connect.driver.client import Client
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from agent.llm.base import ToolCall, ToolSpec
from agent.tools.base import QueryRunner, Tool, ToolError
from agent.tools.catalog import CATALOG, BoundSqlTool, SqlTool
from agent.tools.models import CaseScope

DEFAULT_MAX_CALLS = 30


class NoQueries:
    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        raise AssertionError("tools are passed already bound")


def registry_for(scope: CaseScope, tools: Sequence[Tool], max_calls: int) -> "Registry":
    return Registry(NoQueries(), scope, tools=(), max_calls=max_calls, extra_tools=tools)


class ClickHouseRunner:
    def __init__(self, client: Client) -> None:
        self._client = client

    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        return list(self._client.query(sql, parameters=dict(parameters)).named_results())


class ToolResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ref: str
    tool: str
    arguments: dict[str, JsonValue]
    columns: list[str]
    rows: list[list[JsonValue]]
    truncated: bool
    payment_ids: frozenset[UUID] = Field(default=frozenset(), exclude=True)
    source: Literal["client_data", "knowledge"] = "client_data"

    def for_model(self) -> str:
        return json.dumps(
            {
                "ref": self.ref,
                "tool": self.tool,
                "arguments": self.arguments,
                "row_count": len(self.rows),
                "truncated": self.truncated,
                "source": self.source,
                "columns": self.columns,
                "rows": self.rows,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )


class ToolOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    call_id: str
    name: str
    is_error: bool
    text: str
    result: ToolResult | None = None
    elapsed_ms: float


def describe_validation_error(err: ValidationError) -> str:
    problems = []
    for error in err.errors(include_url=False):
        where = ".".join(str(part) for part in error["loc"]) or "arguments"
        problems.append(f"{where}: {error['msg']}")
    return "; ".join(problems)


class Registry:
    def __init__(
        self,
        runner: QueryRunner,
        scope: CaseScope,
        tools: Sequence[SqlTool] = CATALOG,
        max_calls: int = DEFAULT_MAX_CALLS,
        extra_tools: Sequence[Tool] = (),
    ) -> None:
        self._scope = scope
        bound: list[Tool] = [BoundSqlTool(tool, runner) for tool in tools]
        self._tools: dict[str, Tool] = {}
        for tool in [*bound, *extra_tools]:
            if tool.name in self._tools:
                raise ValueError(f"two tools are named {tool.name!r}")
            self._tools[tool.name] = tool
        self._max_calls = max_calls
        self._calls = 0
        self.results: dict[str, ToolResult] = {}

    @property
    def scope(self) -> CaseScope:
        return self._scope

    @property
    def calls(self) -> int:
        return self._calls

    def specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_model.model_json_schema(),
            )
            for tool in self._tools.values()
        ]

    def handles(self, name: str) -> bool:
        return name in self._tools

    def execute(self, call: ToolCall) -> ToolOutcome:
        started = time.perf_counter()
        is_error, text, result = self._run(call)
        return ToolOutcome(
            call_id=call.id,
            name=call.name,
            is_error=is_error,
            text=text,
            result=result,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )

    def _run(self, call: ToolCall) -> tuple[bool, str, ToolResult | None]:
        tool = self._tools.get(call.name)
        if tool is None:
            available = ", ".join(sorted(self._tools))
            return True, f"unknown tool {call.name!r}; available tools: {available}", None
        if self._calls >= self._max_calls:
            return (
                True,
                f"the budget of {self._max_calls} tool calls is used up; "
                "submit the dossier with the evidence you already have",
                None,
            )
        self._calls += 1

        try:
            args = tool.input_model.model_validate(call.arguments, context={"scope": self._scope})
        except ValidationError as err:
            return (
                True,
                f"invalid arguments for {tool.name}: {describe_validation_error(err)}. "
                "Fix the arguments and call the tool again.",
                None,
            )

        try:
            data = tool.run(self._scope, args)
        except ToolError as err:
            return True, str(err), None

        result = ToolResult(ref=f"E{len(self.results) + 1}", tool=tool.name, **data.model_dump())
        self.results[result.ref] = result
        return False, result.for_model(), result
