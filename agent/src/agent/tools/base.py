from collections.abc import Mapping
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agent.tools.models import CaseScope


class ToolError(Exception):
    pass


class QueryRunner(Protocol):
    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]: ...


class ToolData(BaseModel):
    model_config = ConfigDict(frozen=True)

    arguments: dict[str, JsonValue]
    columns: list[str]
    rows: list[list[JsonValue]]
    truncated: bool
    payment_ids: frozenset[UUID] = Field(default=frozenset())
    source: Literal["client_data", "knowledge"] = "client_data"


class Tool(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def input_model(self) -> type[BaseModel]: ...

    def run(self, scope: CaseScope, args: BaseModel) -> ToolData: ...
