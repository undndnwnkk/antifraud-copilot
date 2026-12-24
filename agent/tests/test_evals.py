import argparse
import io
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from agent.case import AlertRule, Case
from agent.evals.commands import cmd_eval_compare
from agent.evals.dataset import EvalCase, LabelledPayment, build_eval_set
from agent.evals.metrics import build_report, score_case
from agent.evals.recording import CaseRecord, ReplayProvider
from agent.evals.runner import EvalRun, replay_eval, run_eval, save_run
from agent.llm.base import (
    Completed,
    LLMError,
    Message,
    Response,
    StreamEvent,
    ToolCall,
    ToolSpec,
    Usage,
)
from agent.loop import Budget
from agent.prompts import SUBMIT_DOSSIER
from agent.tools.catalog import CATALOG, BoundSqlTool

T0 = datetime(2026, 11, 7, 3, 0, tzinfo=UTC)


def case(n: int, client: int, payment: int, minutes: int = 0) -> Case:
    return Case(
        case_id=UUID(int=n),
        client_id=UUID(int=client),
        payment_id=UUID(int=payment),
        alert_ts=T0 + timedelta(minutes=minutes),
        rule=AlertRule.BURST,
    )


def label(payment: int, episode: int, client: int, minutes: int, scenario: str) -> LabelledPayment:
    return LabelledPayment(
        payment_id=UUID(int=payment),
        scenario=scenario,
        episode_id=UUID(int=episode),
        client_id=UUID(int=client),
        ts=T0 + timedelta(minutes=minutes),
    )


def test_eval_set_takes_the_latest_alert_of_an_episode_and_clean_clients() -> None:
    labels = [
        label(101, 1, 11, 0, "card_testing"),
        label(102, 1, 11, 5, "card_testing"),
        label(103, 1, 11, 30, "card_testing"),
    ]
    cases = [
        case(1, 11, 101, 0),
        case(2, 11, 102, 5),
        case(3, 11, 999, 6),
        case(4, 20, 500),
        case(5, 21, 501),
    ]
    selected = build_eval_set(cases, labels, per_scenario=2, legit=5, seed=1)
    fraud = [c for c in selected if c.label == "fraud"]
    legit = [c for c in selected if c.label == "legit"]

    assert [c.case.case_id for c in fraud] == [UUID(int=2)]
    assert fraud[0].visible_episode_payments == [UUID(int=101), UUID(int=102)]
    assert fraud[0].scenario == "card_testing"
    assert {c.case.client_id for c in legit} == {UUID(int=20), UUID(int=21)}


def test_eval_set_is_reproducible() -> None:
    cases = [case(n, 100 + n, 1000 + n) for n in range(30)]
    one = build_eval_set(cases, [], per_scenario=2, legit=5, seed=3)
    two = build_eval_set(cases, [], per_scenario=2, legit=5, seed=3)
    assert one == two
    assert len(one) == 5


FRAUD_CASE = EvalCase(
    case=case(1, 11, 101),
    label="fraud",
    scenario="card_testing",
    episode_id=UUID(int=1),
    visible_episode_payments=[UUID(int=101), UUID(int=102)],
)
LEGIT_CASE = EvalCase(
    case=case(2, 20, 500),
    label="legit",
    scenario=None,
    episode_id=None,
    visible_episode_payments=[],
)
VELOCITY_ROW = {
    "payments_cnt": 7,
    "declined_cnt": 5,
    "sum_kopecks": 12_300,
    "approved_kopecks": 2_100,
    "merchants": 3,
    "cards": 1,
    "first_ts": datetime(2026, 11, 7, 2, 54),
    "last_ts": datetime(2026, 11, 7, 3, 0),
}


def dossier(recommendation: str, scenario: str, risk: int, cited: list[int]) -> dict[str, Any]:
    return {
        "recommendation": recommendation,
        "scenario": scenario,
        "risk_score": risk,
        "summary": "summary",
        "evidence": [
            {
                "ref": "E1",
                "claim": "velocity",
                "payment_ids": [str(UUID(int=n)) for n in cited],
            }
        ],
    }


class Runner:
    def __init__(self) -> None:
        self.calls = 0

    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        self.calls += 1
        return [VELOCITY_ROW]


class Scripted:
    def __init__(self, dossiers: list[dict[str, Any]]) -> None:
        self._dossiers = dossiers
        self._turn = 0

    def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
        raise AssertionError

    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> Iterator[StreamEvent]:
        self._turn += 1
        if self._turn % 2 == 1:
            call = ToolCall(id=f"v{self._turn}", name="velocity", arguments={})
        else:
            body = self._dossiers.pop(0)
            call = ToolCall(id=f"s{self._turn}", name=SUBMIT_DOSSIER, arguments=body)
        yield Completed(
            response=Response(
                stop_reason="tool_use",
                tool_calls=[call],
                model="claude-opus-5-5",
                usage=Usage(input_tokens=100, output_tokens=10),
            )
        )


def run(dossiers: list[dict[str, Any]], runner: Runner) -> EvalRun:
    tools = [BoundSqlTool(tool, runner) for tool in CATALOG]
    return run_eval(
        "test",
        "claude-opus-5-5",
        [FRAUD_CASE, LEGIT_CASE],
        Scripted(dossiers),
        tools,
        Budget(),
        max_calls=10,
    )


