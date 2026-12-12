import random
import subprocess
import sys
from collections import Counter
from datetime import timedelta
from itertools import pairwise
from typing import NamedTuple
from uuid import UUID, uuid4

import pytest

from generator.behavior import (
    HONEST_DECLINE_RATE,
    ClientProfile,
    decide_status,
    generate_payments,
    outgoing_operation,
)
from generator.catalog import HOME_COUNTRY
from generator.clock import START, window_end
from generator.models import Operation, Payment, PaymentStatus, World
from generator.scenarios import inject_fraud
from generator.stats import abroad_share, amount_histogram, hour_histogram, local_hour
from generator.world import build_world, stage_rng

DAYS = 7
MONTH_DAYS = 30


class Month(NamedTuple):
    world: World
    payments: list[Payment]
    profiles: dict[UUID, ClientProfile]


@pytest.fixture(scope="module")
def world() -> World:
    return build_world(42, 200)


@pytest.fixture(scope="module")
def payments(world: World) -> list[Payment]:
    return generate_payments(random.Random(42), world, START, DAYS)[0]


@pytest.fixture(scope="module")
def month() -> Month:
    world = build_world(42, 1000)
    return Month(world, *generate_payments(random.Random(42), world, START, MONTH_DAYS))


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
        "operation",
        "status",
        "counterparty_id",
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
        incoming = p.operation is Operation.TRANSFER_IN
        assert p.device_id == (None if incoming else clients[p.client_id].device_id)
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
        assert 3 <= len(set(profile.friends)) == len(profile.friends) <= 8
        assert profile.salary_kopecks > 0


def test_most_clients_pay_one_to_two_times_a_day(world: World) -> None:
    _, profiles = generate_payments(random.Random(42), world, START, DAYS)
    typical = sum(1 <= p.tx_per_day < 2 for p in profiles.values())
    assert typical > len(profiles) / 2


def test_home_payments_follow_profile(month: Month) -> None:
    home = [
        p
        for p in month.payments
        if p.country == HOME_COUNTRY and p.operation is not Operation.TRANSFER_IN
    ]
    from_fav = sum(p.merchant_id in month.profiles[p.client_id].fav_merchants for p in home)
    assert all(p.mcc in month.profiles[p.client_id].fav_mccs for p in home)
    assert from_fav / len(home) >= 0.75


def test_abroad_is_rare_trip(month: Month) -> None:
    assert 0.02 <= abroad_share(month.payments) <= 0.05


def test_few_payments_at_local_night(month: Month) -> None:
    timezones = {c.id: c.timezone for c in month.world.clients}
    night = sum(local_hour(p, timezones[p.client_id]) < 6 for p in month.payments)
    assert 0 < night < len(month.payments) * 0.05


def test_daily_count_varies(month: Month) -> None:
    per_day = Counter((p.client_id, p.ts.date()) for p in month.payments)
    typical = [c for c, prof in month.profiles.items() if 1 <= prof.tx_per_day < 2]
    days = [START.date() + timedelta(days=d) for d in range(1, MONTH_DAYS - 1)]
    counts = Counter(per_day[(client, day)] for client in typical for day in days)
    assert counts[0] > 0
    assert sum(n for k, n in counts.items() if k >= 4) > 0


def test_amount_below_card_limit(month: Month) -> None:
    limits = {c.id: c.limit_kopecks for c in month.world.cards}
    spending = [p for p in month.payments if p.operation is not Operation.TRANSFER_IN]
    assert all(p.amount_kopecks < limits[p.card_id] for p in spending)


def test_outgoing_operation_follows_mcc(month: Month) -> None:
    for p in month.payments:
        if p.operation is not Operation.TRANSFER_IN:
            assert p.operation is outgoing_operation(p.mcc)
    assert {p.operation for p in month.payments} == set(Operation)


def test_every_client_gets_salary(month: Month) -> None:
    salaries = {
        p.client_id
        for p in month.payments
        if p.operation is Operation.TRANSFER_IN
        and p.counterparty_id == month.profiles[p.client_id].employer_id
        and p.amount_kopecks == month.profiles[p.client_id].salary_kopecks
    }
    assert salaries == {c.id for c in month.world.clients}


def test_honest_counterparties(month: Month) -> None:
    for p in month.payments:
        profile = month.profiles[p.client_id]
        if p.operation is Operation.TRANSFER_IN:
            assert p.counterparty_id is not None
        elif p.operation is Operation.TRANSFER_OUT:
            assert p.counterparty_id in profile.friends
        else:
            assert p.counterparty_id is None


def test_some_honest_incoming_from_strangers(month: Month) -> None:
    incoming = [p for p in month.payments if p.operation is Operation.TRANSFER_IN]
    known = {
        c.id: {*month.profiles[c.id].friends, month.profiles[c.id].employer_id}
        for c in month.world.clients
    }
    strangers = sum(p.counterparty_id not in known[p.client_id] for p in incoming)
    assert 0.15 <= strangers / len(incoming) <= 0.20


def test_histograms_count_every_payment(world: World, payments: list[Payment]) -> None:
    assert sum(hour_histogram(payments, world).values()) == len(payments)
    assert sum(amount_histogram(payments).values()) == len(payments)


def test_some_honest_spending_is_declined(month: Month) -> None:
    spending = [p for p in month.payments if p.operation is not Operation.TRANSFER_IN]
    declined = sum(p.status is PaymentStatus.DECLINED for p in spending)
    assert 0.5 * HONEST_DECLINE_RATE < declined / len(spending) < 2 * HONEST_DECLINE_RATE


def test_incoming_transfers_are_approved(month: Month) -> None:
    incoming = [p for p in month.payments if p.operation is Operation.TRANSFER_IN]
    assert all(p.status is PaymentStatus.APPROVED for p in incoming)


def test_status_depends_on_payment_id_only() -> None:
    ids = [uuid4() for _ in range(100)]
    assert [decide_status(i, 0.5) for i in ids] == [decide_status(i, 0.5) for i in ids]
    assert {decide_status(i, 0.0) for i in ids} == {PaymentStatus.APPROVED}
    assert {decide_status(i, 1.0) for i in ids} == {PaymentStatus.DECLINED}


@pytest.mark.parametrize("rate", [0.02, 0.3, 0.7])
def test_status_declines_the_asked_share(rate: float) -> None:
    ids = [uuid4() for _ in range(20_000)]
    declined = sum(decide_status(i, rate) is PaymentStatus.DECLINED for i in ids)
    assert abs(declined / len(ids) - rate) < 0.02


def test_decline_is_not_a_fraud_marker(month: Month) -> None:
    payments, labels = inject_fraud(
        stage_rng(42, "fraud"), month.world, month.payments, month.profiles, 0.01, START, MONTH_DAYS
    )
    fraud_ids = {label.payment_id for label in labels}
    declined = [p for p in payments if p.status is PaymentStatus.DECLINED]
    assert sum(p.id in fraud_ids for p in declined) < 0.1 * len(declined)
