import argparse
import logging
import signal
import sys
import threading
from collections.abc import Iterable, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any, TextIO
from uuid import UUID

import anyio
import psycopg
from clickhouse_connect.driver.exceptions import ClickHouseError
from langgraph.types import Command
from pydantic import ValidationError

from agent.app import App, Knowledge, connect_clickhouse, open_app, open_knowledge, pending_review
from agent.case import AlertRule, Decision
from agent.case_api import ApiCaseStore
from agent.config import Settings
from agent.dossier import Dossier
from agent.evals.commands import EVAL_COMMANDS, add_eval_commands
from agent.graph import thread_config
from agent.mcp_server import serve_stdio
from agent.pricing import format_usd
from agent.rag.embeddings import EmbeddingError
from agent.rag.evaluation import evaluate_retrieval, load_queries
from agent.rag.indexer import KNOWLEDGE_DIR, index_knowledge
from agent.store import CaseAlreadyDecidedError, CaseNotFoundError
from agent.tools.catalog import first_line
from agent.tools.registry import ClickHouseRunner, describe_validation_error
from agent.worker import Heartbeat, Outcome, SpentBudget, Worker, make_consumer

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agent",
        description="Investigate antifraud cases with an LLM; the analyst makes the decision.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    cases = commands.add_parser("cases", help="list cases from the fixture store")
    cases.add_argument("--limit", type=int, default=20)
    cases.add_argument("--rule", choices=[rule.value for rule in AlertRule])

    run = commands.add_parser("investigate", help="investigate a case and wait for the analyst")
    run.add_argument("case_id", type=UUID)

    decide = commands.add_parser(
        "decide",
        help="record the analyst's decision: approve = the payment is legitimate, "
        "reject = fraud confirmed",
    )
    decide.add_argument("case_id", type=UUID)
    decide.add_argument("action", choices=["approve", "reject"])
    decide.add_argument("--analyst", required=True)
    decide.add_argument("--comment", default="")

    show = commands.add_parser("show", help="print the stored investigation and decision")
    show.add_argument("case_id", type=UUID)

    commands.add_parser("mcp", help="serve the agent's read-only tools over MCP on stdio")

    commands.add_parser(
        "index-knowledge", help="embed agent/knowledge/*.md into the knowledge database"
    )

    commands.add_parser(
        "eval-retrieval", help="measure knowledge search on agent/evals/retrieval.jsonl"
    )

    search = commands.add_parser("search", help="search the knowledge base like the agent does")
    search.add_argument("query")
    search.add_argument("--top-k", type=int, default=4)

    worker = commands.add_parser(
        "worker",
        help="investigate cases on request from case-api (Kafka case-events) and add decided "
        "cases to case memory; needs AGENT_CLIENT_SECRET",
    )
    worker.add_argument(
        "--max-investigations",
        type=int,
        help="stop after this many investigations (default: AGENT_WORKER_MAX_INVESTIGATIONS); "
        "each one costs LLM tokens",
    )

    add_eval_commands(commands)
    return parser.parse_args(argv)


def render_event(event: dict[str, Any]) -> str:
    match event.get("kind"):
        case "text":
            return str(event["text"])
        case "step":
            return f"\n── step {event['step']} ──\n"
        case "tool_call":
            return f"\n→ {event['name']}\n"
        case "tool_result" if event["is_error"]:
            return f"✗ {event['name']}: {event['error']}\n"
        case "tool_result" if event["ref"]:
            truncated = ", truncated" if event["truncated"] else ""
            return (
                f"← {event['name']} {event['ref']}: {event['rows']} rows{truncated}, "
                f"{event['elapsed_ms']:.0f} ms\n"
            )
        case "tool_result":
            return f"← {event['name']}\n"
        case _:
            return ""


def render_review(review: dict[str, Any]) -> str:
    lines = [f"\nCase {review['case_id']}: investigation {review['status']}"]
    if review.get("failure"):
        lines.append(f"failure: {review['failure']}")
    if review.get("dossier"):
        lines.append(render_dossier(Dossier.model_validate(review["dossier"])))
    if review.get("error"):
        lines.append(f"previous answer rejected: {review['error']}")
    lines.append(
        f"\nWaiting for the analyst: agent decide {review['case_id']} approve|reject "
        "--analyst NAME [--comment TEXT]"
    )
    return "\n".join(lines)


def render_dossier(dossier: Dossier) -> str:
    lines = [
        f"recommendation: {dossier.recommendation.value} (risk {dossier.risk_score}/100, "
        f"scenario {dossier.scenario.value})",
        f"summary: {dossier.summary}",
        "evidence:",
    ]
    for item in dossier.evidence:
        payments = f" [{', '.join(str(p) for p in item.payment_ids)}]" if item.payment_ids else ""
        lines.append(f"  {item.ref}: {item.claim}{payments}")
    if dossier.next_steps:
        lines.append("next steps:")
        lines.extend(f"  - {step}" for step in dossier.next_steps)
    return "\n".join(lines)


