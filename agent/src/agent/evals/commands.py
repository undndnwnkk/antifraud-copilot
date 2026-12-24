import argparse
import re
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO
from uuid import UUID

import clickhouse_connect
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent.app import Knowledge, connect_clickhouse
from agent.config import REPO_ROOT, Settings
from agent.evals.dataset import (
    CASES_PATH,
    EvalCase,
    all_cases,
    build_eval_set,
    load_eval_set,
    load_labels,
    write_eval_set,
)
from agent.evals.metrics import CaseScore, EvalReport
from agent.evals.recording import CaseRecord
from agent.evals.runner import (
    append_partial,
    load_partial,
    load_run,
    partial_path,
    replay_eval,
    run_eval,
    save_run,
)
from agent.llm.factory import make_provider
from agent.loop import Budget
from agent.observability.setup import make_observability
from agent.pricing import format_usd
from agent.rag.store import CaseHit, PolicyHit
from agent.store import FixtureCaseStore
from agent.tools.base import Tool
from agent.tools.catalog import CATALOG, BoundSqlTool
from agent.tools.knowledge import SearchPoliciesTool
from agent.tools.registry import ClickHouseRunner, NoQueries

EXIT_OK = 0
EXIT_FAILED = 1


class OwnerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_ignore_empty=True, extra="ignore", frozen=True
    )

    clickhouse_host: str = "localhost"
    clickhouse_http_port: int = 8123
    clickhouse_user: str = "default"
    clickhouse_password: SecretStr
    clickhouse_db: str = "antifraud"
    clickhouse_truth_db: str = "antifraud_truth"


