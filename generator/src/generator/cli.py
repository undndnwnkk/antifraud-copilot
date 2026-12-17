import argparse
import logging
import os
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from clickhouse_connect.driver.exceptions import ClickHouseError
from confluent_kafka import KafkaException
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from generator.alerts import (
    ALERTS_PATH,
    Precision,
    Recall,
    alert_precision,
    detect,
    episode_recall,
    write_alerts,
)
from generator.behavior import generate_payments
from generator.clock import START
from generator.fraud_report import episodes_by_scenario
from generator.kafka_sink import KafkaDeliveryError, KafkaSettings, KafkaSink
from generator.models import FraudScenario
from generator.scenarios import inject_fraud
from generator.sink import (
    ClickHouseSettings,
    ClickHouseSink,
    DryRunSink,
    Sink,
    Stored,
    describe_error,
)
from generator.world import build_world, stage_rng

EXIT_OK = 0
EXIT_CLICKHOUSE = 1
EXIT_USAGE = 2
EXIT_KAFKA = 3


class RunConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    seed: int = 42
    clients: int = Field(default=1000, ge=1)
    days: int = Field(default=30, ge=3)
    victim_rate: float = Field(default=0.01, gt=0, le=1)
    alerts_path: Path | None = ALERTS_PATH


class Report(BaseModel):
    model_config = ConfigDict(frozen=True)

    config: RunConfig
    clients: int
    payments: int
    fraud_payments: int
    episodes: dict[FraudScenario, int]
    alerts: int
    precision: Precision
    recall: dict[FraudScenario, Recall]
    stages: dict[str, float]
    stored: Stored | None


def run(config: RunConfig, sink: Sink) -> Report:
    stages: dict[str, float] = {}
    with _stage(stages, "world"):
        world = build_world(config.seed, config.clients)
    with _stage(stages, "payments"):
        honest, profiles = generate_payments(
            stage_rng(config.seed, "payments"), world, START, config.days
        )
    with _stage(stages, "fraud"):
        payments, labels = inject_fraud(
            stage_rng(config.seed, "fraud"),
            world,
            honest,
            profiles,
            config.victim_rate,
            START,
            config.days,
        )
    with _stage(stages, "alerts"):
        alerts = detect(payments, {c.id: c.timezone for c in world.clients})
    with _stage(stages, "sink"):
        stored = sink.write(payments, labels, {c.id: c.timezone for c in world.clients})
        if config.alerts_path is not None:
            write_alerts(alerts, config.alerts_path)

    episodes = episodes_by_scenario(labels)
    return Report(
        config=config,
        clients=len(world.clients),
        payments=len(payments),
        fraud_payments=len(labels),
        episodes={scenario: episodes[scenario] for scenario in FraudScenario},
        alerts=len(alerts),
        precision=alert_precision(alerts, labels),
        recall=episode_recall(alerts, labels),
        stages=stages,
        stored=stored,
    )


