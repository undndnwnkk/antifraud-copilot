from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from confluent_kafka import KafkaError

from generator.kafka_sink import (
    DeliveryCallback,
    KafkaDeliveryError,
    KafkaSettings,
    PaymentEvent,
    payment_events,
    send_payments,
)
from generator.models import Operation, Payment, PaymentStatus

START = datetime(2026, 11, 1, tzinfo=UTC)


def payment(client: UUID, minutes: int) -> Payment:
    return Payment(
        id=uuid4(),
        ts=START + timedelta(minutes=minutes),
        client_id=client,
        card_id=uuid4(),
        merchant_id=uuid4(),
        device_id=None,
        operation=Operation.PURCHASE,
        status=PaymentStatus.APPROVED,
        counterparty_id=None,
        amount_kopecks=12_345,
        currency="RUB",
        country="RU",
        mcc="5411",
    )


class FakeProducer:
    def __init__(self, fail: bool = False, full_once: bool = False) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self._pending: list[DeliveryCallback] = []
        self._fail = fail
        self._full_once = full_once
        self.polls = 0

    def produce(self, topic: str, *, value: str, key: str, on_delivery: DeliveryCallback) -> None:
        if self._full_once:
            self._full_once = False
            raise BufferError("queue full")
        self.sent.append((topic, key, value))
        self._pending.append(on_delivery)

    def poll(self, timeout: float = -1) -> int:
        self.polls += 1
        return 0

    def flush(self, timeout: float = -1) -> int:
        error = KafkaError(KafkaError._MSG_TIMED_OUT) if self._fail else None
        for callback in self._pending:
            callback(error, None)  # type: ignore[arg-type]
        self._pending.clear()
        return 0


def test_events_are_in_time_order_and_carry_the_timezone() -> None:
    first, second = uuid4(), uuid4()
    late, early = payment(first, 30), payment(second, 10)
    events = payment_events([late, early], {first: "Europe/Moscow", second: "Asia/Vladivostok"})
    assert [e.id for e in events] == [early.id, late.id]
    assert events[0].client_timezone == "Asia/Vladivostok"


def test_send_keys_by_client_and_counts_deliveries() -> None:
    client = uuid4()
    events = payment_events([payment(client, 0), payment(client, 1)], {client: "Europe/Moscow"})
    producer = FakeProducer(full_once=True)
    assert send_payments(producer, events) == 2
    assert {key for _, key, _ in producer.sent} == {str(client)}
    assert {topic for topic, _, _ in producer.sent} == {"payments"}
    body = PaymentEvent.model_validate_json(producer.sent[0][2])
    assert body.amount_kopecks == 12_345
    assert '"amount_kopecks":12345' in producer.sent[0][2]
    assert producer.polls >= 3


def test_failed_deliveries_raise() -> None:
    client = uuid4()
    events = payment_events([payment(client, 0)], {client: "Europe/Moscow"})
    with pytest.raises(KafkaDeliveryError, match="1 of 1 payments not delivered"):
        send_payments(FakeProducer(fail=True), events)


def test_brokers_from_env() -> None:
    assert KafkaSettings.from_env({}).brokers == "localhost:9092"
    assert KafkaSettings.from_env({"KAFKA_BROKERS": " kafka:29092 "}).brokers == "kafka:29092"