def add_eval_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    build = commands.add_parser(
        "eval-build", help="build agent/evals/cases.jsonl from ground truth"
    )
    build.add_argument("--per-scenario", type=int, default=2)
    build.add_argument("--legit", type=int, default=6)
    build.add_argument("--seed", type=int, default=7)

    run = commands.add_parser("eval-run", help="run the agent on the eval set and record it")
    run.add_argument("--provider", choices=["anthropic", "ollama"], required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--name")
    run.add_argument("--limit", type=int)
    run.add_argument("--case", type=UUID, action="append", dest="case_ids")
    run.add_argument(
        "--resume", action="store_true", help="keep cases recorded by an interrupted run"
    )

    replay = commands.add_parser("eval-replay", help="replay a recorded run without any service")
    replay.add_argument("run", type=Path)
    replay.add_argument("--limit", type=int)
    replay.add_argument("--case", type=UUID, action="append", dest="case_ids")

    compare = commands.add_parser("eval-compare", help="compare recorded runs as a table")
    compare.add_argument("runs", type=Path, nargs="+")


class _Unused:
    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        raise AssertionError("replay does not embed")

    def search_policies(self, vector: Sequence[float], limit: int) -> list[PolicyHit]:
        raise AssertionError("replay does not search")

    def search_cases(
        self, vector: Sequence[float], limit: int, exclude_client_id: UUID
    ) -> list[CaseHit]:
        raise AssertionError("replay does not search")


def tool_templates() -> list[Tool]:
    unused = _Unused()
    return [
        *(BoundSqlTool(tool, NoQueries()) for tool in CATALOG),
        SearchPoliciesTool(unused, unused),
    ]


def budget(settings: Settings) -> Budget:
    return Budget(max_steps=settings.agent_max_steps, max_seconds=settings.agent_max_seconds)


def score_line(score: CaseScore) -> str:
    mark = "ok " if score.strict_ok else ("~  " if score.lenient_ok else "no ")
    expected = score.scenario or "legit"
    got = f"{score.recommendation or score.status}/{score.predicted_scenario or '-'}"
    return (
        f"{mark} {str(score.case_id)[:8]}  expected {expected:<13} got {got:<30} "
        f"{score.tool_calls:>2} tools {score.seconds:6.1f} s"
    )


def fmt(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def summary(report: EvalReport) -> str:
    cost = format_usd(report.total_cost_nano_usd) if report.total_cost_nano_usd is not None else "-"
    return (
        f"{report.model}: {report.cases} cases, {report.completed} completed, "
        f"strict {report.strict_accuracy:.2f}, lenient {report.lenient_accuracy:.2f}, "
        f"fraud caught {fmt(report.fraud_caught)}, legit cleared {fmt(report.legit_cleared)}, "
        f"scenario {fmt(report.scenario_accuracy)}, evidence recall {fmt(report.evidence_recall)}, "
        f"median {report.median_seconds:.1f} s, cost {cost}"
    )


def cmd_eval_build(args: argparse.Namespace, out: TextIO) -> int:
    owner_settings = OwnerSettings()
    settings = Settings()
    owner = clickhouse_connect.get_client(
        host=owner_settings.clickhouse_host,
        port=owner_settings.clickhouse_http_port,
        username=owner_settings.clickhouse_user,
        password=owner_settings.clickhouse_password.get_secret_value(),
        database=owner_settings.clickhouse_db,
        autogenerate_session_id=False,
        connect_timeout=5,
        send_receive_timeout=60,
    )
    try:
        labels = load_labels(owner, owner_settings.clickhouse_truth_db)
    finally:
        owner.close()
    cases = build_eval_set(
        all_cases(FixtureCaseStore(settings.case_alerts_path, settings.case_state_dir)),
        labels,
        args.per_scenario,
        args.legit,
        args.seed,
    )
    write_eval_set(cases)
    fraud = sum(case.label == "fraud" for case in cases)
    out.write(f"{len(cases)} cases ({fraud} fraud, {len(cases) - fraud} legit) -> {CASES_PATH}\n")
    return EXIT_OK


def selected_cases(args: argparse.Namespace) -> list[EvalCase]:
    cases = load_eval_set()
    if args.case_ids:
        wanted = set(args.case_ids)
        cases = [case for case in cases if case.case.case_id in wanted]
    return cases[: args.limit] if args.limit else cases


def cmd_eval_run(args: argparse.Namespace, out: TextIO) -> int:
    settings = Settings(llm_provider=args.provider, llm_model=args.model)
    name = args.name or re.sub(r"[^a-z0-9.-]+", "-", args.model.lower())
    cases = selected_cases(args)
    done = load_partial(name) if args.resume else []
    if not args.resume:
        partial_path(name).unlink(missing_ok=True)
    elif done:
        out.write(f"resuming: {len(done)} cases already recorded\n")
    client = connect_clickhouse(settings)
    knowledge = Knowledge(settings)
    observability = make_observability(settings, mode=f"eval:{name}")
    try:
        policies = next(tool for tool in knowledge.tools() if tool.name == "search_policies")
        tools: list[Tool] = [
            *(BoundSqlTool(tool, ClickHouseRunner(client)) for tool in CATALOG),
            policies,
        ]

        def progress(case: EvalCase, record: CaseRecord, score: CaseScore) -> None:
            append_partial(name, record)
            out.write(score_line(score) + "\n")
            out.flush()

        run = run_eval(
            name,
            args.model,
            cases,
            make_provider(settings),
            tools,
            budget(settings),
            settings.agent_max_tool_calls,
            progress,
            observability,
            done,
        )
    finally:
        observability.close()
        knowledge.close()
        client.close()
    path = save_run(run)
    partial_path(name).unlink(missing_ok=True)
    out.write(f"\n{summary(run.report)}\nrecorded -> {path}\n")
    return EXIT_OK


def cmd_eval_replay(args: argparse.Namespace, out: TextIO) -> int:
    run = load_run(args.run)
    pairs = list(zip(run.cases, run.records, strict=True))
    if args.case_ids:
        wanted = set(args.case_ids)
        if missing := wanted - {case.case.case_id for case in run.cases}:
            out.write(f"not in the recording: {', '.join(sorted(map(str, missing)))}\n")
            return EXIT_FAILED
        pairs = [pair for pair in pairs if pair[0].case.case_id in wanted]
    if args.limit:
        pairs = pairs[: args.limit]
    run = run.model_copy(
        update={"cases": [case for case, _ in pairs], "records": [record for _, record in pairs]}
    )
    replayed = replay_eval(run, tool_templates())
    for score in replayed.report.scores:
        changed = replayed.differences.get(score.case_id, [])
        out.write(("!! " if changed else "   ") + score_line(score) + "\n")
        if changed:
            out.write(f"      changed: {', '.join(changed)}\n")
    out.write(f"\n{summary(replayed.report)}\n")
    if replayed.differences:
        out.write(f"{len(replayed.differences)} cases replayed differently from the recording\n")
        return EXIT_FAILED
    return EXIT_OK


class Row(BaseModel):
    label: str
    values: list[str]


def cmd_eval_compare(args: argparse.Namespace, out: TextIO) -> int:
    runs = [load_run(path) for path in args.runs]
    reports = [run.report for run in runs]

    rows = [
        Row(label="cases", values=[str(r.cases) for r in reports]),
        Row(label="completed with a dossier", values=[str(r.completed) for r in reports]),
        Row(label="strict accuracy", values=[fmt(r.strict_accuracy) for r in reports]),
        Row(label="lenient accuracy", values=[fmt(r.lenient_accuracy) for r in reports]),
        Row(label="fraud caught (likely_fraud)", values=[fmt(r.fraud_caught) for r in reports]),
        Row(label="legit cleared (likely_legit)", values=[fmt(r.legit_cleared) for r in reports]),
        Row(label="scenario accuracy", values=[fmt(r.scenario_accuracy) for r in reports]),
        Row(label="evidence recall", values=[fmt(r.evidence_recall) for r in reports]),
        Row(label="median tool calls", values=[fmt(r.median_tool_calls, 1) for r in reports]),
        Row(label="median seconds", values=[fmt(r.median_seconds, 1) for r in reports]),
        Row(label="max seconds", values=[fmt(r.max_seconds, 1) for r in reports]),
        Row(label="input tokens", values=[f"{r.total_input_tokens:,}" for r in reports]),
        Row(label="output tokens", values=[f"{r.total_output_tokens:,}" for r in reports]),
        Row(
            label="cost",
            values=[
                format_usd(r.total_cost_nano_usd) if r.total_cost_nano_usd is not None else "-"
                for r in reports
            ],
        ),
    ]
    out.write("| metric | " + " | ".join(run.name for run in runs) + " |\n")
    out.write("|---|" + "---|" * len(reports) + "\n")
    for row in rows:
        out.write(f"| {row.label} | " + " | ".join(row.values) + " |\n")
    return EXIT_OK


EVAL_COMMANDS = {
    "eval-build": cmd_eval_build,
    "eval-run": cmd_eval_run,
    "eval-replay": cmd_eval_replay,
    "eval-compare": cmd_eval_compare,
}
