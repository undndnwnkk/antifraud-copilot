import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from uuid import UUID

import pytest
from clickhouse_connect.driver.client import Client
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from agent.app import make_investigator
from agent.case import AlertRule
from agent.config import Settings
from agent.dossier import Recommendation
from agent.graph import HUMAN_REVIEW, build_graph, thread_config
from agent.llm.factory import make_provider
from agent.store import FixtureCaseStore

pytestmark = pytest.mark.llm


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings().model_copy(update={"case_state_dir": tmp_path / "cases"})


@pytest.fixture
def burst_case_id(owner: Client, truth_database: str, settings: Settings) -> UUID:
    store = FixtureCaseStore(settings.case_alerts_path, settings.case_state_dir)
    fraud = {
        row[0]
        for row in owner.query(
            f"SELECT payment_id FROM {truth_database}.fraud_labels WHERE scenario = 'card_testing'"
        ).result_rows
    }
    cases = [case for case in store.list_cases(10_000, AlertRule.BURST) if case.payment_id in fraud]
    assert cases, "no burst alert on a card testing payment: run make gen"
    return cases[-1].case_id


@pytest.fixture
def checkpointer(tmp_path: Path) -> Iterator[SqliteSaver]:
    with closing(sqlite3.connect(tmp_path / "checkpoints.sqlite", check_same_thread=False)) as conn:
        yield SqliteSaver(conn)


def test_card_testing_burst_end_to_end(
    agent: Client, settings: Settings, burst_case_id: UUID, checkpointer: SqliteSaver
) -> None:
    store = FixtureCaseStore(settings.case_alerts_path, settings.case_state_dir)
    investigator = make_investigator(settings, agent, make_provider(settings))
    graph = build_graph(store, investigator, checkpointer)
    config = thread_config(burst_case_id)

    graph.invoke({"case_id": str(burst_case_id)}, config)

    assert graph.get_state(config).next == (HUMAN_REVIEW,)
    investigation = store.get_investigation(burst_case_id)
    assert investigation is not None
    assert investigation.status == "completed", investigation.failure
    assert investigation.dossier is not None
    assert investigation.dossier.recommendation is not Recommendation.LIKELY_LEGIT
    assert {call.name for call in investigation.tool_calls} & {"velocity", "client_history"}
    assert store.get_decision(burst_case_id) is None

    graph.invoke(
        Command(
            resume={"action": "reject", "analyst": "test", "decided_at": "2026-12-17T12:00:00Z"}
        ),
        config,
    )
    assert store.get_decision(burst_case_id) is not None
