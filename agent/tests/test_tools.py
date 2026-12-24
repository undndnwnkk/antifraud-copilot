import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from clickhouse_connect.driver.exceptions import DatabaseError

from agent.llm.base import ToolCall
from agent.tools.catalog import CATALOG, query_limit
from agent.tools.models import CaseScope
from agent.tools.registry import Registry

CLIENT = UUID("8ea02346-092c-4801-698f-04f86747d24a")
ALERT_AT = datetime(2026, 11, 20, 3, 15, tzinfo=UTC)
SCOPE = CaseScope(client_id=CLIENT, at=ALERT_AT)


def payment(n: int) -> dict[str, Any]:
    return {
        "id": UUID(int=n),
        "ts": datetime(2026, 11, 20, 3, 0),
        "operation": "purchase",
        "status": "approved",
        "amount_kopecks": 150_000 + n,
        "currency": "RUB",
        "merchant_id": UUID(int=1000),
        "mcc": "5411",
        "country": "RU",
        "device_id": None,
        "card_id": UUID(int=2000),
        "counterparty_id": None,
    }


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
    def __init__(self, rows: list[dict[str, Any]] | Exception) -> None:
        self._rows = rows
        self.calls: list[tuple[str, dict[str, object]]] = []

    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        self.calls.append((sql, dict(parameters)))
        if isinstance(self._rows, Exception):
            raise self._rows
        return self._rows


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id=f"call_{name}", name=name, arguments=arguments)


def test_catalog_names_match_queries() -> None:
    assert [tool.name for tool in CATALOG] == [
        "client_history",
        "client_baseline",
        "velocity",
        "new_entities",
        "geo_jumps",
        "in_then_out",
    ]


@pytest.mark.parametrize("tool", CATALOG, ids=lambda tool: tool.name)
def test_list_queries_fetch_one_row_more_than_they_return(tool: Any) -> None:
    limit = query_limit(tool.sql)
    assert limit == 1 or limit == tool.max_rows + 1


@pytest.mark.parametrize("tool", CATALOG, ids=lambda tool: tool.name)
def test_input_schema_hides_client_id_and_forbids_extra(tool: Any) -> None:
    schema = tool.input_schema()
    assert "client_id" not in schema["properties"]
    assert schema["additionalProperties"] is False
    assert "at" in schema["properties"]


def test_specs_describe_every_tool() -> None:
    specs = Registry(FakeRunner([]), SCOPE).specs()
    assert [spec.name for spec in specs] == [tool.name for tool in CATALOG]
    assert all(spec.description for spec in specs)


def test_client_id_and_at_come_from_the_case() -> None:
    runner = FakeRunner([VELOCITY_ROW])
    outcome = Registry(runner, SCOPE).execute(call("velocity", minutes=15))
    assert not outcome.is_error
    (_, params) = runner.calls[0]
    assert params == {"client_id": CLIENT, "at": datetime(2026, 11, 20, 3, 15), "minutes": 15}


def test_model_cannot_pass_client_id() -> None:
    runner = FakeRunner([VELOCITY_ROW])
    outcome = Registry(runner, SCOPE).execute(call("velocity", client_id=str(UUID(int=7))))
    assert outcome.is_error
    assert "client_id: Extra inputs are not permitted" in outcome.text
    assert runner.calls == []


def test_at_after_the_alert_is_rejected() -> None:
    runner = FakeRunner([VELOCITY_ROW])
    outcome = Registry(runner, SCOPE).execute(call("velocity", at="2026-11-21T00:00:00Z"))
    assert outcome.is_error
    assert "must not be later than the alert time" in outcome.text
    assert runner.calls == []


def test_a_moment_utc_cannot_express_is_rejected() -> None:
    runner = FakeRunner([VELOCITY_ROW])
    outcome = Registry(runner, SCOPE).execute(call("velocity", at="0001-01-01T00:00:00+14:00"))
    assert outcome.is_error
    assert "must not be earlier than 1970" in outcome.text
    assert runner.calls == []


def test_earlier_at_is_passed_in_utc() -> None:
    runner = FakeRunner([VELOCITY_ROW])
    Registry(runner, SCOPE).execute(call("velocity", at="2026-11-20T05:00:00+03:00"))
    assert runner.calls[0][1]["at"] == datetime(2026, 11, 20, 2, 0)