def test_run_scores_and_records_each_case() -> None:
    runner = Runner()
    result = run(
        [
            dossier("likely_fraud", "card_testing", 90, [101, 101]),
            dossier("needs_review", "none", 40, []),
        ],
        runner,
    )
    fraud, legit = result.report.scores
    assert (fraud.strict_ok, fraud.scenario_ok, fraud.evidence_recall) == (True, True, 0.5)
    assert (legit.strict_ok, legit.lenient_ok) == (False, True)
    assert result.report.strict_accuracy == 0.5
    assert result.report.lenient_accuracy == 1.0
    assert result.report.fraud_caught == 1.0
    assert result.report.legit_cleared == 0.0
    assert result.report.total_input_tokens == 400
    assert result.report.total_cost_nano_usd == 4 * (100 * 4_000 + 10 * 20_000)
    assert runner.calls == 2
    assert [len(r.responses) for r in result.records] == [2, 2]
    assert [len(r.tools) for r in result.records] == [1, 1]


def test_replay_reproduces_the_run_without_services() -> None:
    result = run(
        [
            dossier("likely_fraud", "card_testing", 90, [101]),
            dossier("likely_legit", "none", 10, []),
        ],
        Runner(),
    )
    templates = [BoundSqlTool(tool, Runner()) for tool in CATALOG]
    replayed = replay_eval(result, templates).report
    assert [s.recommendation for s in replayed.scores] == ["likely_fraud", "likely_legit"]
    assert replayed.strict_accuracy == result.report.strict_accuracy


def test_failed_investigation_scores_as_wrong() -> None:
    record = run([dossier("likely_fraud", "card_testing", 90, [])] * 2, Runner()).records[0]
    failed = record.investigation.model_copy(
        update={"status": "failed", "dossier": None, "failure": "refused"}
    )
    score = score_case(FRAUD_CASE, failed)
    assert (score.strict_ok, score.lenient_ok, score.scenario_ok) == (False, False, False)
    assert score.evidence_recall == 0.0


def test_report_needs_scores() -> None:
    with pytest.raises(ValueError, match="no scored cases"):
        build_report("m", [])


def test_replay_provider_runs_out() -> None:
    provider = ReplayProvider([])
    with pytest.raises(LLMError, match="no more model responses"):
        provider.complete("", [], [])


def test_records_round_trip_through_json() -> None:
    result = run([dossier("likely_fraud", "card_testing", 90, [])] * 2, Runner())
    restored = EvalRun.model_validate_json(result.model_dump_json())
    assert restored.report == result.report
    assert isinstance(restored.records[0], CaseRecord)
    assert restored.records[0].tools[0].data == result.records[0].tools[0].data


def test_replay_detects_changed_tool_arguments() -> None:
    result = run(
        [
            dossier("likely_fraud", "card_testing", 90, [101]),
            dossier("likely_legit", "none", 10, []),
        ],
        Runner(),
    )
    first = result.records[0]
    altered = first.tools[0].model_copy(update={"arguments": {"at": None, "minutes": 999}})
    tampered = result.model_copy(
        update={"records": [first.model_copy(update={"tools": [altered]}), *result.records[1:]]}
    )
    templates = [BoundSqlTool(tool, Runner()) for tool in CATALOG]
    replayed = replay_eval(tampered, templates).report
    assert replayed.scores[0].status == "failed"
    assert replayed.scores[1].status == "completed"


def test_finished_cases_are_not_run_again() -> None:
    first = run(
        [
            dossier("likely_fraud", "card_testing", 90, [101]),
            dossier("likely_legit", "none", 10, []),
        ],
        Runner(),
    )
    runner = Runner()
    tools = [BoundSqlTool(tool, runner) for tool in CATALOG]
    seen: list[UUID] = []
    resumed = run_eval(
        "test",
        "claude-opus-5-5",
        [FRAUD_CASE, LEGIT_CASE],
        Scripted([dossier("likely_legit", "none", 10, [])]),
        tools,
        Budget(),
        max_calls=10,
        on_case=lambda case, record, score: seen.append(case.case.case_id),
        done=first.records[:1],
    )
    assert seen == [LEGIT_CASE.case.case_id]
    assert runner.calls == 1
    assert resumed.report.strict_accuracy == 1.0


def test_an_empty_half_has_no_score() -> None:
    result = run(
        [
            dossier("likely_fraud", "card_testing", 90, [101]),
            dossier("likely_legit", "none", 10, []),
        ],
        Runner(),
    )
    only_fraud = build_report("m", result.report.scores[:1])
    assert only_fraud.fraud_caught == 1.0
    assert only_fraud.legit_cleared is None


def test_compare_titles_columns_by_run_name(tmp_path: Path) -> None:
    first = run(
        [
            dossier("likely_fraud", "card_testing", 90, [101]),
            dossier("likely_legit", "none", 10, []),
        ],
        Runner(),
    )
    second = first.model_copy(update={"name": "test-nothink"})
    paths = [save_run(first, tmp_path), save_run(second, tmp_path)]
    out = io.StringIO()

    code = cmd_eval_compare(argparse.Namespace(runs=paths), out)

    lines = out.getvalue().splitlines()
    assert code == 0
    assert lines[0] == "| metric | test | test-nothink |"
    assert "| strict accuracy | 1.00 | 1.00 |" in lines
    assert lines[-1] == "| cost | $0.0024 | $0.0024 |"
