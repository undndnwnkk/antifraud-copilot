from collections import defaultdict
from datetime import timedelta
from itertools import pairwise
from typing import NamedTuple
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from generator.behavior import ClientProfile, generate_payments, make_profile
from generator.catalog import HOME_COUNTRY
from generator.clock import START, window_end
from generator.fraud_report import episodes_by_scenario, summary
from generator.models import (
    Card,
    FraudLabel,
    FraudScenario,
    Operation,
    Payment,
    PaymentStatus,
    World,
)
from generator.scenarios import card_testing, index_world, inject_fraud
from generator.world import build_world, stage_rng

DAYS = 10
VICTIM_RATE = 0.2


class Month(NamedTuple):
    world: World
    honest: list[Payment]
    profiles: dict[UUID, ClientProfile]


class Injected(NamedTuple):
    payments: list[Payment]
    labels: list[FraudLabel]
    episodes: dict[tuple[FraudScenario, UUID], list[Payment]]


@pytest.fixture(scope="module")
def month() -> Month:
    world = build_world(42, 200)
    return Month(world, *generate_payments(stage_rng(42, "payments"), world, START, DAYS))


@pytest.fixture(scope="module")
def injected(month: Month) -> Injected:
    payments, labels = inject_fraud(
        stage_rng(42, "fraud"), month.world, month.honest, month.profiles, VICTIM_RATE, START, DAYS
    )
    by_id = {p.id: p for p in payments}
    episodes: dict[tuple[FraudScenario, UUID], list[Payment]] = defaultdict(list)
    for label in labels:
        episodes[(label.scenario, label.case_id)].append(by_id[label.payment_id])
    for episode in episodes.values():
        episode.sort(key=lambda p: p.ts)
    return Injected(payments, labels, dict(episodes))


def _episodes(injected: Injected, scenario: FraudScenario) -> list[list[Payment]]:
    return [eps for (sc, _), eps in injected.episodes.items() if sc == scenario]


def test_same_seed_gives_same_payments_and_labels(month: Month) -> None:
    def run() -> tuple[list[Payment], list[FraudLabel]]:
        return inject_fraud(
            stage_rng(7, "fraud"), month.world, month.honest, month.profiles, 0.05, START, DAYS
        )

    assert run() == run()


def test_honest_payments_are_not_mutated(month: Month, injected: Injected) -> None:
    assert len(injected.payments) == len(month.honest) + len(injected.labels)
    assert {p.id for p in month.honest} <= {p.id for p in injected.payments}


def test_every_label_points_to_payment(injected: Injected) -> None:
    ids = {p.id for p in injected.payments}
    assert all(label.payment_id in ids for label in injected.labels)
    assert len({label.payment_id for label in injected.labels}) == len(injected.labels)


def test_case_has_single_client(injected: Injected) -> None:
    clients: dict[UUID, set[UUID]] = defaultdict(set)
    for label in injected.labels:
        clients[label.case_id].add(label.client_id)
    assert all(len(ids) == 1 for ids in clients.values())
    for (_, case_id), episode in injected.episodes.items():
        assert {p.client_id for p in episode} == clients[case_id]


def test_all_scenarios_occur(injected: Injected) -> None:
    assert set(episodes_by_scenario(injected.labels)) == set(FraudScenario)


def test_payments_sorted_and_inside_window(injected: Injected) -> None:
    end = window_end(START, DAYS)
    assert all(a.ts <= b.ts for a, b in pairwise(injected.payments))
    assert all(START <= p.ts < end for p in injected.payments)


def test_amounts_positive_int_within_card_limit(month: Month, injected: Injected) -> None:
    limits = {c.id: c.limit_kopecks for c in month.world.cards}
    for p in injected.payments:
        assert type(p.amount_kopecks) is int
        assert p.amount_kopecks > 0
        if p.operation is not Operation.TRANSFER_IN:
            assert p.amount_kopecks < limits[p.card_id]


def test_incoming_transfer_is_not_a_fraud_marker(injected: Injected) -> None:
    fraud_ids = {label.payment_id for label in injected.labels}
    incoming = [p for p in injected.payments if p.operation is Operation.TRANSFER_IN]
    fraud_incoming = [p for p in incoming if p.id in fraud_ids]
    assert fraud_incoming
    assert len(fraud_incoming) < len(incoming) * 0.1


def test_ato_uses_unknown_device_at_night(month: Month, injected: Injected) -> None:
    known = {d.id for d in month.world.devices}
    timezones = {c.id: c.timezone for c in month.world.clients}
    for episode in _episodes(injected, FraudScenario.ATO):
        assert 2 <= len(episode) <= 4
        assert len({p.device_id for p in episode}) == 1
        assert episode[0].device_id not in known
        first = episode[0].ts.astimezone(ZoneInfo(timezones[episode[0].client_id]))
        assert 2 <= first.hour <= 5
        assert all(p.mcc in {"4829", "6051"} for p in episode)
        transfers = [p for p in episode if p.operation is Operation.TRANSFER_OUT]
        assert all(p.mcc == "4829" for p in transfers)
        assert len({p.counterparty_id for p in transfers}) <= 1
        friends = month.profiles[episode[0].client_id].friends
        assert all(p.counterparty_id not in friends for p in transfers)


