import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple
from uuid import UUID

import pytest
from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import DatabaseError

from agent.llm.base import ToolCall
from agent.tools.models import CaseScope
from agent.tools.registry import ClickHouseRunner, Registry

QUERIES_DIR = Path(__file__).resolve().parents[1] / "queries"
QUERY_NAMES = {
    "client_history",
    "client_baseline",
    "velocity",
    "new_entities",
    "geo_jumps",
    "in_then_out",
}
PARAM = re.compile(r"\{(\w+):([^{}]+)\}")
MAX_GRANULES_PER_PART = 2
LABELS_TABLE = "fraud_labels"
PRIMARY_KEY = re.compile(
    r"PrimaryKey[\s│]+Keys:[\s│]+(\w+)[\s\S]*?Parts: (\d+)/\d+[\s│]+Granules: (\d+)/\d+"
)


class FraudScenario(StrEnum):
    CARD_TESTING = "card_testing"
    ATO = "ato"
    MONEY_MULE = "money_mule"


class Episode(NamedTuple):
    case_id: UUID
    client_id: UUID
    payment_ids: frozenset[UUID]
    device_ids: frozenset[UUID]
    end: datetime
    size: int
    declined: int
    max_kopecks: int


BASELINE_FROM_PAYMENTS = """
SELECT
    uniqExact(toDate(ts)) AS active_days,
    count() AS payments_cnt,
    countIf(status = 'approved') AS approved_payments_cnt,
    countIf(status = 'declined') AS declined_payments_cnt,
    intDiv(
        sumIf(amount_kopecks, status = 'approved'), nullIf(countIf(status = 'approved'), 0)
    ) AS avg_check_kopecks,
    maxIf(amount_kopecks, status = 'approved') AS max_check_kopecks,
    uniqExact(merchant_id) AS merchants,
    uniqExact(country) AS countries
FROM payments
WHERE client_id = {client_id:UUID}
  AND toDate(ts) >= toDate({at:DateTime64(3, 'UTC')}) - {days:UInt16}
  AND toDate(ts) < toDate({at:DateTime64(3, 'UTC')})
  AND operation != 'transfer_in'
"""


def load_query(name: str) -> str:
    return (QUERIES_DIR / f"{name}.sql").read_text()


def run(agent: Client, name: str, **params: object) -> list[dict[str, Any]]:
    return list(agent.query(load_query(name), parameters=params).named_results())


@pytest.fixture
def episodes(owner: Client, truth_database: str) -> dict[FraudScenario, list[Episode]]:
    rows = owner.query(
        f"SELECT l.scenario, l.case_id, any(l.client_id), groupArray(p.id), "
        f"groupArray(p.device_id), max(p.ts), count(), countIf(p.status = 'declined'), "
        f"max(p.amount_kopecks) "
        f"FROM {truth_database}.{LABELS_TABLE} AS l "
        f"INNER JOIN payments AS p ON p.id = l.payment_id "
        f"GROUP BY l.scenario, l.case_id"
    ).result_rows
    by_scenario: dict[FraudScenario, list[Episode]] = {s: [] for s in FraudScenario}
    for scenario, case_id, client_id, ids, devices, end, size, declined, max_kopecks in rows:
        by_scenario[FraudScenario(scenario)].append(
            Episode(
                case_id=case_id,
                client_id=client_id,
                payment_ids=frozenset(ids),
                device_ids=frozenset(d for d in devices if d is not None),
                end=end,
                size=int(size),
                declined=int(declined),
                max_kopecks=int(max_kopecks),
            )
        )
    for scenario, found in by_scenario.items():
        assert found, f"no {scenario} episodes in fraud_labels: run make gen"
    return by_scenario


def test_catalog_has_every_query() -> None:
    assert {path.stem for path in QUERIES_DIR.glob("*.sql")} == QUERY_NAMES


@pytest.mark.parametrize("name", sorted(QUERY_NAMES))
def test_query_uses_only_server_side_parameters(name: str) -> None:
    sql = load_query(name)
    assert sql.count("{") == sql.count("}") == len(PARAM.findall(sql))
    assert "{client_id:UUID}" in sql
    assert re.search(r"\bLIMIT \d+\s*$", sql)
    assert "antifraud" not in sql
    assert ";" not in sql


