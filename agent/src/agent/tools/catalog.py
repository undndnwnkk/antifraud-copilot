import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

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


def to_clickhouse_time(at: datetime) -> datetime:
    return at.astimezone(UTC).replace(tzinfo=None)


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
