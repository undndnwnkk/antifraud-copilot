import random
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from generator.catalog import COUNTRY_TIMEZONES, COUNTRY_WEIGHTS, HOME_COUNTRY, MCC
from generator.clock import local_to_utc, window_end
from generator.models import Card, Client, Merchant, Operation, Payment, PaymentStatus, World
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
P2P_MCC = "4829"
ATM_MCC = "6011"
FRIENDS = (3, 8)
SALARY_RUBLES = (40_000, 150_000)
SALARY_HOURS = (9, 18)
TRANSFERS_IN_PER_DAY = (0.03, 0.3)
TRANSFER_IN_RUBLES = 1_500
ONE_OFF_SENDER_SHARE = 0.23
HONEST_DECLINE_RATE = 0.02

_MCC_CODES: list[str] = list(MCC)
_MCC_WEIGHTS: list[int] = [info.weight for info in MCC.values()]


class ClientProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    tx_per_day: float
    fav_mccs: tuple[str, ...]
    fav_merchants: tuple[UUID, ...]
    active_hours: tuple[int, int]
    amount_scale: float
    friends: tuple[UUID, ...]
    employer_id: UUID
    salary_days: tuple[int, ...]
    salary_kopecks: int
    transfers_in_per_day: float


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
    amount_scale = rnd.uniform(0.5, 2)

    friend_cnt = rnd.randint(*FRIENDS)
    others = rnd.sample(world.clients, min(friend_cnt + 1, len(world.clients)))
    friends = [c.id for c in others if c.id != client.id][:friend_cnt]
    friends += [new_uuid(rnd) for _ in range(friend_cnt - len(friends))]

    payday = rnd.randint(1, 28)
    salary_days = (payday,) if rnd.random() < 0.4 else (payday % 14 + 1, payday % 14 + 16)
    monthly = rnd.uniform(*SALARY_RUBLES) * amount_scale
    salary_kopecks = int(round(monthly / len(salary_days), -3)) * 100

    return ClientProfile(
        tx_per_day=tx_per_day,
        fav_mccs=tuple(fav_mccs),
        fav_merchants=tuple(m.id for m in fav_merchants),
        active_hours=(rnd.randint(6, 10), rnd.randint(21, 23)),
        amount_scale=amount_scale,
        friends=tuple(friends),
        employer_id=new_uuid(rnd),
        salary_days=salary_days,
        salary_kopecks=salary_kopecks,
        transfers_in_per_day=rnd.uniform(*TRANSFERS_IN_PER_DAY),
    )


def outgoing_operation(mcc: str) -> Operation:
    if mcc == ATM_MCC:
        return Operation.CASH_WITHDRAWAL
    if mcc == P2P_MCC:
        return Operation.TRANSFER_OUT
    return Operation.PURCHASE


def decide_status(payment_id: UUID, decline_rate: float) -> PaymentStatus:
    """Derived from the payment id, so it draws nothing from the generator's random stream."""
    declined = random.Random(payment_id.int).random() < decline_rate
    return PaymentStatus.DECLINED if declined else PaymentStatus.APPROVED


def transfer_in(
    rnd: random.Random,
    client: Client,
    card: Card,
    channel: Merchant,
    sender_id: UUID,
    amount_kopecks: int,
    ts: datetime,
) -> Payment:
    return Payment(
        id=new_uuid(rnd),
        ts=ts,
        client_id=client.id,
        card_id=card.id,
        merchant_id=channel.id,
        device_id=None,
        operation=Operation.TRANSFER_IN,
        status=PaymentStatus.APPROVED,
        counterparty_id=sender_id,
        amount_kopecks=amount_kopecks,
        currency=CURRENCY,
        country=channel.country,
        mcc=channel.mcc,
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
            day_payments: list[Payment] = []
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
                day_payments.append(_make_payment(rnd, client, profile, merchant, client_cards, ts))

            if (start.date() + timedelta(days=day)).day in profile.salary_days:
                hour = rnd.randint(*SALARY_HOURS)
                ts = local_to_utc(start, day, hour, rnd.randint(0, 59), client.timezone)
                channel = rnd.choice(home_by_mcc[P2P_MCC])
                card = rnd.choice(client_cards)
                day_payments.append(
                    transfer_in(
                        rnd, client, card, channel, profile.employer_id, profile.salary_kopecks, ts
                    )
                )

            for _ in range(_poisson(rnd, profile.transfers_in_per_day)):
                hour = rnd.randint(*profile.active_hours)
                ts = local_to_utc(start, day, hour, rnd.randint(0, 59), client.timezone)
                amount = max(100, round(TRANSFER_IN_RUBLES * 100 * rnd.lognormvariate(0, 0.7)))
                channel = rnd.choice(home_by_mcc[P2P_MCC])
                if rnd.random() < ONE_OFF_SENDER_SHARE:
                    sender = new_uuid(rnd)
                else:
                    sender = rnd.choice(profile.friends)
                card = rnd.choice(client_cards)
                day_payments.append(transfer_in(rnd, client, card, channel, sender, amount, ts))

            payments.extend(p for p in day_payments if start <= p.ts < end)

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
    operation = outgoing_operation(merchant.mcc)
    recipient = rnd.choice(profile.friends) if operation is Operation.TRANSFER_OUT else None
    payment_id = new_uuid(rnd)
    return Payment(
        id=payment_id,
        ts=ts,
        client_id=client.id,
        card_id=card.id,
        merchant_id=merchant.id,
        device_id=client.device_id,
        operation=operation,
        status=decide_status(payment_id, HONEST_DECLINE_RATE),
        counterparty_id=recipient,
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
