import random
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from generator.catalog import MCC
from generator.clock import add_time
from generator.models import Card, Client, Merchant, Payment, World
from generator.world import new_uuid

TX_PER_DAY_BUCKETS: dict[tuple[float, float], int] = {
    (0.5, 1.0): 15,
    (1.0, 2.0): 60,
    (2.0, 5.0): 25,
}
FAV_MERCHANT_SHARE = 0.8
OFF_HOURS_SHARE = 0.03
CURRENCY = "RUB"

_MCC_CODES: list[str] = list(MCC)
_MCC_WEIGHTS: list[int] = [info.weight for info in MCC.values()]


class ClientProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    tx_per_day: float
    fav_mccs: tuple[str, ...]
    fav_merchants: tuple[UUID, ...]
    active_hours: tuple[int, int]
    amount_scale: float


def make_profile(rnd: random.Random, client: Client, world: World) -> ClientProfile:
    low, high = rnd.choices(list(TX_PER_DAY_BUCKETS), weights=list(TX_PER_DAY_BUCKETS.values()))[0]
    tx_per_day = rnd.uniform(low, high)

    mcc_cnt = rnd.randint(3, 5)
    fav_mccs: list[str] = []
    while len(fav_mccs) < mcc_cnt:
        mcc = rnd.choices(_MCC_CODES, weights=_MCC_WEIGHTS)[0]
        if mcc not in fav_mccs:
            fav_mccs.append(mcc)

    candidates = [m for m in world.merchants if m.mcc in fav_mccs]
    domestic = [m for m in candidates if m.country == client.country]
    foreign = [m for m in candidates if m.country != client.country]
    merchant_cnt = rnd.randint(5, 15)
    fav_merchants = rnd.sample(domestic, min(merchant_cnt, len(domestic)))
    fav_merchants += rnd.sample(foreign, min(merchant_cnt - len(fav_merchants), len(foreign)))

    return ClientProfile(
        tx_per_day=tx_per_day,
        fav_mccs=tuple(fav_mccs),
        fav_merchants=tuple(m.id for m in fav_merchants),
        active_hours=(rnd.randint(6, 10), rnd.randint(21, 23)),
        amount_scale=rnd.uniform(0.5, 2),
    )


def generate_payments(
    rnd: random.Random, world: World, start: datetime, days: int
) -> tuple[list[Payment], dict[UUID, ClientProfile]]:
    cards_by_client = _cards_by_client(world.cards)
    merchants_by_id = {m.id: m for m in world.merchants}
    merchants_by_mcc = _merchants_by_mcc(world.merchants)
    payments: list[Payment] = []
    profiles: dict[UUID, ClientProfile] = {}

    for client in world.clients:
        profile = make_profile(rnd, client, world)
        profiles[client.id] = profile
        client_cards = cards_by_client[client.id]
        whole = int(profile.tx_per_day)
        fraction = profile.tx_per_day - whole

        for day in range(days):
            n = whole + (1 if rnd.random() < fraction else 0)
            for _ in range(n):
                if rnd.random() < FAV_MERCHANT_SHARE:
                    merchant = merchants_by_id[rnd.choice(profile.fav_merchants)]
                else:
                    merchant = rnd.choice(merchants_by_mcc[rnd.choice(profile.fav_mccs)])
                ts = add_time(start, day, _pick_hour(rnd, profile), rnd.randint(0, 59))
                payments.append(_make_payment(rnd, client, profile, merchant, client_cards, ts))

    payments.sort(key=lambda p: p.ts)
    return payments, profiles


def _make_payment(
    rnd: random.Random,
    client: Client,
    profile: ClientProfile,
    merchant: Merchant,
    client_cards: list[Card],
    ts: datetime,
) -> Payment:
    avg_check = MCC[merchant.mcc].avg_check_kopecks
    amount = int(avg_check * profile.amount_scale * rnd.lognormvariate(0, 0.5))
    return Payment(
        id=new_uuid(rnd),
        ts=ts,
        client_id=client.id,
        card_id=rnd.choice(client_cards).id,
        merchant_id=merchant.id,
        device_id=client.device_id,
        amount_kopecks=max(1, amount),
        currency=CURRENCY,
        country=merchant.country,
        mcc=merchant.mcc,
    )


def _pick_hour(rnd: random.Random, profile: ClientProfile) -> int:
    first, last = profile.active_hours
    if rnd.random() < OFF_HOURS_SHARE:
        return rnd.choice([h for h in range(24) if not first <= h <= last])
    return rnd.randint(first, last)


def _cards_by_client(cards: tuple[Card, ...]) -> dict[UUID, list[Card]]:
    res: dict[UUID, list[Card]] = {}
    for card in cards:
        res.setdefault(card.client_id, []).append(card)
    return res


def _merchants_by_mcc(merchants: tuple[Merchant, ...]) -> dict[str, list[Merchant]]:
    res: dict[str, list[Merchant]] = {}
    for merchant in merchants:
        res.setdefault(merchant.mcc, []).append(merchant)
    return res