def render(report: Report, target: str) -> str:
    config = report.config
    episodes = ", ".join(f"{s} {n}" for s, n in report.episodes.items())
    caught = sum(r.caught for r in report.recall.values())
    total = sum(r.total for r in report.recall.values())
    precision = report.precision
    stages = ", ".join(f"{name} {seconds:.2f}s" for name, seconds in report.stages.items())
    if report.stored is None:
        stored = f"{target}: nothing written"
    else:
        stored = f"{target}: {report.stored.payments} payments, {report.stored.labels} labels"
    alerts_path = config.alerts_path or "not saved"
    return "\n".join(
        [
            f"seed {config.seed}, {config.days} days, victim rate {config.victim_rate:.1%}",
            f"clients:  {report.clients}",
            f"payments: {report.payments}",
            f"fraud:    {report.fraud_payments} payments"
            f" = {_share(report.fraud_payments, report.payments, digits=2)} of all",
            f"episodes: {sum(report.episodes.values())} ({episodes})",
            f"alerts:   {report.alerts} -> {alerts_path}",
            f"          precision {precision.on_fraud}/{precision.total}"
            f" = {_share(precision.on_fraud, precision.total)},"
            f" recall {caught}/{total} episodes = {_share(caught, total)}",
            f"stored:   {stored}",
            f"time:     {stages}, total {sum(report.stages.values()):.2f}s",
        ]
    )


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    defaults = RunConfig()
    parser = argparse.ArgumentParser(
        prog="generator",
        description="Generate synthetic payments with fraud and write them to ClickHouse.",
    )
    parser.add_argument("--seed", type=int, default=defaults.seed)
    parser.add_argument("--clients", type=int, default=defaults.clients)
    parser.add_argument("--days", type=int, default=defaults.days)
    parser.add_argument(
        "--victim-rate",
        type=float,
        default=defaults.victim_rate,
        help="share of clients hit by fraud (default: %(default)s)",
    )
    parser.add_argument(
        "--ch-url",
        metavar="URL",
        help="http://user@host:8123/database, password from CLICKHOUSE_PASSWORD;"
        " labels go to <database>_truth"
        " unless ?truth_database=name; default: CLICKHOUSE_* from env or .env",
    )
    parser.add_argument(
        "--alerts",
        type=Path,
        default=defaults.alerts_path,
        metavar="PATH",
        help="where to write alerts as JSON Lines (default: %(default)s)",
    )
    parser.add_argument(
        "--sink",
        choices=("clickhouse", "kafka"),
        default="clickhouse",
        help="clickhouse writes payments straight to ClickHouse; kafka sends them to the"
        " payments topic (KAFKA_BROKERS) for the ingest and scoring services, in time order"
        " with client_id as the key. Labels go to ClickHouse either way (default: %(default)s)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="generate and report, write nothing to ClickHouse"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = RunConfig(
            seed=args.seed,
            clients=args.clients,
            days=args.days,
            victim_rate=args.victim_rate,
            alerts_path=args.alerts,
        )
    except ValidationError as err:
        return _fail(f"invalid flags: {_describe_invalid(err)}", EXIT_USAGE)

    if args.dry_run:
        print(render(run(config, DryRunSink()), "dry run"))
        return EXIT_OK

    load_dotenv()
    try:
        settings = ClickHouseSettings.from_env(os.environ, url=args.ch_url)
    except ValueError as err:
        return _fail(f"ClickHouse settings: {_describe_invalid(err)}", EXIT_USAGE)

    logging.getLogger("clickhouse_connect").setLevel(logging.CRITICAL)
    if args.sink == "kafka":
        return _run_kafka(config, settings)
    try:
        with ClickHouseSink.connect(settings) as sink:
            report = run(config, sink)
    except ClickHouseError as err:
        return _fail(f"ClickHouse at {settings.url()}: {describe_error(err)}", EXIT_CLICKHOUSE)
    print(render(report, settings.url()))
    return EXIT_OK


def _run_kafka(config: RunConfig, clickhouse: ClickHouseSettings) -> int:
    try:
        kafka = KafkaSettings.from_env(os.environ)
    except ValueError as err:
        return _fail(f"Kafka settings: {_describe_invalid(err)}", EXIT_USAGE)
    try:
        with KafkaSink.connect(kafka, clickhouse) as sink:
            report = run(config, sink)
    except ClickHouseError as err:
        return _fail(f"ClickHouse at {clickhouse.url()}: {describe_error(err)}", EXIT_CLICKHOUSE)
    except (KafkaDeliveryError, KafkaException) as err:
        return _fail(f"Kafka at {kafka.brokers}: {err}", EXIT_KAFKA)
    print(render(report, f"kafka {kafka.brokers}, labels in {clickhouse.url()}"))
    return EXIT_OK


@contextmanager
def _stage(stages: dict[str, float], name: str) -> Iterator[None]:
    started = time.perf_counter()
    try:
        yield
    finally:
        stages[name] = time.perf_counter() - started


def _share(part: int, whole: int, digits: int = 1) -> str:
    return f"{part / max(1, whole):.{digits}%}"


def _describe_invalid(err: ValueError) -> str:
    if isinstance(err, ValidationError):
        return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in err.errors())
    return str(err)


def _fail(message: str, code: int) -> int:
    print(f"error: {message}", file=sys.stderr)
    return code
