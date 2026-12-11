import random
from datetime import date, timedelta
from uuid import UUID

from generator.catalog import (
    CARD_LIMITS_KOPECKS,
    CASH_OUT_MCCS,
    COUNTRY_WEIGHTS,
    DEVICE_WEIGHTS,
    HOME_CITIES,
    HOME_COUNTRY,
    MCC,
    STORE_NAMES,
)
from generator.models import Card, Client, Device, Merchant, World

BASE_DATE = date(2026, 1, 1)
CLIENTS_PER_MERCHANT = 20

_MCC_WEIGHTS: dict[str, int] = {code: info.weight for code, info in MCC.items()}
_CITY_WEIGHTS: dict[str, int] = {name: city.weight for name, city in HOME_CITIES.items()}
_ABROAD_WEIGHTS: dict[str, int] = {c: w for c, w in COUNTRY_WEIGHTS.items() if c != HOME_COUNTRY}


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
    n_extra = max(0, n_clients // CLIENTS_PER_MERCHANT - len(MCC) - len(CASH_OUT_MCCS))
    home = [_make_merchant(rnd, mcc, HOME_COUNTRY) for mcc in MCC]
    abroad = [
        _make_merchant(rnd, mcc, _weighted_choice(rnd, _ABROAD_WEIGHTS)) for mcc in CASH_OUT_MCCS
    ]
    extra = [
        _make_merchant(
            rnd, _weighted_choice(rnd, _MCC_WEIGHTS), _weighted_choice(rnd, COUNTRY_WEIGHTS)
        )
        for _ in range(n_extra)
    ]
    return home + abroad + extra


def _make_merchant(rnd: random.Random, mcc: str, country: str) -> Merchant:
    name = f"{rnd.choice(STORE_NAMES[MCC[mcc].category])} #{rnd.randint(1, 999)}"
    return Merchant(id=new_uuid(rnd), name=name, mcc=mcc, country=country)


def _make_device(rnd: random.Random) -> Device:
    return Device(id=new_uuid(rnd), type=_weighted_choice(rnd, DEVICE_WEIGHTS))


def _make_client(rnd: random.Random, device_id: UUID) -> Client:
    city = _weighted_choice(rnd, _CITY_WEIGHTS)
    return Client(
        id=new_uuid(rnd),
        country=HOME_COUNTRY,
        city=city,
        timezone=HOME_CITIES[city].timezone,
        registration_date=BASE_DATE - timedelta(days=rnd.randint(30, 1500)),
        device_id=device_id,
    )


def _make_card(rnd: random.Random, client_id: UUID) -> Card:
    return Card(
        id=new_uuid(rnd),
        client_id=client_id,
        last4=f"{rnd.randint(0, 9999):04d}",
        limit_kopecks=rnd.choice(CARD_LIMITS_KOPECKS),
    )


def stage_rng(seed: int, stage: str) -> random.Random:
    return random.Random(f"{seed}:{stage}")


def new_uuid(rnd: random.Random) -> UUID:
    return UUID(int=rnd.getrandbits(128))


def _weighted_choice[T](rnd: random.Random, weights: dict[T, int]) -> T:
    return rnd.choices(list(weights), weights=list(weights.values()))[0]
