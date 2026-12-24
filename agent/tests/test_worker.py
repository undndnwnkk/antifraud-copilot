import json
import sqlite3
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from confluent_kafka import Message
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver

from agent.case import Case, Decision
from agent.case_api import CaseApiError, CaseRefusedError
from agent.dossier import Dossier
from agent.graph import build_graph
from agent.llm.base import LLMError, Response, StreamEvent, ToolSpec, Usage
from agent.llm.base import Message as LLMMessage
from agent.loop import EventSink, Investigation, investigate
from agent.store import FixtureCaseStore
from agent.tools.registry import Registry
from agent.worker import CaseEvent, Heartbeat, Outcome, SpentBudget, Worker

CASE_ID = UUID(int=1)
ALERT = {
    "alert_id": str(CASE_ID),
    "payment_id": str(UUID(int=2)),
    "client_id": str(UUID(int=3)),
    "ts": "2026-11-01T12:49:00Z",
    "rule": "burst",
}
DECISION = {
    "action": "reject",
    "analyst": "analyst",
    "comment": "client confirmed",
    "decided_at": "2026-11-02T09:00:00Z",
}
REQUESTED = CaseEvent(type="case.investigation_requested", case_id=CASE_ID, requested_by="analyst")
DECIDED = CaseEvent.model_validate(
    {"type": "case.decided", "case_id": str(CASE_ID), "decision": DECISION}
)


class FakeInvestigator:
    def __init__(self) -> None:
        self.runs = 0

    def __call__(self, case: Case, on_event: EventSink) -> Investigation:
        self.runs += 1
        return Investigation(
            case_id=case.case_id,
            status="completed",
            dossier=Dossier.model_validate(
                {
                    "recommendation": "likely_fraud",
                    "scenario": "card_testing",
                    "risk_score": 90,
                    "summary": "Burst of declines.",
                    "evidence": [{"ref": "E1", "claim": "5 declines in 10 minutes"}],
                }
            ),
            failure=None,
            model="claude-opus-5-5",
            steps=1,
            tool_calls=[],
            results=[],
            usage=Usage(),
            cost_nano_usd=80_000_000,
            elapsed_ms=1.0,
        )


class CaseApiLikeStore(FixtureCaseStore):
    failures = 0
    refuses_dossiers = False

    def decide(self, decision: Decision) -> None:
        super().record_decision(CASE_ID, decision)

    def record_decision(self, case_id: UUID, decision: Decision) -> None:
        stored = self.get_decision(case_id)
        if stored is None or stored.action != decision.action:
            raise CaseApiError("case-api holds a different decision")

    def save_investigation(self, investigation: Investigation) -> None:
        if self.failures > 0:
            self.failures -= 1
            raise CaseApiError("case-api restarting")
        if not investigation.model:
            raise CaseRefusedError("HTTP 400: model is required")
        if self.refuses_dossiers and investigation.dossier is not None:
            raise CaseRefusedError("HTTP 400: investigation cannot be stored")
        super().save_investigation(investigation)


class Setup:
    def __init__(self, tmp_path: Path, max_investigations: int = 5) -> None:
        alerts = tmp_path / "alerts.jsonl"
        alerts.write_text(json.dumps(ALERT) + "\n")
        self.store = CaseApiLikeStore(alerts, tmp_path / "state")
        self.investigator = FakeInvestigator()
        self.remembered: list[tuple[Case, Investigation | None, Decision]] = []
        checkpointer = InMemorySaver()

        def remember(case: Case, inv: Investigation | None, decision: Decision) -> None:
            self.remembered.append((case, inv, decision))

        graph = build_graph(self.store, self.investigator, checkpointer, remember)
        self.status = "queued"
        self.worker = Worker(
            self.store,
            graph,
            checkpointer,
            remember,
            lambda _: self.status,
            max_investigations,
            sleep=lambda _: None,
        )


def test_request_runs_the_investigation_and_decision_resumes_the_review(
    tmp_path: Path,
) -> None:
    s = Setup(tmp_path)
    assert s.worker.handle(REQUESTED) is Outcome.INVESTIGATED
    investigation = s.store.get_investigation(CASE_ID)
    assert investigation is not None and investigation.status == "completed"

    s.store.decide(Decision.model_validate(DECISION))
    assert s.worker.handle(DECIDED) is Outcome.REMEMBERED
    ((case, inv, remembered),) = s.remembered
    assert case.case_id == CASE_ID and inv is not None and remembered.analyst == "analyst"