integration = pytest.mark.integration


@integration
def test_scenarios_match_fraud_labels(owner: Client, truth_database: str) -> None:
    rows = owner.query(f"SELECT DISTINCT scenario FROM {truth_database}.{LABELS_TABLE}")
    labelled = {row[0] for row in rows.result_rows}
    assert labelled == {scenario.value for scenario in FraudScenario}, (
        "fraud_labels and FraudScenario differ: update FraudScenario in this test"
    )


@integration
def test_client_history_contains_every_episode(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in (e for found in episodes.values() for e in found):
        rows = run(agent, "client_history", client_id=episode.client_id, at=episode.end, days=1)
        assert episode.payment_ids <= {row["id"] for row in rows}, episode.case_id


@integration
def test_client_baseline_matches_payments_before_ato(
    agent: Client, owner: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in episodes[FraudScenario.ATO]:
        (row,) = run(agent, "client_baseline", client_id=episode.client_id, at=episode.end, days=30)
        (expected,) = owner.query(
            BASELINE_FROM_PAYMENTS,
            parameters={"client_id": episode.client_id, "at": episode.end, "days": 30},
        ).named_results()
        assert {key: row[key] for key in expected} == expected, episode.case_id
        usual = row["avg_check_kopecks"]
        assert usual is None or episode.max_kopecks > usual, episode.case_id


@integration
def test_velocity_catches_card_testing(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in episodes[FraudScenario.CARD_TESTING]:
        (row,) = run(agent, "velocity", client_id=episode.client_id, at=episode.end, minutes=30)
        assert row["payments_cnt"] >= episode.size, episode.case_id
        assert row["declined_cnt"] >= episode.declined, episode.case_id


@integration
def test_new_entities_show_ato_device(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in episodes[FraudScenario.ATO]:
        rows = run(
            agent, "new_entities", client_id=episode.client_id, at=episode.end, days=30, hours=24
        )
        new_devices = {row["entity"] for row in rows if row["kind"] == "device"}
        assert {str(d) for d in episode.device_ids} & new_devices, episode.case_id


@integration
def test_geo_jumps_catch_money_mule_cash_out_abroad(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in episodes[FraudScenario.MONEY_MULE]:
        rows = run(agent, "geo_jumps", client_id=episode.client_id, at=episode.end, days=2)
        assert {row["payment_id"] for row in rows} & episode.payment_ids, episode.case_id


@integration
def test_in_then_out_catches_money_mule(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in episodes[FraudScenario.MONEY_MULE]:
        rows = run(
            agent, "in_then_out", client_id=episode.client_id, at=episode.end, days=2, hours=24
        )
        assert {row["in_payment_id"] for row in rows} & episode.payment_ids, episode.case_id
        assert all(row["out_kopecks"] * 10 >= row["in_kopecks"] * 8 for row in rows)


@integration
@pytest.mark.parametrize("name", sorted(QUERY_NAMES))
def test_query_reads_few_granules_by_client(
    agent: Client, episodes: dict[FraudScenario, list[Episode]], name: str
) -> None:
    episode = episodes[FraudScenario.MONEY_MULE][0]
    params = {
        "client_id": episode.client_id,
        "at": episode.end,
        "days": 30,
        "hours": 24,
        "minutes": 30,
    }
    explain = agent.query(f"EXPLAIN indexes = 1 {load_query(name)}", parameters=params)
    plan = "\n".join(row[0] for row in explain.result_rows)
    reads = plan.split("ReadFromMergeTree (")[1:]
    assert reads, plan
    for read in reads:
        primary_key = PRIMARY_KEY.search(read)
        assert primary_key, read
        first_key, parts, granules = primary_key.groups()
        assert first_key == "client_id", read
        assert int(granules) <= MAX_GRANULES_PER_PART * int(parts), read


def registry_for(agent: Client, episode: Episode) -> Registry:
    scope = CaseScope(client_id=episode.client_id, at=episode.end.replace(tzinfo=UTC))
    return Registry(ClickHouseRunner(agent), scope)


def tool_call(name: str, **arguments: object) -> ToolCall:
    return ToolCall(id=f"call_{name}", name=name, arguments=arguments)


@integration
@pytest.mark.parametrize("name", sorted(QUERY_NAMES))
def test_registry_parses_every_tool_on_live_data(
    agent: Client, episodes: dict[FraudScenario, list[Episode]], name: str
) -> None:
    for scenario_episodes in episodes.values():
        for episode in scenario_episodes:
            outcome = registry_for(agent, episode).execute(tool_call(name, days=30))
            if name == "velocity":
                outcome = registry_for(agent, episode).execute(tool_call(name, minutes=60))
            assert not outcome.is_error, outcome.text
            assert outcome.result is not None


@integration
def test_registry_history_contains_the_episode(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for scenario_episodes in episodes.values():
        for episode in scenario_episodes:
            outcome = registry_for(agent, episode).execute(tool_call("client_history", days=7))
            assert outcome.result is not None, outcome.text
            assert episode.payment_ids & outcome.result.payment_ids, episode.case_id


@integration
def test_registry_velocity_catches_card_testing(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in episodes[FraudScenario.CARD_TESTING]:
        outcome = registry_for(agent, episode).execute(tool_call("velocity", minutes=30))
        assert outcome.result is not None, outcome.text
        (row,) = outcome.result.rows
        values = dict(zip(outcome.result.columns, row, strict=True))
        declined = values["declined_cnt"]
        assert isinstance(declined, int)
        assert declined >= episode.declined, episode.case_id


@integration
def test_registry_in_then_out_cites_money_mule_payments(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    for episode in episodes[FraudScenario.MONEY_MULE]:
        outcome = registry_for(agent, episode).execute(tool_call("in_then_out", days=2, hours=24))
        assert outcome.result is not None, outcome.text
        assert episode.payment_ids & outcome.result.payment_ids, episode.case_id


@integration
def test_agent_ro_runs_under_its_own_quota(agent: Client) -> None:
    rows = agent.query(
        "SELECT duration, max_queries, max_errors, max_result_rows, max_read_rows, "
        "max_execution_time FROM system.quota_usage WHERE quota_name = 'agent_quota' "
        "ORDER BY duration"
    ).result_rows
    assert [row[0] for row in rows] == [60, 3600]
    for row in rows:
        assert all(limit is not None and limit > 0 for limit in row[1:]), row


@integration
def test_agent_ro_cannot_write(agent: Client) -> None:
    with pytest.raises(DatabaseError, match="ACCESS_DENIED|READONLY"):
        agent.command("CREATE TABLE agent_scratch (x UInt8) ENGINE = Memory")
    with pytest.raises(DatabaseError, match="ACCESS_DENIED|READONLY"):
        agent.command("TRUNCATE TABLE payments")


@integration
def test_agent_ro_cannot_lift_its_limits(agent: Client) -> None:
    with pytest.raises(DatabaseError, match="READONLY|readonly"):
        agent.query("SELECT 1 SETTINGS max_execution_time = 3600")


@integration
def test_agent_ro_cannot_read_fraud_labels(agent: Client, truth_database: str) -> None:
    with pytest.raises(DatabaseError, match="ACCESS_DENIED|Not enough privileges"):
        agent.query(f"SELECT count() FROM {truth_database}.{LABELS_TABLE}")


@integration
def test_agent_client_runs_queries_concurrently(
    agent: Client, episodes: dict[FraudScenario, list[Episode]]
) -> None:
    episode = episodes[FraudScenario.MONEY_MULE][0]
    runner = ClickHouseRunner(agent)
    params = {"client_id": episode.client_id, "at": episode.end, "days": 30}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(runner.rows, load_query(name), params)
            for name in ("client_history", "client_baseline", "geo_jumps", "client_history")
        ]
        results = [future.result() for future in futures]
    assert results[0] == results[3]
