from collections.abc import Callable, Mapping, Sequence
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from clickhouse_connect.driver.client import Client
from confluent_kafka import KafkaError, Message, Producer
from pydantic import BaseModel, ConfigDict, Field

from generator.models import FraudLabel, Payment
from generator.sink import (
    ClickHouseSettings,
    Stored,
    count_rows,
    get_clickhouse_client,
    labels_table,
    truncate,
    write_labels,
)

PAYMENTS_TOPIC = "payments"
FLUSH_TIMEOUT_SECONDS = 60.0


class KafkaSettings(BaseModel):
    model_config = ConfigDict(frozen=True, validate_by_name=True, validate_by_alias=True)

    brokers: str = Field(default="localhost:9092", min_length=1, validation_alias="KAFKA_BROKERS")

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "KafkaSettings":
        value = env.get("KAFKA_BROKERS", "").strip()
        return cls.model_validate({"KAFKA_BROKERS": value} if value else {})


class PaymentEvent(Payment):
    client_timezone: str


class KafkaDeliveryError(RuntimeError):
    pass


type DeliveryCallback = Callable[[KafkaError | None, Message[bytes, bytes]], None]


class Producing(Protocol):
    def produce(
        self, topic: str, *, value: str, key: str, on_delivery: DeliveryCallback
    ) -> None: ...

    def poll(self, timeout: float = -1) -> int: ...

    def flush(self, timeout: float = -1) -> int: ...


def make_producer(settings: KafkaSettings) -> Producer:
    return Producer(
        {
            "bootstrap.servers": settings.brokers,
            "enable.idempotence": True,
            "acks": "all",
            "linger.ms": 20,
            "compression.type": "zstd",
            "partitioner": "murmur2_random",
            "broker.address.family": "v4",
        }
    )


def payment_events(
    payments: Sequence[Payment], timezones: Mapping[UUID, str]
) -> list[PaymentEvent]:
    ordered = sorted(payments, key=lambda p: p.ts)
    return [PaymentEvent(**p.model_dump(), client_timezone=timezones[p.client_id]) for p in ordered]


def send_payments(
    producer: Producing,
    events: Sequence[PaymentEvent],
    topic: str = PAYMENTS_TOPIC,
    flush_timeout: float = FLUSH_TIMEOUT_SECONDS,
) -> int:
    delivered = 0
    failures: list[str] = []

    def on_delivery(err: KafkaError | None, _msg: "Message[bytes, bytes]") -> None:
        nonlocal delivered
        if err is None:
            delivered += 1
        elif len(failures) < 5:
            failures.append(str(err))

    for event in events:
        while True:
            try:
                producer.produce(
                    topic,
                    value=event.model_dump_json(),
                    key=str(event.client_id),
                    on_delivery=on_delivery,
                )
                break
            except BufferError:
                producer.poll(0.5)
        producer.poll(0)
    left = producer.flush(flush_timeout)
    if left or failures:
        raise KafkaDeliveryError(
            f"{len(events) - delivered} of {len(events)} payments not delivered"
            + (f", {left} still queued" if left else "")
            + (f": {'; '.join(failures)}" if failures else "")
        )
    return delivered


class KafkaSink:
    def __init__(self, producer: Producing, client: Client, truth_database: str) -> None:
        self._producer = producer
        self._client = client
        self._truth_database = truth_database

    @classmethod
    def connect(cls, kafka: KafkaSettings, clickhouse: ClickHouseSettings) -> Self:
        return cls(
            make_producer(kafka), get_clickhouse_client(clickhouse), clickhouse.truth_database
        )

    def write(
        self,
        payments: Sequence[Payment],
        labels: Sequence[FraudLabel],
        timezones: Mapping[UUID, str],
    ) -> Stored:
        events = payment_events(payments, timezones)
        truncate(self._client, self._truth_database)
        write_labels(self._client, labels, self._truth_database)
        sent = send_payments(self._producer, events)
        return Stored(sent, count_rows(self._client, labels_table(self._truth_database)))

    def close(self) -> None:
        self._producer.flush(FLUSH_TIMEOUT_SECONDS)
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
