import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from agent.case import AlertRule, Decision
from agent.llm.base import Usage
from agent.loop import Investigation
from agent.store import CaseAlreadyDecidedError, CaseNotFoundError, FixtureCaseStore

ALERTS = [
    {
        "alert_id": str(UUID(int=n)),
        "payment_id": str(UUID(int=100 + n)),
        "client_id": str(UUID(int=200 + n)),
        "ts": "2026-11-01T12:49:00Z",
        "rule": rule,
    }
    for n, rule in enumerate(["amount_spike", "burst", "burst", "new_device_at_night"], start=1)
]
DECISION = Decision(
    action="reject",
    analyst="analyst-1",
    comment="client confirmed the card was stolen",
    decided_at=datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
)


@pytest.fixture
def store(tmp_path: Path) -> FixtureCaseStore:
    alerts = tmp_path / "alerts.jsonl"
    alerts.write_text("\n".join(json.dumps(alert) for alert in ALERTS) + "\n\n")
    return FixtureCaseStore(alerts, tmp_path / "state")


def investigation(case_id: UUID) -> Investigation:
    return Investigation(
        case_id=case_id,
        status="failed",
        dossier=None,
        failure="the model refused to continue",
        model="claude-opus-5-5",
        steps=1,
        tool_calls=[],
        results=[],
        usage=Usage(input_tokens=10),
        cost_nano_usd=40_000,
        elapsed_ms=1200.0,
    )


def test_alert_becomes_case(store: FixtureCaseStore) -> None:
    case = store.get_case(UUID(int=1))
    assert case.client_id == UUID(int=201)
    assert case.payment_id == UUID(int=101)
    assert case.alert_ts == datetime(2026, 11, 1, 12, 49, tzinfo=UTC)
    assert case.rule is AlertRule.AMOUNT_SPIKE
    assert case.scope().client_id == case.client_id


def test_unknown_case(store: FixtureCaseStore) -> None:
    with pytest.raises(CaseNotFoundError):
        store.get_case(UUID(int=99))


def test_list_cases_by_rule_and_limit(store: FixtureCaseStore) -> None:
    assert [c.case_id for c in store.list_cases(2)] == [UUID(int=1), UUID(int=2)]
    assert [c.case_id for c in store.list_cases(10, AlertRule.BURST)] == [UUID(int=2), UUID(int=3)]


def test_investigation_is_stored(store: FixtureCaseStore) -> None:
    assert store.get_investigation(UUID(int=1)) is None
    store.save_investigation(investigation(UUID(int=1)))
    assert store.get_investigation(UUID(int=1)) == investigation(UUID(int=1))


def test_investigation_for_unknown_case_is_refused(store: FixtureCaseStore) -> None:
    with pytest.raises(CaseNotFoundError):
        store.save_investigation(investigation(UUID(int=99)))


def test_decision_is_recorded_once(store: FixtureCaseStore) -> None:
    store.record_decision(UUID(int=2), DECISION)
    assert store.get_decision(UUID(int=2)) == DECISION
    with pytest.raises(CaseAlreadyDecidedError):
        store.record_decision(UUID(int=2), DECISION.model_copy(update={"action": "approve"}))
    assert store.get_decision(UUID(int=2)) == DECISION


def test_decision_file_is_created_exclusively(store: FixtureCaseStore, tmp_path: Path) -> None:
    decision = tmp_path / "state" / str(UUID(int=3)) / "decision.json"
    decision.parent.mkdir(parents=True)
    decision.write_text(DECISION.model_dump_json())
    with pytest.raises(CaseAlreadyDecidedError):
        store.record_decision(UUID(int=3), DECISION.model_copy(update={"action": "approve"}))
    assert store.get_decision(UUID(int=3)) == DECISION
