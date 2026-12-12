import argparse
import os
from collections.abc import Sequence

from dotenv import load_dotenv
from pydantic import ValidationError

from generator.alerts import ALERTS_PATH, alert_precision, detect, episode_recall, write_alerts
from generator.behavior import generate_payments
from generator.clock import START
from generator.models import World
from generator.scenarios import inject_fraud
from generator.sink import (
    PAYMENTS_TABLE,
    ClickHouseSettings,
    count_rows,
    fraud_by_scenario,
    get_clickhouse_client,
    labels_table,
    replace_dataset,
)
from generator.world import build_world, stage_rng

SEED = 42
N_CLIENTS = 1000
DAYS = 30
VICTIM_RATE = 0.01


def summary(world: World) -> str:
    clients, cards, merchants = len(world.clients), len(world.cards), len(world.merchants)
    return f"{clients} clients, {cards} cards, {merchants} merchants"


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="generator", description="Synthetic payments generator")
    parser.add_argument(
        "--sink",
        choices=["ch"],
        help=f"write payments and fraud labels to ClickHouse, alerts to {ALERTS_PATH}",
    )
    return parser.parse_args(argv)


def sink_to_clickhouse(world: World) -> None:
    honest, profiles = generate_payments(stage_rng(SEED, "payments"), world, START, DAYS)
    payments, labels = inject_fraud(
        stage_rng(SEED, "fraud"), world, honest, profiles, VICTIM_RATE, START, DAYS
    )

    load_dotenv()
    try:
        settings = ClickHouseSettings.from_env(os.environ)
    except ValidationError as err:
        raise SystemExit(f"ClickHouse settings, set them in .env:\n{err}") from err
    client = get_clickhouse_client(settings)
    try:
        written = replace_dataset(client, payments, labels, settings.truth_database)
        print(f"wrote {written.payments} payments, {written.labels} fraud labels")
        truth = settings.truth_database
        for table in (f"{settings.database}.{PAYMENTS_TABLE}", labels_table(truth)):
            print(f"SELECT count() FROM {table}: {count_rows(client, table)}")
        print("fraud by scenario (labels JOIN payments):")
        for scenario, episodes, fraud_payments in fraud_by_scenario(client, truth):
            print(f"  {scenario:<13} {episodes:>3} episodes {fraud_payments:>4} payments")
    finally:
        client.close()

    alerts = detect(payments, {c.id: c.timezone for c in world.clients})
    write_alerts(alerts, ALERTS_PATH)
    print(f"alerts: {len(alerts)} -> {ALERTS_PATH}")
    precision = alert_precision(alerts, labels)
    share = precision.on_fraud / max(1, precision.total)
    print(f"precision: {precision.on_fraud}/{precision.total} alerts on fraud = {share:.1%}")
    recall = episode_recall(alerts, labels)
    caught = sum(r.caught for r in recall.values())
    total = sum(r.total for r in recall.values())
    per_scenario = ", ".join(f"{s} {r.caught}/{r.total}" for s, r in recall.items())
    print(f"recall: {caught}/{total} episodes = {caught / max(1, total):.0%} ({per_scenario})")


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    world = build_world(SEED, N_CLIENTS)
    print(summary(world))
    if args.sink == "ch":
        sink_to_clickhouse(world)


if __name__ == "__main__":
    main()
