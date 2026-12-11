import time
from collections import Counter
from collections.abc import Sequence
from itertools import pairwise
from zoneinfo import ZoneInfo

from generator.behavior import generate_payments
from generator.catalog import COUNTRY_TIMEZONES, HOME_COUNTRY
from generator.clock import START
from generator.models import Operation, Payment, World
from generator.world import build_world, stage_rng

SEED = 42
N_CLIENTS = 1000
DAYS = 30
BAR_WIDTH = 50
AMOUNT_BUCKETS_RUB: tuple[int, ...] = (100, 300, 1_000, 3_000, 10_000, 30_000)


def local_hour(payment: Payment, home_timezone: str) -> int:
    abroad = payment.country != HOME_COUNTRY
    timezone = COUNTRY_TIMEZONES[payment.country] if abroad else home_timezone
    return payment.ts.astimezone(ZoneInfo(timezone)).hour


def abroad_share(payments: Sequence[Payment]) -> float:
    return sum(p.country != HOME_COUNTRY for p in payments) / max(1, len(payments))


def hour_histogram(payments: Sequence[Payment], world: World) -> dict[str, int]:
    timezones = {c.id: c.timezone for c in world.clients}
    counts = Counter(local_hour(p, timezones[p.client_id]) for p in payments)
    return {f"{hour:02d}": counts[hour] for hour in range(24)}


def amount_histogram(payments: Sequence[Payment]) -> dict[str, int]:
    labels = [f"< {AMOUNT_BUCKETS_RUB[0]}"]
    labels += [f"{lo}-{hi}" for lo, hi in pairwise(AMOUNT_BUCKETS_RUB)]
    labels.append(f">= {AMOUNT_BUCKETS_RUB[-1]}")
    counts = Counter(_amount_bucket(p.amount_kopecks // 100) for p in payments)
    return {label: counts[i] for i, label in enumerate(labels)}


def render(title: str, histogram: dict[str, int]) -> str:
    peak = max(histogram.values(), default=0) or 1
    width = max(len(label) for label in histogram)
    lines = [title]
    for label, count in histogram.items():
        bar = "█" * round(count / peak * BAR_WIDTH)
        lines.append(f"{label:>{width}} {count:>7} {bar}")
    return "\n".join(lines)


def _amount_bucket(rubles: int) -> int:
    for i, bound in enumerate(AMOUNT_BUCKETS_RUB):
        if rubles < bound:
            return i
    return len(AMOUNT_BUCKETS_RUB)


def main() -> None:
    world = build_world(SEED, N_CLIENTS)
    started = time.perf_counter()
    payments, _ = generate_payments(stage_rng(SEED, "payments"), world, START, DAYS)
    elapsed = time.perf_counter() - started
    print(f"{len(payments)} payments for {N_CLIENTS} clients x {DAYS} days in {elapsed:.2f} s")
    print()
    spending = [p for p in payments if p.operation is not Operation.TRANSFER_IN]
    print(f"abroad: {abroad_share(payments):.1%}")
    print(f"incoming transfers: {len(payments) - len(spending)}")
    print()
    print(render("local hour", hour_histogram(payments, world)))
    print()
    print(render("spending amount, RUB", amount_histogram(spending)))


if __name__ == "__main__":
    main()
