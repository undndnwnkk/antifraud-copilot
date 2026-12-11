import random
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import NamedTuple
from uuid import UUID

from generator.behavior import CURRENCY, ClientProfile, group_by
from generator.catalog import HOME_COUNTRY, MCC
from generator.clock import local_to_utc
from generator.models import Card, Client, FraudLabel, FraudScenario, Merchant, Payment, World
from generator.world import new_uuid


class WorldIndex(NamedTuple):
    cards_by_client: dict[UUID, list[Card]]
    merchants_by_category: dict[str, list[Merchant]]


def index_world(world: World) -> WorldIndex:
    return WorldIndex(
        cards_by_client=group_by(world.cards, lambda c: c.client_id),
        merchants_by_category=group_by(world.merchants, lambda m: MCC[m.mcc].category),
    )


def merchants_by_category(index: WorldIndex, *categories: str) -> list[Merchant]:
    return [m for category in categories for m in index.merchants_by_category.get(category, [])]


def make_fraud_payment(
    rnd: random.Random,
    client: Client,
    card: Card,
    merchant: Merchant,
    device_id: UUID,
    amount_kopecks: int,
    ts: datetime,
) -> Payment:
    return Payment(
        id=new_uuid(rnd),
        ts=ts,
        client_id=client.id,
        card_id=card.id,
        merchant_id=merchant.id,
        device_id=device_id,
        amount_kopecks=amount_kopecks,
        currency=CURRENCY,
        country=merchant.country,
        mcc=merchant.mcc,
    )


def card_testing(
    rnd: random.Random,
    client: Client,
    profile: ClientProfile,
    index: WorldIndex,
    start: datetime,
    day: int,
) -> list[Payment]:
    fraud_time = local_to_utc(
        start, day, rnd.randint(0, 5), rnd.randint(0, 59), timezone=client.timezone
    )
    card = rnd.choice(index.cards_by_client[client.id])
    device_id = new_uuid(rnd)
    merchants_for_start = merchants_by_category(index, "subscriptions", "games")
    merchants_for_final = merchants_by_category(index, "electronics")

    n = rnd.randint(5, 15)
    cur_time = fraud_time
    payments: list[Payment] = []

    for _ in range(n):
        merchant = rnd.choice(merchants_for_start)
        amount = rnd.randint(1000, 10_000)
        payment = make_fraud_payment(rnd, client, card, merchant, device_id, amount, cur_time)
        payments.append(payment)
        cur_time = cur_time + timedelta(seconds=rnd.randint(30, 90))

    merchant = rnd.choice(merchants_for_final)
    amount = rnd.randint(20_000, min(80_000, _headroom_rubles(card))) * 100
    payment = make_fraud_payment(rnd, client, card, merchant, device_id, amount, cur_time)
    payments.append(payment)
    return payments


def ato(
    rnd: random.Random,
    client: Client,
    profile: ClientProfile,
    index: WorldIndex,
    start: datetime,
    day: int,
) -> list[Payment]:
    payments: list[Payment] = []
    fraud_time = local_to_utc(start, day, rnd.randint(2, 5), rnd.randint(0, 59), client.timezone)
    device_id = new_uuid(rnd)
    card = _roomiest_card(index, client)

    n = rnd.randint(2, 4)
    merchants = merchants_by_category(index, "p2p_transfer", "crypto")

    fav_checks = [MCC[mcc].avg_check_kopecks for mcc in profile.fav_mccs]
    avg_check = sum(fav_checks) / len(fav_checks) * profile.amount_scale

    for _ in range(n):
        merchant = rnd.choice(merchants)
        amount = round(avg_check * rnd.uniform(10, 30))
        if amount > _headroom_rubles(card) * 100:
            amount = round(card.limit_kopecks * rnd.uniform(0.5, 0.95))
        payment = make_fraud_payment(rnd, client, card, merchant, device_id, amount, fraud_time)
        payments.append(payment)
        fraud_time += timedelta(minutes=rnd.randint(2, 10))

    return payments