def write_stream(chunks: Iterable[Any], out: TextIO) -> None:
    for mode, chunk in chunks:
        if mode == "custom" and isinstance(chunk, dict):
            out.write(render_event(chunk))
            out.flush()


def cmd_cases(app: App, args: argparse.Namespace, out: TextIO) -> int:
    rule = AlertRule(args.rule) if args.rule else None
    for case in app.store.list_cases(args.limit, rule):
        if app.store.get_decision(case.case_id) is not None:
            status = "decided"
        elif app.store.get_investigation(case.case_id) is not None:
            status = "investigated"
        else:
            status = "new"
        out.write(
            f"{case.case_id}  {case.alert_ts.isoformat()}  {case.rule.value:<20} "
            f"client {case.client_id}  {status}\n"
        )
    return EXIT_OK


def cmd_investigate(app: App, args: argparse.Namespace, out: TextIO) -> int:
    case = app.store.get_case(args.case_id)
    if app.store.get_decision(case.case_id) is not None:
        out.write(f"case {case.case_id} is already decided; see: agent show {case.case_id}\n")
        return EXIT_OK
    review = pending_review(app, case.case_id)
    if review is None and isinstance(app.store, ApiCaseStore):
        status = app.store.detail(case.case_id).status
        if status != "queued":
            out.write(f"case {case.case_id} is {status}: an analyst has to ask for it first\n")
            return EXIT_ERROR
    if review is None:
        write_stream(
            app.graph.stream(
                {"case_id": str(case.case_id)},
                thread_config(case.case_id),
                stream_mode=["custom", "updates"],
            ),
            out,
        )
        review = pending_review(app, case.case_id)
    if review is None:
        out.write(f"case {case.case_id} did not reach the analyst review\n")
        return EXIT_ERROR
    investigation = app.store.get_investigation(case.case_id)
    out.write(render_review(review) + "\n")
    if investigation is not None:
        cost = (
            format_usd(investigation.cost_nano_usd)
            if investigation.cost_nano_usd is not None
            else "unknown"
        )
        out.write(
            f"\n{investigation.steps} steps, {len(investigation.tool_calls)} tool calls, "
            f"{investigation.elapsed_ms / 1000:.1f} s, "
            f"{investigation.usage.total_input_tokens} input and "
            f"{investigation.usage.output_tokens} output tokens, {cost}\n"
        )
    return EXIT_OK


def cmd_decide(app: App, args: argparse.Namespace, out: TextIO) -> int:
    if pending_review(app, args.case_id) is None:
        out.write(f"case {args.case_id} is not waiting for a decision\n")
        return EXIT_ERROR
    try:
        decision = Decision(
            action=args.action,
            analyst=args.analyst,
            comment=args.comment,
            decided_at=datetime.now(UTC),
        )
    except ValidationError as err:
        out.write(f"invalid decision: {describe_validation_error(err)}\n")
        return EXIT_USAGE
    app.graph.invoke(Command(resume=decision.model_dump(mode="json")), thread_config(args.case_id))
    out.write(f"case {args.case_id}: {decision.action} by {decision.analyst} recorded\n")
    return EXIT_OK


def cmd_show(app: App, args: argparse.Namespace, out: TextIO) -> int:
    case = app.store.get_case(args.case_id)
    out.write(case.model_dump_json(indent=2) + "\n")
    investigation = app.store.get_investigation(case.case_id)
    out.write(investigation.model_dump_json(indent=2) if investigation else "not investigated")
    decision = app.store.get_decision(case.case_id)
    out.write("\n" + (decision.model_dump_json(indent=2) if decision else "no decision") + "\n")
    return EXIT_OK


def cmd_index(knowledge: Knowledge, out: TextIO) -> int:
    report = index_knowledge(
        KNOWLEDGE_DIR, knowledge.index_embedder, knowledge.index(), knowledge.index_embedder.model
    )
    out.write(
        f"{report.documents} documents, {report.chunks} chunks: {report.embedded} embedded, "
        f"{report.unchanged} unchanged, {report.deleted} deleted\n"
    )
    return EXIT_OK


def cmd_search(knowledge: Knowledge, args: argparse.Namespace, out: TextIO) -> int:
    (vector,) = knowledge.query_embedder.embed([args.query])
    for hit in knowledge.search().search_policies(vector, args.top_k):
        out.write(f"{hit.score:.3f}  {hit.doc} / {hit.section}\n")
    return EXIT_OK


