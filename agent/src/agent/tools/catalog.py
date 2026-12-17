import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from clickhouse_connect.driver.exceptions import ClickHouseError
from pydantic import BaseModel, ValidationError

from agent.tools.base import QueryRunner, ToolData, ToolError
from agent.tools.models import (
    BaselineInput,
    BaselineRow,
    CaseScope,
    GeoJumpRow,
    GeoJumpsInput,
    HistoryInput,
    InThenOutInput,
    InThenOutRow,
    NewEntitiesInput,
    NewEntityRow,
    PaymentRow,
    Row,
    ToolInput,
    VelocityInput,
    VelocityRow,
)

QUERIES_DIR = Path(__file__).resolve().parents[3] / "queries"
TRAILING_LIMIT = re.compile(r"\bLIMIT (\d+)\s*$")


def load_query(name: str) -> str:
    return (QUERIES_DIR / f"{name}.sql").read_text()


def query_limit(sql: str) -> int:
    match = TRAILING_LIMIT.search(sql)
    if match is None:
        raise ValueError("query must end with a fixed LIMIT")
    return int(match.group(1))


MAX_ERROR_CHARS = 300


def to_clickhouse_time(at: datetime) -> datetime:
    return at.astimezone(UTC).replace(tzinfo=None)


def iso_utc(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


def first_line(text: str) -> str:
    line = text.strip().splitlines()[0] if text.strip() else "no details"
    return line[:MAX_ERROR_CHARS]


class SqlTool:
    def __init__(
        self,
        name: str,
        description: str,
        input_model: type[ToolInput],
        row_model: type[Row],
        payment_id_columns: tuple[str, ...] = (),
    ) -> None:
        self.name = name
        self.description = description
        self.input_model = input_model
        self.row_model = row_model
        self.payment_id_columns = payment_id_columns
        self.sql = load_query(name)
        limit = query_limit(self.sql)
        self.max_rows = 1 if limit == 1 else limit - 1
        unknown = set(payment_id_columns) - set(row_model.model_fields)
        if unknown:
            raise ValueError(f"{name}: payment id columns {sorted(unknown)} are not in the row")

    def input_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    def parameters(self, scope: CaseScope, args: ToolInput) -> dict[str, object]:
        at = args.at or scope.at
        params: dict[str, object] = args.model_dump(exclude={"at"})
        params["client_id"] = scope.client_id
        params["at"] = to_clickhouse_time(at)
        return params

    def parse_rows(self, rows: Sequence[Mapping[str, Any]]) -> list[BaseModel]:
        return [self.row_model.model_validate(dict(row)) for row in rows]

    def run(self, runner: QueryRunner, scope: CaseScope, args: ToolInput) -> ToolData:
        try:
            raw = runner.rows(self.sql, self.parameters(scope, args))
        except ClickHouseError as err:
            raise ToolError(f"{self.name} failed: {first_line(str(err))}") from err
        try:
            rows = self.parse_rows(raw)
        except ValidationError as err:
            raise ToolError(
                f"{self.name} returned unexpected data: {err.error_count()} errors"
            ) from err
        kept = rows[: self.max_rows]
        dumped = [row.model_dump(mode="json") for row in kept]
        columns = list(self.row_model.model_fields)
        payment_ids = {
            getattr(row, column)
            for row in kept
            for column in self.payment_id_columns
            if getattr(row, column) is not None
        }
        return ToolData(
            arguments={"at": iso_utc(args.at or scope.at), **args.model_dump(exclude={"at"})},
            columns=columns,
            rows=[[row[column] for column in columns] for row in dumped],
            truncated=len(rows) > self.max_rows,
            payment_ids=frozenset(payment_ids),
        )


class BoundSqlTool:
    def __init__(self, tool: SqlTool, runner: QueryRunner) -> None:
        self._tool = tool
        self._runner = runner

    @property
    def name(self) -> str:
        return self._tool.name

    @property
    def description(self) -> str:
        return self._tool.description

    @property
    def input_model(self) -> type[BaseModel]:
        return self._tool.input_model

    def run(self, scope: CaseScope, args: BaseModel) -> ToolData:
        if not isinstance(args, ToolInput):
            raise ToolError(f"{self.name} got arguments of the wrong type")
        return self._tool.run(self._runner, scope, args)


CATALOG: tuple[SqlTool, ...] = (
    SqlTool(
        "client_history",
        "The client's payments in (at - days, at], newest first, all operations including "
        "incoming transfers. Use for the alert payment itself and the context around it.",
        HistoryInput,
        PaymentRow,
        payment_id_columns=("id",),
    ),
    SqlTool(
        "client_baseline",
        "The client's usual behaviour from daily aggregates over the `days` before the day of "
        "`at`: active days, payments per active day, average and max approved check in "
        "kopecks, distinct merchants and countries. Compare the alert amount with it.",
        BaselineInput,
        BaselineRow,
    ),
    SqlTool(
        "velocity",
        "Spending in the last `minutes` before `at`: payments, declined, sums in kopecks, "
        "distinct merchants and cards. Bursts with many declines point to card testing.",
        VelocityInput,
        VelocityRow,
    ),
    SqlTool(
        "new_entities",
        "Merchants, devices and countries first seen in the last `hours` before `at`, against "
        "`days` of history. A new device or country points to account takeover.",
        NewEntitiesInput,
        NewEntityRow,
    ),
    SqlTool(
        "geo_jumps",
        "Consecutive spending payments in different countries with the gap in minutes. "
        "Impossible travel points to account takeover or cash-out abroad.",
        GeoJumpsInput,
        GeoJumpRow,
        payment_id_columns=("payment_id",),
    ),
    SqlTool(
        "in_then_out",
        "Approved incoming transfers followed within `hours` by approved outgoing payments of "
        "at least 80% of the amount. The money mule pattern.",
        InThenOutInput,
        InThenOutRow,
        payment_id_columns=("in_payment_id",),
    ),
)
