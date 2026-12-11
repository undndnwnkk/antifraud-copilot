import subprocess
import sys
from collections import Counter
from uuid import UUID

import pytest
from pydantic import ValidationError

from generator.catalog import CASH_OUT_MCCS, HOME_CITIES, HOME_COUNTRY, MCC
from generator.models import Card
from generator.world import build_world


def test_same_seed_gives_same_world() -> None:
    assert build_world(42, 500) == build_world(42, 500)


def test_same_seed_gives_same_world_across_processes() -> None:
    code = "from generator.world import build_world; print(build_world(42, 200).model_dump_json())"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == build_world(42, 200).model_dump_json()


def test_different_seeds_give_different_worlds() -> None:
    assert build_world(1, 500) != build_world(2, 500)


def test_every_card_has_existing_client() -> None:
    world = build_world(42, 500)
    client_ids = {client.id for client in world.clients}
    assert all(card.client_id in client_ids for card in world.cards)


def test_every_client_has_one_to_three_cards() -> None:
    world = build_world(42, 500)
    cards_per_client = Counter(card.client_id for card in world.cards)
    assert all(1 <= cards_per_client[client.id] <= 3 for client in world.clients)


@pytest.mark.parametrize(
    ("n_clients", "n_merchants"),
    [
        (1, len(MCC) + len(CASH_OUT_MCCS)),
        (100, len(MCC) + len(CASH_OUT_MCCS)),
        (1000, 50),
        (2000, 100),
    ],
)
def test_merchant_count(n_clients: int, n_merchants: int) -> None:
    assert len(build_world(42, n_clients).merchants) == n_merchants


@pytest.mark.parametrize("n_clients", [1, 1000])
def test_all_mcc_present(n_clients: int) -> None:
    world = build_world(42, n_clients)
    assert {merchant.mcc for merchant in world.merchants} == set(MCC)


def test_card_limits_are_int() -> None:
    world = build_world(42, 500)
    assert all(type(card.limit_kopecks) is int for card in world.cards)


def test_card_rejects_float_limit() -> None:
    with pytest.raises(ValidationError):
        Card(id=UUID(int=1), client_id=UUID(int=2), last4="1234", limit_kopecks=100.0)


def test_clients_live_at_home() -> None:
    world = build_world(42, 500)
    assert all(c.country == HOME_COUNTRY for c in world.clients)
    assert all(HOME_CITIES[c.city].timezone == c.timezone for c in world.clients)


def test_every_mcc_has_home_merchant() -> None:
    world = build_world(42, 1)
    home = {m.mcc for m in world.merchants if m.country == HOME_COUNTRY}
    assert home == set(MCC)


def test_cash_out_merchants_exist_abroad() -> None:
    world = build_world(42, 1)
    abroad = {m.mcc for m in world.merchants if m.country != HOME_COUNTRY}
    assert set(CASH_OUT_MCCS) <= abroad
