import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from agent.case import Case, Decision
from agent.dossier import Dossier
from agent.graph import HUMAN_REVIEW, build_graph, thread_config
from agent.llm.base import Usage
from agent.loop import EventSink, Investigation, StepStarted
from agent.store import FixtureCaseStore

CASE_ID = UUID(int=1)
ALERT = {
    "alert_id": str(CASE_ID),
    "payment_id": str(UUID(int=2)),
    "client_id": str(UUID(int=3)),
    "ts": "2026-11-01T12:49:00Z",
    "rule": "burst",
}
DOSSIER = Dossier.model_validate(
    {
        "recommendation": "likely_fraud",
        "scenario": "card_testing",
        "risk_score": 90,
        "summary": "Burst of declines.",
        "evidence": [{"ref": "E1", "claim": "5 declines in 10 minutes"}],
    }
)
DECISION = {
    "action": "reject",
    "analyst": "analyst-1",
    "decided_at": "2026-11-02T09:00:00Z",
}


@pytest.fixture
def store(tmp_path: Path) -> FixtureCaseStore:
    alerts = tmp_path / "alerts.jsonl"
    alerts.write_text(json.dumps(ALERT) + "\n")
    return FixtureCaseStore(alerts, tmp_path / "state")


class FakeInvestigator:
    def __init__(self) -> None:
        self.runs = 0

    def __call__(self, case: Case, on_event: EventSink) -> Investigation:
        self.runs += 1
        on_event(StepStarted(step=1))
        return Investigation(
            case_id=case.case_id,
            status="completed",
            dossier=DOSSIER,
            failure=None,
            model="claude-opus-5-5",
            steps=1,
            tool_calls=[],
            results=[],
            usage=Usage(),
            cost_nano_usd=0,
            elapsed_ms=1.0,
        )


def start(graph: Any) -> list[tuple[str, Any]]:
    return list(
        graph.stream(
            {"case_id": str(CASE_ID)},
            thread_config(CASE_ID),
            stream_mode=["custom", "updates"],
        )
    )


def test_graph_stops_for_the_analyst(store: FixtureCaseStore) -> None:
    investigator = FakeInvestigator()
    graph = build_graph(store, investigator, InMemorySaver())
    chunks = start(graph)

    assert ("custom", {"kind": "step", "step": 1}) in chunks
    state = graph.get_state(thread_config(CASE_ID))
    assert state.next == (HUMAN_REVIEW,)
    (pending,) = state.interrupts
    assert pending.value["dossier"]["recommendation"] == "likely_fraud"
    assert pending.value["error"] is None
    assert store.get_investigation(CASE_ID) is not None
    assert store.get_decision(CASE_ID) is None


def test_decision_comes_only_from_resume(store: FixtureCaseStore) -> None:
    investigator = FakeInvestigator()
    graph = build_graph(store, investigator, InMemorySaver())
    start(graph)
    graph.invoke(Command(resume=DECISION), thread_config(CASE_ID))

    assert graph.get_state(thread_config(CASE_ID)).next == ()
    assert store.get_decision(CASE_ID) == Decision(
        action="reject", analyst="analyst-1", decided_at=datetime(2026, 11, 2, 9, tzinfo=UTC)
    )
    assert investigator.runs == 1


def test_invalid_decision_asks_again(store: FixtureCaseStore) -> None:
    graph = build_graph(store, FakeInvestigator(), InMemorySaver())
    start(graph)
    graph.invoke(Command(resume={"action": "block"}), thread_config(CASE_ID))

    state = graph.get_state(thread_config(CASE_ID))
    assert state.next == (HUMAN_REVIEW,)
    (pending,) = state.interrupts
    assert "invalid decision: action:" in pending.value["error"]
    assert store.get_decision(CASE_ID) is None

    graph.invoke(Command(resume=DECISION), thread_config(CASE_ID))
    assert store.get_decision(CASE_ID) is not None


def test_paused_review_survives_a_restart(store: FixtureCaseStore, tmp_path: Path) -> None:
    investigator = FakeInvestigator()
    path = tmp_path / "checkpoints.sqlite"
    with sqlite3.connect(path, check_same_thread=False) as conn:
        start(build_graph(store, investigator, SqliteSaver(conn)))

    with sqlite3.connect(path, check_same_thread=False) as conn:
        graph = build_graph(store, investigator, SqliteSaver(conn))
        assert graph.get_state(thread_config(CASE_ID)).next == (HUMAN_REVIEW,)
        graph.invoke(Command(resume=DECISION), thread_config(CASE_ID))

    assert investigator.runs == 1
    assert store.get_decision(CASE_ID) is not None


def test_decided_case_goes_to_case_memory(store: FixtureCaseStore) -> None:
    remembered: list[tuple[Case, Investigation | None, Decision]] = []

    def remember(case: Case, investigation: Investigation | None, decision: Decision) -> None:
        remembered.append((case, investigation, decision))

    graph = build_graph(store, FakeInvestigator(), InMemorySaver(), remember)
    start(graph)
    assert remembered == []
    graph.invoke(Command(resume=DECISION), thread_config(CASE_ID))

    ((case, investigation, decision),) = remembered
    assert case.case_id == CASE_ID
    assert investigation is not None and investigation.dossier == DOSSIER
    assert decision.action == "reject"


def test_case_memory_failure_keeps_the_decision(store: FixtureCaseStore) -> None:
    def remember(case: Case, investigation: Investigation | None, decision: Decision) -> None:
        raise RuntimeError("ollama is down")

    graph = build_graph(store, FakeInvestigator(), InMemorySaver(), remember)
    start(graph)
    graph.invoke(Command(resume=DECISION), thread_config(CASE_ID))

    assert graph.get_state(thread_config(CASE_ID)).next == ()
    assert store.get_decision(CASE_ID) is not None
