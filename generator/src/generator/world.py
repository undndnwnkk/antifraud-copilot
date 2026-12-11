import random
from datetime import date, timedelta
from uuid import UUID

from generator.catalog import (
    CARD_LIMITS_KOPECKS,
    CITIES,
    COUNTRY_WEIGHTS,
    DEVICE_WEIGHTS,
    MCC,
    STORE_NAMES,
)
from generator.models import Card, Client, Device, Merchant, World

BASE_DATE = date(2026, 1, 1)
CLIENTS_PER_MERCHANT = 20

_MCC_WEIGHTS: dict[str, int] = {code: info.weight for code, info in MCC.items()}


def build_world(seed: int, n_clients: int) -> World:
    rnd = random.Random(seed)
    merchants = _make_merchants(rnd, n_clients)
    clients: list[Client] = []
    cards: list[Card] = []
    devices: list[Device] = []
    for _ in range(n_clients):
        device = _make_device(rnd)
        devices.append(device)
        client = _make_client(rnd, device.id)
        clients.append(client)
        cards.extend(_make_card(rnd, client.id) for _ in range(rnd.randint(1, 3)))

    return World(
        clients=tuple(clients),
        cards=tuple(cards),
        merchants=tuple(merchants),
        devices=tuple(devices),
    )


def _make_merchants(rnd: random.Random, n_clients: int) -> list[Merchant]:
    n_extra = max(0, n_clients // CLIENTS_PER_MERCHANT - len(MCC))
    mccs = [*MCC, *(_weighted_choice(rnd, _MCC_WEIGHTS) for _ in range(n_extra))]
    return [_make_merchant(rnd, mcc) for mcc in mccs]


def _make_merchant(rnd: random.Random, mcc: str) -> Merchant:
    name = f"{rnd.choice(STORE_NAMES[MCC[mcc].category])} #{rnd.randint(1, 999)}"
    return Merchant(
        id=_new_uuid(rnd),
        name=name,
        mcc=mcc,
        country=_weighted_choice(rnd, COUNTRY_WEIGHTS),
    )


def _make_device(rnd: random.Random) -> Device:
    return Device(id=_new_uuid(rnd), type=_weighted_choice(rnd, DEVICE_WEIGHTS))


def _make_client(rnd: random.Random, device_id: UUID) -> Client:
    country = _weighted_choice(rnd, COUNTRY_WEIGHTS)
    return Client(
        id=_new_uuid(rnd),
        country=country,
        city=rnd.choice(CITIES[country]),
        registration_date=BASE_DATE - timedelta(days=rnd.randint(30, 1500)),
        device_id=device_id,
    )


def _make_card(rnd: random.Random, client_id: UUID) -> Card:
    return Card(
        id=_new_uuid(rnd),
        client_id=client_id,
        last4=f"{rnd.randint(0, 9999):04d}",
        limit_kopecks=rnd.choice(CARD_LIMITS_KOPECKS),
    )


def _new_uuid(rnd: random.Random) -> UUID:
    return UUID(int=rnd.getrandbits(128))


def _weighted_choice[T](rnd: random.Random, weights: dict[T, int]) -> T:
    return rnd.choices(list(weights), weights=list(weights.values()))[0]