def cmd_eval_retrieval(knowledge: Knowledge, out: TextIO) -> int:
    knowledge.query_embedder.embed(["warm up"])
    report = evaluate_retrieval(load_queries(), knowledge.query_embedder, knowledge.search())
    for result in report.results:
        mark = f"#{result.rank}" if result.rank else "miss"
        out.write(f"{mark:>5}  {result.ms:6.1f} ms  {result.expected:<36} {result.query}\n")
    out.write(
        f"\n{report.queries} queries: recall@1 {report.recall_at_1:.2f}, "
        f"recall@3 {report.recall_at_3:.2f}, recall@5 {report.recall_at_5:.2f}, "
        f"MRR {report.mrr:.2f}, median {report.median_ms:.1f} ms, max {report.max_ms:.1f} ms\n"
    )
    return EXIT_OK


def run_worker(settings: Settings, args: argparse.Namespace, out: TextIO) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    limit = (
        args.max_investigations
        if args.max_investigations is not None
        else settings.agent_worker_max_investigations
    )
    try:
        api_settings = Settings.model_validate({**settings.model_dump(), "case_store": "api"})
    except ValidationError as err:
        out.write(f"settings: {describe_validation_error(err)}\n")
        return EXIT_USAGE
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    consumer = make_consumer(api_settings.kafka_brokers, api_settings.agent_worker_group)
    try:
        with open_app(api_settings) as app:
            store = app.store
            if not isinstance(store, ApiCaseStore):
                out.write("the worker needs CASE_STORE=api\n")
                return EXIT_USAGE
            budget = (
                SpentBudget(api_settings.agent_worker_budget_file)
                if api_settings.agent_worker_budget_file
                else None
            )
            spent = budget.spent() if budget else 0
            left = max(limit - spent, 0)
            worker = Worker(
                store,
                app.graph,
                app.checkpointer,
                app.knowledge.remember,
                lambda case_id: store.detail(case_id).status,
                left,
                on_spend=budget.add if budget else lambda: None,
                check_data=app.check_data,
            )
            out.write(
                f"worker: {api_settings.case_api_url}, group {api_settings.agent_worker_group}, "
                f"{left} of {limit} investigations left\n"
            )
            out.flush()
            beat = api_settings.agent_heartbeat_file
            with Heartbeat(beat) if beat else nullcontext():
                outcome = worker.run(consumer, stop.is_set)
                out.write(f"worker stopped after {worker.investigated} investigations\n")
                if outcome is Outcome.OUT_OF_BUDGET and not stop.is_set():
                    out.write("investigation budget used up: idle until stopped\n")
                    out.flush()
                    stop.wait()
    finally:
        consumer.close()
    return EXIT_OK


COMMANDS = {
    "cases": cmd_cases,
    "investigate": cmd_investigate,
    "decide": cmd_decide,
    "show": cmd_show,
}


def main(argv: Sequence[str] | None = None, out: TextIO = sys.stdout) -> int:
    args = parse_args(argv)
    logging.getLogger("clickhouse_connect").setLevel(logging.CRITICAL)
    if args.command in EVAL_COMMANDS:
        try:
            return EVAL_COMMANDS[args.command](args, out)
        except ValidationError as err:
            out.write(f"settings: {describe_validation_error(err)}\n")
            return EXIT_USAGE
    try:
        settings = Settings()
    except ValidationError as err:
        out.write(f"settings: {describe_validation_error(err)}\n")
        return EXIT_USAGE
    if args.command in ("index-knowledge", "search", "eval-retrieval"):
        try:
            with open_knowledge(settings) as knowledge:
                if args.command == "search":
                    return cmd_search(knowledge, args, out)
                if args.command == "eval-retrieval":
                    return cmd_eval_retrieval(knowledge, out)
                return cmd_index(knowledge, out)
        except (EmbeddingError, psycopg.Error, OSError, ValueError) as err:
            out.write(f"knowledge base unavailable: {first_line(str(err))}\n")
            return EXIT_ERROR
    if args.command == "worker":
        return run_worker(settings, args, out)
    if args.command == "mcp":
        client = connect_clickhouse(settings)
        try:
            anyio.run(serve_stdio, ClickHouseRunner(client))
        finally:
            client.close()
        return EXIT_OK
    try:
        with open_app(settings) as app:
            return COMMANDS[args.command](app, args, out)
    except (CaseNotFoundError, CaseAlreadyDecidedError) as err:
        out.write(f"{err}\n")
        return EXIT_ERROR
    except ClickHouseError as err:
        out.write(f"ClickHouse is unavailable: {first_line(str(err))}\n")
        return EXIT_ERROR