def test_card_testing_ends_with_largest_payment(month: Month, injected: Injected) -> None:
    known = {d.id for d in month.world.devices}
    for episode in _episodes(injected, FraudScenario.CARD_TESTING):
        *small, final = episode
        assert 5 <= len(small) <= 15
        assert final.amount_kopecks > max(p.amount_kopecks for p in small)
        assert final.mcc == "5732"
        assert episode[0].device_id not in known
        assert all(
            timedelta(seconds=30) <= b.ts - a.ts <= timedelta(seconds=90)
            for a, b in pairwise(episode)
        )


def test_money_mule_cashes_out_incoming(month: Month, injected: Injected) -> None:
    devices = {c.id: c.device_id for c in month.world.clients}
    for episode in _episodes(injected, FraudScenario.MONEY_MULE):
        incoming = [p for p in episode if p.operation is Operation.TRANSFER_IN]
        outs = [p for p in episode if p.operation is not Operation.TRANSFER_IN]
        assert episode[: len(incoming)] == incoming
        assert 2 <= len(incoming) <= 5
        assert 3 <= len(outs) <= 6
        profile = month.profiles[episode[0].client_id]
        senders = {p.counterparty_id for p in incoming}
        assert len(senders) == len(incoming)
        assert senders.isdisjoint({*profile.friends, profile.employer_id})
        assert all(p.device_id is None and p.mcc == "4829" for p in incoming)
        assert sum(p.amount_kopecks for p in outs) == sum(p.amount_kopecks for p in incoming)
        assert all(p.mcc in {"6011", "6051"} for p in outs)
        assert all(p.operation is Operation.CASH_WITHDRAWAL for p in outs if p.mcc == "6011")
        assert any(p.country != HOME_COUNTRY for p in outs)
        assert all(p.mcc == "6051" for p in outs if p.country != HOME_COUNTRY)
        assert outs[-1].ts - incoming[-1].ts <= timedelta(hours=2)
        assert all(p.device_id == devices[p.client_id] for p in outs)


def test_victim_rate_sets_victim_share(month: Month) -> None:
    _, labels = inject_fraud(
        stage_rng(1, "fraud"), month.world, month.honest, month.profiles, 0.1, START, DAYS
    )
    victims = {label.client_id for label in labels}
    assert len(victims) == int(len(month.world.clients) * 0.1)


def test_at_least_one_victim(month: Month) -> None:
    _, labels = inject_fraud(
        stage_rng(1, "fraud"), month.world, month.honest, month.profiles, 0.0001, START, DAYS
    )
    assert len({label.case_id for label in labels}) == 1


def test_summary_counts_episodes(injected: Injected) -> None:
    lines = summary(injected.payments, injected.labels).splitlines()
    assert lines[0].startswith("payments: ")
    assert f"fraud: {len(injected.labels)} " in lines[0]
    assert sum(episodes_by_scenario(injected.labels).values()) == len(injected.episodes)


def test_ids_are_unique_across_stages(month: Month, injected: Injected) -> None:
    world = month.world
    ids = [p.id for p in injected.payments]
    ids += [c.id for c in world.clients] + [c.id for c in world.cards]
    ids += [m.id for m in world.merchants] + [d.id for d in world.devices]
    assert len(ids) == len(set(ids))


def test_card_testing_fits_small_card_limit(month: Month) -> None:
    client = month.world.clients[0]
    small = Card(id=UUID(int=1), client_id=client.id, last4="0001", limit_kopecks=15_000_00)
    index = index_world(month.world)
    index.cards_by_client[client.id] = [small]
    rnd = stage_rng(1, "fraud")
    profile = make_profile(rnd, client, month.world)
    *probes, final = card_testing(rnd, client, profile, index, START, 3)
    assert max(p.amount_kopecks for p in probes) < final.amount_kopecks < small.limit_kopecks


def test_card_testing_is_mostly_declined_but_the_final_purchase_goes_through(
    injected: Injected,
) -> None:
    episodes = _episodes(injected, FraudScenario.CARD_TESTING)
    probes = [p for episode in episodes for p in episode[:-1]]
    declined = sum(p.status is PaymentStatus.DECLINED for p in probes)
    assert declined > len(probes) / 2
    assert all(episode[-1].status is PaymentStatus.APPROVED for episode in episodes)


def test_ato_and_money_mule_payments_are_approved(injected: Injected) -> None:
    for scenario in (FraudScenario.ATO, FraudScenario.MONEY_MULE):
        for episode in _episodes(injected, scenario):
            assert all(p.status is PaymentStatus.APPROVED for p in episode)
