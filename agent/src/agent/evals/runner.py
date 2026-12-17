from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from agent.evals.dataset import EVALS_DIR, EvalCase
from agent.evals.metrics import CaseScore, EvalReport, build_report, score_case
from agent.evals.recording import (
    CaseRecord,
    RecordedTool,
    RecordingProvider,
    RecordingTool,
    ReplayMismatchError,
    ReplayProvider,
    replay_tools,
)
from agent.llm.base import LLMProvider
from agent.loop import Budget, Investigation, investigate
from agent.observability.setup import Observability
from agent.tools.base import Tool
from agent.tools.registry import registry_for

RUNS_DIR = EVALS_DIR / "runs"


class EvalRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    model: str
    started_at: datetime
    max_steps: int
    max_seconds: float
    max_calls: int
    cases: list[EvalCase]
    records: list[CaseRecord]
    report: EvalReport


def run_case(
    eval_case: EvalCase,
    provider: LLMProvider,
    tools: Sequence[Tool],
    budget: Budget,
    max_calls: int,
    observability: Observability | None = None,
) -> CaseRecord:
    log: list[RecordedTool] = []
    recording = RecordingProvider(provider)
    recorded_tools: list[Tool] = [RecordingTool(tool, log) for tool in tools]

    def attempt(used_provider: LLMProvider, used_tools: list[Tool]) -> Investigation:
        registry = registry_for(eval_case.case.scope(), used_tools, max_calls)
        return investigate(eval_case.case, used_provider, registry, budget)

    investigation = (observability or Observability()).run(
        eval_case.case, recording, recorded_tools, attempt
    )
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
    on_case: Callable[[EvalCase, CaseRecord, CaseScore], None] = lambda case, record, score: None,
    observability: Observability | None = None,
    done: Sequence[CaseRecord] = (),
) -> EvalRun:
    started = datetime.now(UTC)
    finished = {record.case_id: record for record in done}
    records: list[CaseRecord] = []
    scores: list[CaseScore] = []
    for eval_case in cases:
        record = finished.get(eval_case.case.case_id)
        if record is None:
            record = run_case(eval_case, provider, tools, budget, max_calls, observability)
            score = score_case(eval_case, record.investigation)
            on_case(eval_case, record, score)
        else:
            score = score_case(eval_case, record.investigation)
        records.append(record)
        scores.append(score)
    return EvalRun(
        name=name,
        model=model,
        started_at=started,
        max_steps=budget.max_steps,
        max_seconds=budget.max_seconds,
        max_calls=max_calls,
        cases=list(cases),
        records=records,
        report=build_report(model, scores),
    )


def replay_eval(run: EvalRun, templates: Sequence[Tool]) -> EvalReport:
    budget = Budget(max_steps=run.max_steps, max_seconds=run.max_seconds)
    scores: list[CaseScore] = []
    for eval_case, record in zip(run.cases, run.records, strict=True):
        registry = registry_for(
            eval_case.case.scope(), replay_tools(templates, record), run.max_calls
        )
        try:
            investigation = investigate(
                eval_case.case, ReplayProvider(record.responses), registry, budget
            )
        except ReplayMismatchError as err:
            investigation = record.investigation.model_copy(
                update={"status": "failed", "dossier": None, "failure": f"replay: {err}"}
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


def partial_path(name: str, directory: Path = RUNS_DIR) -> Path:
    return directory / f"{name}.partial.jsonl"


def append_partial(name: str, record: CaseRecord, directory: Path = RUNS_DIR) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with partial_path(name, directory).open("a", encoding="utf-8") as out:
        out.write(record.model_dump_json() + "\n")


def load_partial(name: str, directory: Path = RUNS_DIR) -> list[CaseRecord]:
    path = partial_path(name, directory)
    if not path.exists():
        return []
    return [
        CaseRecord.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def save_run(run: EvalRun, directory: Path = RUNS_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run.name}.json"
    path.write_text(run.model_dump_json(indent=1), encoding="utf-8")
    return path


def load_run(path: Path) -> EvalRun:
    return EvalRun.model_validate_json(path.read_text(encoding="utf-8"))
