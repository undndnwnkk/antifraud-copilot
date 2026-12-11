import random
import subprocess
import sys
from itertools import pairwise

import pytest

from generator.behavior import generate_payments
from generator.clock import START, window_end
from generator.models import Payment, World
from generator.stats import amount_histogram, hour_histogram
from generator.world import build_world

DAYS = 7


@pytest.fixture(scope="module")
def world() -> World:
    return build_world(42, 200)


@pytest.fixture(scope="module")
def payments(world: World) -> list[Payment]:
    return generate_payments(random.Random(42), world, START, DAYS)[0]


def test_same_seed_gives_same_payments(world: World) -> None:
    first = generate_payments(random.Random(7), world, START, DAYS)
    second = generate_payments(random.Random(7), world, START, DAYS)
    assert first == second


def test_same_seed_gives_same_payments_across_processes(payments: list[Payment]) -> None:
    code = (
        "import random; from generator.behavior import generate_payments; "
        "from generator.clock import START; from generator.world import build_world; "
        f"p, _ = generate_payments(random.Random(42), build_world(42, 200), START, {DAYS}); "
        "print(len(p), p[0].model_dump_json(), p[-1].model_dump_json())"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    expected = f"{len(payments)} {payments[0].model_dump_json()} {payments[-1].model_dump_json()}"
    assert result.stdout.strip() == expected


def test_different_seeds_give_different_payments(world: World) -> None:
    first, _ = generate_payments(random.Random(1), world, START, DAYS)
    second, _ = generate_payments(random.Random(2), world, START, DAYS)
    assert first != second


def test_all_ts_inside_window(payments: list[Payment]) -> None:
    end = window_end(START, DAYS)
    assert all(START <= p.ts < end for p in payments)


def test_payments_sorted_by_ts(payments: list[Payment]) -> None:
    assert all(a.ts <= b.ts for a, b in pairwise(payments))


def test_amounts_are_positive_int(payments: list[Payment]) -> None:
    assert all(type(p.amount_kopecks) is int and p.amount_kopecks > 0 for p in payments)


def test_payment_has_no_fraud_label() -> None:
    assert set(Payment.model_fields) == {
        "id",
        "ts",
        "client_id",
        "card_id",
        "merchant_id",
        "device_id",
        "amount_kopecks",
        "currency",
        "country",
        "mcc",
    }


def test_payment_links_are_consistent(world: World, payments: list[Payment]) -> None:
    clients = {c.id: c for c in world.clients}
    card_owner = {c.id: c.client_id for c in world.cards}
    merchants = {m.id: m for m in world.merchants}
    for p in payments:
        merchant = merchants[p.merchant_id]
        assert card_owner[p.card_id] == p.client_id
        assert clients[p.client_id].device_id == p.device_id
        assert (p.country, p.mcc) == (merchant.country, merchant.mcc)


def test_profiles_within_bounds(world: World) -> None:
    _, profiles = generate_payments(random.Random(42), world, START, DAYS)
    assert profiles.keys() == {c.id for c in world.clients}
    for profile in profiles.values():
        assert 0.5 <= profile.tx_per_day <= 5
        assert 3 <= len(set(profile.fav_mccs)) == len(profile.fav_mccs) <= 5
        assert 1 <= len(set(profile.fav_merchants)) == len(profile.fav_merchants) <= 15
        assert 0.5 <= profile.amount_scale <= 2
        assert 0 <= profile.active_hours[0] < profile.active_hours[1] <= 23


def test_most_clients_pay_one_to_two_times_a_day(world: World) -> None:
    _, profiles = generate_payments(random.Random(42), world, START, DAYS)
    typical = sum(1 <= p.tx_per_day < 2 for p in profiles.values())
    assert typical > len(profiles) / 2


def test_payments_follow_profile(world: World) -> None:
    payments, profiles = generate_payments(random.Random(42), world, START, DAYS)
    from_fav = sum(p.merchant_id in profiles[p.client_id].fav_merchants for p in payments)
    assert all(p.mcc in profiles[p.client_id].fav_mccs for p in payments)
    assert from_fav / len(payments) >= 0.75


def test_few_payments_at_night(payments: list[Payment]) -> None:
    night = sum(p.ts.hour < 6 for p in payments)
    assert 0 < night < len(payments) * 0.05


def test_histograms_count_every_payment(payments: list[Payment]) -> None:
    assert sum(hour_histogram(payments).values()) == len(payments)
    assert sum(amount_histogram(payments).values()) == len(payments)
