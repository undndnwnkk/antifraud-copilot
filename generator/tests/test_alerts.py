import inspect
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from generator.alerts import (
    Alert,
    Precision,
    Recall,
    Rule,
    alert_precision,
    detect,
    episode_recall,
    write_alerts,
)
from generator.behavior import generate_payments
from generator.clock import START
from generator.models import FraudLabel, FraudScenario, Operation, Payment, PaymentStatus
from generator.scenarios import inject_fraud
from generator.world import build_world, stage_rng

CLIENT = uuid4()
HOME_DEVICE = uuid4()
TIMEZONES = {CLIENT: "Europe/Moscow"}
NOON_MSK = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
NIGHT_MSK = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)  # 03:00 in Moscow


def pay(
    ts: datetime,
    amount_kopecks: int = 100_000,
    device_id: UUID | None = HOME_DEVICE,
    operation: Operation = Operation.PURCHASE,
) -> Payment:
    return Payment(
        id=uuid4(),
        ts=ts,
        client_id=CLIENT,
        card_id=uuid4(),
        merchant_id=uuid4(),
        device_id=device_id,
        operation=operation,
        status=PaymentStatus.APPROVED,
        counterparty_id=None,
        amount_kopecks=amount_kopecks,
        currency="RUB",
        country="RU",
        mcc="5411",
    )


def daily(days: int, amount_kopecks: int = 100_000) -> list[Payment]:
    start = NOON_MSK - timedelta(days=days)
    return [pay(start + timedelta(days=i), amount_kopecks) for i in range(days)]


def rules(alerts: list[Alert], payment: Payment) -> set[Rule]:
    return {alert.rule for alert in alerts if alert.payment_id == payment.id}


def test_rules_never_see_labels() -> None:
    assert list(inspect.signature(detect).parameters) == ["payments", "timezones"]


def test_quiet_history_raises_nothing() -> None:
    assert detect(daily(30), TIMEZONES) == []


def test_amount_spike_over_five_averages() -> None:
    spike, just_below = pay(NOON_MSK, 500_001), pay(NOON_MSK + timedelta(hours=1), 500_000)
    alerts = detect([*daily(10), spike, just_below], TIMEZONES)
    assert rules(alerts, spike) == {Rule.AMOUNT_SPIKE}
    assert rules(alerts, just_below) == set()


def test_amount_spike_needs_history() -> None:
    big = pay(NOON_MSK, 10_000_000)
    assert detect([*daily(4), big], TIMEZONES) == []


def test_amount_spike_ignores_incoming_transfers() -> None:
    salary = pay(NOON_MSK, 10_000_000, device_id=None, operation=Operation.TRANSFER_IN)
    assert detect([*daily(10), salary], TIMEZONES) == []


@pytest.mark.parametrize(
    ("ts", "expected"),
    [(NIGHT_MSK, {Rule.NEW_DEVICE_AT_NIGHT}), (NOON_MSK, set())],
)
def test_new_device_at_night(ts: datetime, expected: set[Rule]) -> None:
    stranger = pay(ts, device_id=uuid4())
    assert rules(detect([*daily(10), stranger], TIMEZONES), stranger) == expected


def test_known_device_at_night_and_first_payment_are_fine() -> None:
    first = pay(NIGHT_MSK - timedelta(days=1), device_id=uuid4())
    known = pay(NIGHT_MSK, device_id=first.device_id)
    assert detect([first, known], TIMEZONES) == []


def test_burst_alerts_from_sixth_payment_in_ten_minutes() -> None:
    burst = [pay(NOON_MSK + timedelta(minutes=i), 1_000) for i in range(7)]
    alerts = detect(burst, TIMEZONES)
    assert [p.id for p in burst if Rule.BURST in rules(alerts, p)] == [p.id for p in burst[5:]]


def test_five_payments_or_a_slow_series_is_no_burst() -> None:
    five = [pay(NOON_MSK + timedelta(minutes=i)) for i in range(5)]
    slow = [pay(NOON_MSK + timedelta(hours=1, minutes=2 * i)) for i in range(6)]
    assert detect([*five, *slow], TIMEZONES) == []


def test_alert_ids_are_stable_across_runs() -> None:
    payments = [*daily(10), pay(NOON_MSK, 10_000_000)]
    assert detect(payments, TIMEZONES) == detect(payments, TIMEZONES)


def test_episode_recall_counts_episodes_with_any_alerted_payment() -> None:
    caught, missed = uuid4(), uuid4()
    labels = [
        FraudLabel(payment_id=uuid4(), scenario=FraudScenario.ATO, case_id=caught, client_id=CLIENT)
        for _ in range(3)
    ]
    labels.append(
        FraudLabel(payment_id=uuid4(), scenario=FraudScenario.ATO, case_id=missed, client_id=CLIENT)
    )
    alert = Alert(
        alert_id=uuid4(), payment_id=labels[1].payment_id, client_id=CLIENT, ts=NOON_MSK,
        rule=Rule.BURST,
    )  # fmt: skip

    recall = episode_recall([alert], labels)

    assert recall[FraudScenario.ATO] == Recall(caught=1, total=2)
    assert recall[FraudScenario.CARD_TESTING] == Recall(caught=0, total=0)


def test_write_alerts_as_json_lines(tmp_path: Path) -> None:
    alerts = detect([*daily(10), pay(NOON_MSK, 10_000_000)], TIMEZONES)
    path = tmp_path / "out" / "alerts.jsonl"

    assert write_alerts(alerts, path) == len(alerts) == 1

    lines = path.read_text().splitlines()
    assert [Alert.model_validate_json(line) for line in lines] == alerts
    assert '"rule":"amount_spike"' in lines[0]


def test_rules_catch_at_least_half_of_generated_episodes() -> None:
    world = build_world(42, 200)
    honest, profiles = generate_payments(stage_rng(42, "payments"), world, START, 10)
    payments, labels = inject_fraud(stage_rng(42, "fraud"), world, honest, profiles, 0.2, START, 10)

    recall = episode_recall(detect(payments, {c.id: c.timezone for c in world.clients}), labels)

    caught = sum(r.caught for r in recall.values())
    total = sum(r.total for r in recall.values())
    assert total > 0
    assert caught / total >= 0.5


def test_alert_precision_counts_alerts_on_fraud_payments() -> None:
    fraud, honest = pay(NOON_MSK), pay(NOON_MSK)
    label = FraudLabel(
        payment_id=fraud.id, scenario=FraudScenario.ATO, case_id=uuid4(), client_id=CLIENT
    )
    alerts = [
        Alert(alert_id=uuid4(), payment_id=p.id, client_id=CLIENT, ts=NOON_MSK, rule=rule)
        for p, rule in [(fraud, Rule.BURST), (fraud, Rule.AMOUNT_SPIKE), (honest, Rule.BURST)]
    ]

    assert alert_precision(alerts, [label]) == Precision(on_fraud=2, total=3)
    assert alert_precision([], [label]) == Precision(on_fraud=0, total=0)
