import random
from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from generator.catalog import COUNTRY_TIMEZONES, COUNTRY_WEIGHTS, HOME_COUNTRY, MCC
from generator.clock import local_to_utc, window_end
from generator.models import Card, Client, Merchant, Payment, World
from generator.world import new_uuid

TX_PER_DAY_BUCKETS: dict[tuple[float, float], int] = {
    (0.5, 1.0): 15,
    (1.0, 2.0): 60,
    (2.0, 5.0): 25,
}
FAV_MERCHANT_SHARE = 0.8
OFF_HOURS_SHARE = 0.03
TRIP_START_PER_DAY = 0.007
TRIP_DAYS = (3, 7)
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

    candidates = [m for m in world.merchants if m.mcc in fav_mccs and m.country == client.country]
    merchant_cnt = min(rnd.randint(5, 15), len(candidates))
    fav_merchants = rnd.sample(candidates, merchant_cnt)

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
    end = window_end(start, days)
    cards_by_client = group_by(world.cards, lambda c: c.client_id)
    merchants_by_id = {m.id: m for m in world.merchants}
    home = [m for m in world.merchants if m.country == HOME_COUNTRY]
    home_by_mcc = group_by(home, lambda m: m.mcc)
    abroad_by_country = group_by(
        [m for m in world.merchants if m.country != HOME_COUNTRY], lambda m: m.country
    )
    trip_weights = {c: w for c, w in COUNTRY_WEIGHTS.items() if c in abroad_by_country}
    payments: list[Payment] = []
    profiles: dict[UUID, ClientProfile] = {}

    for client in world.clients:
        profile = make_profile(rnd, client, world)
        profiles[client.id] = profile
        client_cards = cards_by_client[client.id]
        trips = _plan_trips(rnd, days, trip_weights)

        for day in range(-1, days + 1):
            trip_country = trips.get(day)
            timezone = COUNTRY_TIMEZONES[trip_country] if trip_country else client.timezone
            for _ in range(_poisson(rnd, profile.tx_per_day)):
                if trip_country:
                    merchant = rnd.choice(abroad_by_country[trip_country])
                elif rnd.random() < FAV_MERCHANT_SHARE:
                    merchant = merchants_by_id[rnd.choice(profile.fav_merchants)]
                else:
                    merchant = rnd.choice(home_by_mcc[rnd.choice(profile.fav_mccs)])
                hour = _pick_hour(rnd, profile)
                ts = local_to_utc(start, day, hour, rnd.randint(0, 59), timezone)
                payment = _make_payment(rnd, client, profile, merchant, client_cards, ts)
                if start <= ts < end:
                    payments.append(payment)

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
    avg_check = MCC[merchant.mcc].avg_check_kopecks * profile.amount_scale
    max_limit = max(c.limit_kopecks for c in client_cards)
    amount = max(1, round(avg_check * rnd.lognormvariate(0, 0.5)))
    while amount >= max_limit:
        amount = max(1, round(avg_check * rnd.lognormvariate(0, 0.5)))
    card = rnd.choice([c for c in client_cards if c.limit_kopecks > amount])
    return Payment(
        id=new_uuid(rnd),
        ts=ts,
        client_id=client.id,
        card_id=card.id,
        merchant_id=merchant.id,
        device_id=client.device_id,
        amount_kopecks=amount,
        currency=CURRENCY,
        country=merchant.country,
        mcc=merchant.mcc,
    )


def _poisson(rnd: random.Random, rate: float) -> int:
    count = 0
    elapsed = rnd.expovariate(rate)
    while elapsed < 1:
        count += 1
        elapsed += rnd.expovariate(rate)
    return count


def _plan_trips(rnd: random.Random, days: int, weights: dict[str, int]) -> dict[int, str]:
    trips: dict[int, str] = {}
    if not weights:
        return trips
    day = -1
    while day <= days:
        if rnd.random() < TRIP_START_PER_DAY:
            country = rnd.choices(list(weights), weights=list(weights.values()))[0]
            length = rnd.randint(*TRIP_DAYS)
            trips.update(dict.fromkeys(range(day, day + length), country))
            day += length
        else:
            day += 1
    return trips


def _pick_hour(rnd: random.Random, profile: ClientProfile) -> int:
    first, last = profile.active_hours
    if rnd.random() < OFF_HOURS_SHARE:
        return rnd.choice([h for h in range(24) if not first <= h <= last])
    return rnd.randint(first, last)


def group_by[T, K](items: Sequence[T], key: Callable[[T], K]) -> dict[K, list[T]]:
    res: dict[K, list[T]] = {}
    for item in items:
        res.setdefault(key(item), []).append(item)
    return res
