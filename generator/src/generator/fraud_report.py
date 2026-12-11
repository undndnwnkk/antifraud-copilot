from collections import Counter
from collections.abc import Sequence
from uuid import UUID
from zoneinfo import ZoneInfo

from generator.behavior import generate_payments
from generator.clock import START
from generator.models import FraudLabel, FraudScenario, Payment, World
from generator.scenarios import inject_fraud
from generator.world import build_world, stage_rng

SEED = 42
N_CLIENTS = 1000
DAYS = 30
VICTIM_RATE = 0.01
HISTORY = 5


def episodes_by_scenario(labels: Sequence[FraudLabel]) -> Counter[FraudScenario]:
    return Counter({label.case_id: label.scenario for label in labels}.values())


def summary(payments: Sequence[Payment], labels: Sequence[FraudLabel]) -> str:
    share = len(labels) / max(1, len(payments))
    episodes = episodes_by_scenario(labels)
    counts = ", ".join(f"{scenario} {episodes[scenario]}" for scenario in FraudScenario)
    return (
        f"payments: {_thousands(len(payments))} (fraud: {len(labels)} = {share:.2%})\n"
        f"episodes: {counts}"
    )


def episode_report(
    world: World,
    payments: Sequence[Payment],
    labels: Sequence[FraudLabel],
    scenario: FraudScenario,
) -> str:
    case_id = next(label.case_id for label in labels if label.scenario == scenario)
    fraud_ids = {label.payment_id for label in labels if label.case_id == case_id}
    fraud = [p for p in payments if p.id in fraud_ids]
    client = next(c for c in world.clients if c.id == fraud[0].client_id)
    zone = ZoneInfo(client.timezone)
    before = [p for p in payments if p.client_id == client.id and p.ts < fraud[0].ts]
    history = [p for p in before if p.id not in fraud_ids][-HISTORY:]

    lines = [f"{scenario}: client {str(client.id)[:8]}, {client.city}, local time"]
    lines += [_row(p, zone) for p in history]
    lines.append("  " + "-" * 50 + " fraud")
    lines += [_row(p, zone) for p in fraud]
    return "\n".join(lines)


def _row(payment: Payment, zone: ZoneInfo) -> str:
    ts = payment.ts.astimezone(zone)
    rubles = _thousands(payment.amount_kopecks // 100)
    device = _short(payment.device_id)
    party = _short(payment.counterparty_id)
    return (
        f"  {ts:%m-%d %H:%M:%S} {payment.operation:<15} {rubles:>9} ₽  "
        f"{payment.mcc}  {payment.country}  dev {device}  party {party}"
    )


def _short(value: UUID | None) -> str:
    return str(value)[:8] if value else "-" * 8


def _thousands(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def main() -> None:
    world = build_world(SEED, N_CLIENTS)
    honest, profiles = generate_payments(stage_rng(SEED, "payments"), world, START, DAYS)
    payments, labels = inject_fraud(
        stage_rng(SEED, "fraud"), world, honest, profiles, VICTIM_RATE, START, DAYS
    )
    print(summary(payments, labels))
    present = set(episodes_by_scenario(labels))
    for scenario in FraudScenario:
        print()
        if scenario in present:
            print(episode_report(world, payments, labels, scenario))
        else:
            print(f"{scenario}: no episodes with seed {SEED}")


if __name__ == "__main__":
    main()
