from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from agent.evals.dataset import EVALS_DIR, EvalCase
from agent.evals.metrics import CaseScore, EvalReport, build_report, score_case
from agent.evals.recording import (
    CaseRecord,
    RecordedTool,
    RecordingProvider,
    RecordingTool,
    ReplayProvider,
    replay_tools,
)
from agent.llm.base import LLMProvider
from agent.loop import Budget, investigate
from agent.tools.base import Tool
from agent.tools.registry import Registry

RUNS_DIR = EVALS_DIR / "runs"


class NoQueries:
    def rows(self, sql: str, parameters: Any) -> list[dict[str, Any]]:
        raise AssertionError("eval tools are passed as extra tools")


class EvalRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    model: str
    started_at: datetime
    cases: list[EvalCase]
    records: list[CaseRecord]
    report: EvalReport


def run_case(
    eval_case: EvalCase,
    provider: LLMProvider,
    tools: Sequence[Tool],
    budget: Budget,
    max_calls: int,
) -> CaseRecord:
    log: list[RecordedTool] = []
    recording = RecordingProvider(provider)
    registry = Registry(
        NoQueries(),
        eval_case.case.scope(),
        tools=(),
        max_calls=max_calls,
        extra_tools=[RecordingTool(tool, log) for tool in tools],
    )
    investigation = investigate(eval_case.case, recording, registry, budget)
    return CaseRecord(
        case_id=eval_case.case.case_id,
        responses=recording.responses,
        tools=log,
        investigation=investigation,
    )


def run_eval(
    name: str,
    model: str,
    cases: Sequence[EvalCase],
    provider: LLMProvider,
    tools: Sequence[Tool],
    budget: Budget,
    max_calls: int,
    on_case: Callable[[EvalCase, CaseScore], None] = lambda case, score: None,
) -> EvalRun:
    started = datetime.now(UTC)
    records: list[CaseRecord] = []
    scores: list[CaseScore] = []
    for eval_case in cases:
        record = run_case(eval_case, provider, tools, budget, max_calls)
        score = score_case(eval_case, record.investigation)
        records.append(record)
        scores.append(score)
        on_case(eval_case, score)
    return EvalRun(
        name=name,
        model=model,
        started_at=started,
        cases=list(cases),
        records=records,
        report=build_report(model, scores),
    )


def replay_eval(
    run: EvalRun, templates: Sequence[Tool], budget: Budget, max_calls: int
) -> EvalReport:
    scores: list[CaseScore] = []
    for eval_case, record in zip(run.cases, run.records, strict=True):
        registry = Registry(
            NoQueries(),
            eval_case.case.scope(),
            tools=(),
            max_calls=max_calls,
            extra_tools=replay_tools(templates, record),
        )
        investigation = investigate(
            eval_case.case, ReplayProvider(record.responses), registry, budget
        )
        replayed = score_case(eval_case, investigation)
        recorded = score_case(eval_case, record.investigation)
        scores.append(
            replayed.model_copy(
                update={
                    "seconds": recorded.seconds,
                    "cost_nano_usd": recorded.cost_nano_usd,
                }
            )
        )
    return build_report(run.model, scores)


def save_run(run: EvalRun, directory: Path = RUNS_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run.name}.json"
    path.write_text(run.model_dump_json(indent=1), encoding="utf-8")
    return path


def load_run(path: Path) -> EvalRun:
    return EvalRun.model_validate_json(path.read_text(encoding="utf-8"))