def test_a_second_request_investigates_again(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.worker.handle(REQUESTED)
    assert s.worker.handle(REQUESTED) is Outcome.INVESTIGATED
    assert s.investigator.runs == 2
    s.store.decide(Decision.model_validate(DECISION))
    assert s.worker.handle(DECIDED) is Outcome.REMEMBERED
    assert len(s.remembered) == 1


@pytest.mark.parametrize("status", ["in_review", "approved", "rejected", "new"])
def test_only_queued_cases_are_investigated(tmp_path: Path, status: str) -> None:
    s = Setup(tmp_path)
    s.status = status
    assert s.worker.handle(REQUESTED) is Outcome.SKIPPED
    assert s.investigator.runs == 0


def flaky_setup(tmp_path: Path, failures: int) -> Setup:
    s = Setup(tmp_path)
    s.store.failures = failures
    return s


def test_failed_save_is_retried_without_a_new_llm_run(tmp_path: Path) -> None:
    s = flaky_setup(tmp_path, failures=2)
    assert s.worker.handle(REQUESTED) is Outcome.INVESTIGATED
    assert s.investigator.runs == 1
    assert s.store.get_investigation(CASE_ID) is not None


def test_save_that_keeps_failing_stops_the_run_without_rerunning_the_llm(
    tmp_path: Path,
) -> None:
    s = flaky_setup(tmp_path, failures=10)
    assert s.worker.handle_with_retries(REQUESTED) is Outcome.RETRY_LATER
    assert s.investigator.runs == 1


def test_decision_without_an_investigation_still_reaches_case_memory(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.store.decide(Decision.model_validate(DECISION))
    assert s.worker.handle(DECIDED) is Outcome.REMEMBERED
    ((_, inv, decision),) = s.remembered
    assert inv is None and decision.action == "reject"


def test_decision_only_in_the_event_is_not_remembered(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    assert s.worker.handle(DECIDED) is Outcome.SKIPPED
    assert s.remembered == []


def test_other_events_are_skipped(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    created = CaseEvent(type="case.created", case_id=CASE_ID)
    assert s.worker.handle(created) is Outcome.SKIPPED


class Message_:
    def __init__(self, value: bytes, offset: int) -> None:
        self._value = value
        self._offset = offset

    def error(self) -> None:
        return None

    def value(self) -> bytes:
        return self._value

    def offset(self) -> int:
        return self._offset


class Source:
    def __init__(self, events: list[bytes]) -> None:
        self._messages = [Message_(e, i) for i, e in enumerate(events)]
        self.committed: list[int] = []

    def poll(self, timeout: float) -> Any:
        return self._messages.pop(0) if self._messages else None

    def commit(self, message: Message) -> None:
        self.committed.append(message.offset() or 0)

    def close(self) -> None:
        pass

    def empty(self) -> bool:
        return not self._messages


def test_run_stops_when_the_budget_is_used_up_and_leaves_the_request(tmp_path: Path) -> None:
    s = Setup(tmp_path, max_investigations=1)
    other = REQUESTED.model_copy(update={"case_id": UUID(int=99)})
    source = Source(
        [b"not json", REQUESTED.model_dump_json().encode(), other.model_dump_json().encode()]
    )
    beats: list[int] = []
    outcome = s.worker.run(source, source.empty, lambda: beats.append(1))
    assert outcome is Outcome.OUT_OF_BUDGET
    assert source.committed == [0, 1]
    assert len(beats) >= 2
    assert s.worker.investigated == 1


def test_case_api_errors_are_retried_then_stop_the_run(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    calls = 0

    def broken(event: CaseEvent) -> Outcome:
        nonlocal calls
        calls += 1
        raise CaseApiError("case-api unreachable")

    s.worker.handle = broken  # type: ignore[method-assign]
    assert s.worker.handle_with_retries(REQUESTED) is Outcome.RETRY_LATER
    assert calls == 3


@pytest.mark.parametrize("raw", [b"{}", b'{"type": "case.decided"}'])
def test_case_event_needs_type_and_case(raw: bytes) -> None:
    with pytest.raises(ValueError):
        CaseEvent.model_validate_json(raw)


def test_spent_budget_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "data" / "spent"
    first = SpentBudget(path)
    assert first.spent() == 0
    first.add()
    first.add()
    assert SpentBudget(path).spent() == 2


def test_spending_is_counted_before_the_investigation_runs(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    spent: list[int] = []

    def explode(case: Case, on_event: EventSink) -> Investigation:
        raise SystemExit("killed mid-investigation")

    s.worker = Worker(
        s.store,
        build_graph(s.store, explode, InMemorySaver(), lambda *_: None),
        InMemorySaver(),
        lambda *_: None,
        lambda _: "queued",
        5,
        sleep=lambda _: None,
        on_spend=lambda: spent.append(1),
    )
    with pytest.raises(SystemExit):
        s.worker.handle(REQUESTED)
    assert spent == [1]


def test_heartbeat_beats_while_work_blocks(tmp_path: Path) -> None:
    path = tmp_path / "heartbeat"
    with Heartbeat(path, interval=0.01):
        time.sleep(0.05)
        first = path.stat().st_mtime_ns
        time.sleep(0.05)
        assert path.stat().st_mtime_ns > first


class LLMDown:
    def complete(self, system: str, messages: list[LLMMessage], tools: list[ToolSpec]) -> Response:
        raise LLMError("Anthropic request failed: overloaded")

    def stream(
        self, system: str, messages: list[LLMMessage], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        raise LLMError("Anthropic request failed: overloaded")


class NoRows:
    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        return []


def run_one(s: Setup, event: CaseEvent = REQUESTED) -> tuple[Outcome | None, list[int]]:
    source = Source([event.model_dump_json().encode()])
    return s.worker.run(source, source.empty), source.committed


def with_investigator(s: Setup, investigator: Any) -> Setup:
    checkpointer = InMemorySaver()
    s.worker = Worker(
        s.store,
        build_graph(s.store, investigator, checkpointer),
        checkpointer,
        lambda *_: None,
        lambda _: "queued",
        5,
        sleep=lambda _: None,
    )
    return s


@pytest.mark.parametrize("model", ["claude-opus-5-5", ""])
def test_an_llm_outage_is_shown_to_the_analyst_and_does_not_block_the_queue(
    tmp_path: Path, model: str
) -> None:
    def llm_down(case: Case, on_event: EventSink) -> Investigation:
        return investigate(case, LLMDown(), Registry(NoRows(), case.scope()), model=model)

    s = with_investigator(Setup(tmp_path), llm_down)
    assert run_one(s) == (None, [0])
    stored = s.store.get_investigation(CASE_ID)
    assert stored is not None and stored.status == "failed" and stored.model


def test_a_crash_in_the_investigation_is_a_failed_investigation(tmp_path: Path) -> None:
    def crash(case: Case, on_event: EventSink) -> Investigation:
        raise OverflowError("date value out of range")

    s = with_investigator(Setup(tmp_path), crash)
    assert run_one(s) == (None, [0])
    stored = s.store.get_investigation(CASE_ID)
    assert stored is not None
    assert (stored.status, stored.failure) == ("failed", "the agent crashed: OverflowError")


def test_a_dossier_case_api_refuses_becomes_a_failure_that_keeps_its_cost(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.store.refuses_dossiers = True
    assert run_one(s) == (None, [0])
    assert s.investigator.runs == 1
    stored = s.store.get_investigation(CASE_ID)
    assert stored is not None and stored.status == "failed" and stored.dossier is None
    assert "cannot be stored" in (stored.failure or "")
    assert (stored.model, stored.cost_nano_usd) == ("claude-opus-5-5", 80_000_000)


def test_a_paid_investigation_is_stored_after_a_restart_without_a_new_llm_run(
    tmp_path: Path,
) -> None:
    s = Setup(tmp_path)
    s.store.failures = 10
    spent: list[int] = []

    def one_run(max_investigations: int) -> Outcome:
        with sqlite3.connect(tmp_path / "checkpoints.sqlite", check_same_thread=False) as conn:
            saver = SqliteSaver(conn)
            worker = Worker(
                s.store,
                build_graph(s.store, s.investigator, saver),
                saver,
                lambda *_: None,
                lambda _: "queued",
                max_investigations,
                sleep=lambda _: None,
                on_spend=lambda: spent.append(1),
            )
            return worker.handle_with_retries(REQUESTED)

    assert one_run(1) is Outcome.RETRY_LATER
    s.store.failures = 0
    assert one_run(0) is Outcome.INVESTIGATED
    assert (s.investigator.runs, spent) == (1, [1])
    stored = s.store.get_investigation(CASE_ID)
    assert stored is not None and stored.status == "completed"


def test_no_budget_is_spent_while_clickhouse_is_down(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    spent: list[int] = []
    checkpointer = InMemorySaver()

    def down() -> None:
        raise ConnectionError("ClickHouse does not answer")

    s.worker = Worker(
        s.store,
        build_graph(s.store, s.investigator, checkpointer),
        checkpointer,
        lambda *_: None,
        lambda _: "queued",
        5,
        sleep=lambda _: None,
        on_spend=lambda: spent.append(1),
        check_data=down,
    )
    assert run_one(s) == (Outcome.RETRY_LATER, [])
    assert (s.investigator.runs, spent) == (0, [])


def test_an_unexpected_error_on_a_decision_does_not_block_the_queue(tmp_path: Path) -> None:
    s = Setup(tmp_path)

    def unreadable(case_id: UUID) -> Decision | None:
        raise ValueError("unreadable decision")

    s.store.get_decision = unreadable  # type: ignore[method-assign]
    assert run_one(s, DECIDED) == (None, [0])