def test_validation_error_is_text_for_the_model() -> None:
    outcome = Registry(FakeRunner([]), SCOPE).execute(call("velocity", minutes=5000))
    assert outcome.is_error
    assert outcome.result is None
    assert outcome.text.startswith("invalid arguments for velocity: minutes:")
    assert "less than or equal to 1440" in outcome.text


def test_new_entities_window_must_fit_history() -> None:
    outcome = Registry(FakeRunner([]), SCOPE).execute(call("new_entities", days=1, hours=48))
    assert outcome.is_error
    assert "hours must be shorter than days * 24" in outcome.text


def test_unknown_tool() -> None:
    outcome = Registry(FakeRunner([]), SCOPE).execute(call("drop_table"))
    assert outcome.is_error
    assert "unknown tool 'drop_table'" in outcome.text
    assert "velocity" in outcome.text


def test_clickhouse_error_is_text_for_the_model() -> None:
    error = DatabaseError("Code: 201. DB::Exception: Quota exceeded\nstack trace")
    outcome = Registry(FakeRunner(error), SCOPE).execute(call("velocity"))
    assert outcome.is_error
    assert outcome.text == "velocity failed: Code: 201. DB::Exception: Quota exceeded"


def test_unexpected_row_shape_is_reported() -> None:
    outcome = Registry(FakeRunner([{"payments_cnt": "seven"}]), SCOPE).execute(call("velocity"))
    assert outcome.is_error
    assert "returned unexpected data" in outcome.text


def test_result_is_compact_json_with_ref() -> None:
    registry = Registry(FakeRunner([VELOCITY_ROW]), SCOPE)
    outcome = registry.execute(call("velocity"))
    body = json.loads(outcome.text)
    assert body["ref"] == "E1"
    assert body["arguments"] == {"at": "2026-11-20T03:15:00Z", "minutes": 30}
    assert body["truncated"] is False
    assert body["columns"][:2] == ["payments_cnt", "declined_cnt"]
    assert body["rows"] == [
        [7, 5, 12300, 2100, 3, 1, "2026-11-20T03:01:00Z", "2026-11-20T03:15:00Z"]
    ]
    assert registry.results["E1"] == outcome.result


def test_empty_velocity_window_has_no_timestamps() -> None:
    empty = {**VELOCITY_ROW, "payments_cnt": 0, "first_ts": datetime(1970, 1, 1)}
    empty["last_ts"] = datetime(1970, 1, 1)
    outcome = Registry(FakeRunner([empty]), SCOPE).execute(call("velocity"))
    assert json.loads(outcome.text)["rows"][0][-2:] == [None, None]


def test_history_is_truncated_past_max_rows() -> None:
    tool = next(tool for tool in CATALOG if tool.name == "client_history")
    rows = [payment(n) for n in range(tool.max_rows + 1)]
    outcome = Registry(FakeRunner(rows), SCOPE).execute(call("client_history", days=30))
    assert outcome.result is not None
    assert outcome.result.truncated is True
    assert len(outcome.result.rows) == tool.max_rows
    assert UUID(int=tool.max_rows) not in outcome.result.payment_ids
    assert UUID(int=0) in outcome.result.payment_ids


def test_full_page_is_not_truncated() -> None:
    outcome = Registry(FakeRunner([payment(1), payment(2)]), SCOPE).execute(call("client_history"))
    assert outcome.result is not None
    assert outcome.result.truncated is False
    assert outcome.result.payment_ids == {UUID(int=1), UUID(int=2)}


def test_refs_count_only_successful_results() -> None:
    registry = Registry(FakeRunner([VELOCITY_ROW]), SCOPE)
    registry.execute(call("velocity", minutes=0))
    registry.execute(call("velocity"))
    assert list(registry.results) == ["E1"]


def test_call_budget_is_enforced() -> None:
    runner = FakeRunner([VELOCITY_ROW])
    registry = Registry(runner, SCOPE, max_calls=2)
    outcomes = [registry.execute(call("velocity")) for _ in range(3)]
    assert [outcome.is_error for outcome in outcomes] == [False, False, True]
    assert "budget of 2 tool calls is used up" in outcomes[2].text
    assert len(runner.calls) == 2


def test_tool_names_must_be_unique() -> None:
    with pytest.raises(ValueError, match="two tools are named 'velocity'"):
        Registry(FakeRunner([]), SCOPE, tools=[*CATALOG, CATALOG[2]])
