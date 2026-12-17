import json
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import ClickHouseError
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from agent.llm.base import ToolCall, ToolSpec
from agent.tools.catalog import CATALOG, SqlTool
from agent.tools.models import CaseScope

MAX_ERROR_CHARS = 300
DEFAULT_MAX_CALLS = 30


class QueryRunner(Protocol):
    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]: ...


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

    def for_model(self) -> str:
        return json.dumps(
            {
                "ref": self.ref,
                "tool": self.tool,
                "arguments": self.arguments,
                "row_count": len(self.rows),
                "truncated": self.truncated,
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


def iso_utc(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


def first_line(text: str) -> str:
    line = text.strip().splitlines()[0] if text.strip() else "no details"
    return line[:MAX_ERROR_CHARS]


class Registry:
    def __init__(
        self,
        runner: QueryRunner,
        scope: CaseScope,
        tools: Sequence[SqlTool] = CATALOG,
        max_calls: int = DEFAULT_MAX_CALLS,
    ) -> None:
        self._runner = runner
        self._scope = scope
        self._tools = {tool.name: tool for tool in tools}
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
            ToolSpec(name=tool.name, description=tool.description, input_schema=tool.input_schema())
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
            raw = self._runner.rows(tool.sql, tool.parameters(self._scope, args))
        except ClickHouseError as err:
            return True, f"{tool.name} failed: {first_line(str(err))}", None

        try:
            rows = tool.parse_rows(raw)
        except ValidationError as err:
            return True, f"{tool.name} returned unexpected data: {err.error_count()} errors", None

        at = args.at or self._scope.at
        result = self._result(tool, at, args.model_dump(exclude={"at"}), rows)
        self.results[result.ref] = result
        return False, result.for_model(), result

    def _result(
        self,
        tool: SqlTool,
        at: datetime,
        window: dict[str, Any],
        rows: list[BaseModel],
    ) -> ToolResult:
        kept = rows[: tool.max_rows]
        dumped = [row.model_dump(mode="json") for row in kept]
        columns = list(tool.row_model.model_fields)
        payment_ids = {
            getattr(row, column)
            for row in kept
            for column in tool.payment_id_columns
            if getattr(row, column) is not None
        }
        return ToolResult(
            ref=f"E{len(self.results) + 1}",
            tool=tool.name,
            arguments={"at": iso_utc(at), **window},
            columns=columns,
            rows=[[row[column] for column in columns] for row in dumped],
            truncated=len(rows) > tool.max_rows,
            payment_ids=frozenset(payment_ids),
        )