def money_mule(
    rnd: random.Random,
    client: Client,
    profile: ClientProfile,
    index: WorldIndex,
    start: datetime,
    day: int,
) -> list[Payment]:
    card = _roomiest_card(index, client)
    hour = rnd.randint(profile.active_hours[0], profile.active_hours[1])
    incoming_time = local_to_utc(start, day, hour, rnd.randint(0, 59), client.timezone)

    p2p = [m for m in merchants_by_category(index, "p2p_transfer") if m.country == HOME_COUNTRY]
    headroom = _headroom_rubles(card)
    amount = rnd.randint(min(50_000, headroom), min(300_000, headroom)) * 100
    incoming = make_fraud_payment(
        rnd, client, card, rnd.choice(p2p), client.device_id, amount, incoming_time
    )
    real_amount = incoming.amount_kopecks

    cash_out = merchants_by_category(index, "atm", "crypto")
    home_out = [m for m in cash_out if m.country == HOME_COUNTRY]
    abroad_out = [m for m in cash_out if m.country != HOME_COUNTRY and m.mcc != "6011"]

    k = rnd.randint(3, 6)
    n_abroad = rnd.randint(1, k - 1)

    weights = [rnd.uniform(0.5, 1.5) for _ in range(k)]
    total_weight = sum(weights)
    parts = [round(real_amount * w / total_weight) for w in weights[:-1]]
    parts.append(real_amount - sum(parts))

    payments = [incoming]
    cur_time = incoming_time
    for i in range(k):
        cur_time += timedelta(minutes=rnd.randint(10, 20))
        merchant = rnd.choice(abroad_out if i >= k - n_abroad else home_out)
        payments.append(
            make_fraud_payment(rnd, client, card, merchant, client.device_id, parts[i], cur_time)
        )

    return payments


def _roomiest_card(index: WorldIndex, client: Client) -> Card:
    return max(index.cards_by_client[client.id], key=lambda c: c.limit_kopecks)


def _headroom_rubles(card: Card) -> int:
    return card.limit_kopecks * 95 // 100 // 100


ScenarioFn = Callable[
    [random.Random, Client, ClientProfile, WorldIndex, datetime, int], list[Payment]
]

SCENARIO_WEIGHTS: dict[FraudScenario, int] = {
    FraudScenario.CARD_TESTING: 40,
    FraudScenario.ATO: 35,
    FraudScenario.MONEY_MULE: 25,
}

SCENARIO_FUNCTIONS: dict[FraudScenario, ScenarioFn] = {
    FraudScenario.CARD_TESTING: card_testing,
    FraudScenario.ATO: ato,
    FraudScenario.MONEY_MULE: money_mule,
}


def inject_fraud(
    rnd: random.Random,
    world: World,
    payments: list[Payment],
    profiles: dict[UUID, ClientProfile],
    victim_rate: float,
    start: datetime,
    days: int,
) -> tuple[list[Payment], list[FraudLabel]]:
    n = max(1, int(len(world.clients) * victim_rate))
    index = index_world(world)
    victims = rnd.sample(world.clients, n)

    fraud_payments: list[Payment] = []
    labels: list[FraudLabel] = []

    for victim in victims:
        scenario = rnd.choices(list(SCENARIO_WEIGHTS), weights=list(SCENARIO_WEIGHTS.values()))[0]
        day = rnd.randint(1, days - 2)
        episode = SCENARIO_FUNCTIONS[scenario](rnd, victim, profiles[victim.id], index, start, day)
        case_id = new_uuid(rnd)
        labels.extend(
            FraudLabel(payment_id=p.id, scenario=scenario, case_id=case_id, client_id=victim.id)
            for p in episode
        )
        fraud_payments.extend(episode)

    all_payments = sorted(payments + fraud_payments, key=lambda p: p.ts)
    return all_payments, labels
