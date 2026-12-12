"""Rule-based alerts: a stand-in for scoring until phase 6.

Rules see payments only, never fraud labels: labels are used solely to measure recall.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from generator.models import FraudLabel, FraudScenario, Operation, Payment

ALERTS_PATH = Path("data/alerts.jsonl")
SPIKE_FACTOR = 5
SPIKE_MIN_HISTORY = 5
NIGHT_HOURS = range(0, 6)
BURST_SIZE = 5
BURST_WINDOW = timedelta(minutes=10)


class Rule(StrEnum):
    AMOUNT_SPIKE = "amount_spike"
    NEW_DEVICE_AT_NIGHT = "new_device_at_night"
    BURST = "burst"


class Alert(BaseModel):
    model_config = ConfigDict(frozen=True)

    alert_id: UUID
    payment_id: UUID
    client_id: UUID
    ts: datetime
    rule: Rule


class Recall(NamedTuple):
    caught: int
    total: int


class Precision(NamedTuple):
    on_fraud: int
    total: int


def detect(payments: Iterable[Payment], timezones: Mapping[UUID, str]) -> list[Alert]:
    """Runs every rule over each client's payments in time order.

    timezones maps client_id to the client's home timezone, used to tell night from day.
    """
    by_client: dict[UUID, list[Payment]] = defaultdict(list)
    for payment in payments:
        by_client[payment.client_id].append(payment)

    alerts: list[Alert] = []
    for client_id, history in by_client.items():
        history.sort(key=lambda p: p.ts)
        alerts.extend(_client_alerts(history, ZoneInfo(timezones[client_id])))
    alerts.sort(key=lambda a: (a.ts, a.payment_id, a.rule))
    return alerts


def alert_precision(alerts: Iterable[Alert], labels: Iterable[FraudLabel]) -> Precision:
    """Share of alerts raised on fraud payments: the number the agent is there to improve."""
    fraud_ids = {label.payment_id for label in labels}
    flags = [alert.payment_id in fraud_ids for alert in alerts]
    return Precision(on_fraud=sum(flags), total=len(flags))


def episode_recall(
    alerts: Iterable[Alert], labels: Iterable[FraudLabel]
) -> dict[FraudScenario, Recall]:
    """An episode (case_id) counts as caught when any of its payments raised an alert."""
    flagged = {alert.payment_id for alert in alerts}
    scenario_of: dict[UUID, FraudScenario] = {}
    caught: set[UUID] = set()
    for label in labels:
        scenario_of[label.case_id] = label.scenario
        if label.payment_id in flagged:
            caught.add(label.case_id)

    totals: dict[FraudScenario, list[int]] = {scenario: [0, 0] for scenario in FraudScenario}
    for case_id, scenario in scenario_of.items():
        totals[scenario][0] += case_id in caught
        totals[scenario][1] += 1
    return {scenario: Recall(*counts) for scenario, counts in totals.items()}


def write_alerts(alerts: Iterable[Alert], path: Path) -> int:
    """Writes alerts as JSON Lines, replacing the file. Returns the number written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with path.open("w", encoding="utf-8") as out:
        for alert in alerts:
            out.write(alert.model_dump_json() + "\n")
            written += 1
    return written


def _client_alerts(history: Sequence[Payment], zone: ZoneInfo) -> Iterator[Alert]:
    spent_total = 0
    spent_count = 0
    devices: set[UUID] = set()
    recent: deque[datetime] = deque()

    for payment in history:
        outgoing = payment.operation is not Operation.TRANSFER_IN

        # Integer form of amount > SPIKE_FACTOR * average, to keep money out of floats.
        if (
            outgoing
            and spent_count >= SPIKE_MIN_HISTORY
            and payment.amount_kopecks * spent_count > SPIKE_FACTOR * spent_total
        ):
            yield _alert(payment, Rule.AMOUNT_SPIKE)

        if payment.device_id is not None:
            unseen = bool(devices) and payment.device_id not in devices
            if unseen and payment.ts.astimezone(zone).hour in NIGHT_HOURS:
                yield _alert(payment, Rule.NEW_DEVICE_AT_NIGHT)
            devices.add(payment.device_id)

        recent.append(payment.ts)
        while recent[0] <= payment.ts - BURST_WINDOW:
            recent.popleft()
        if len(recent) > BURST_SIZE:
            yield _alert(payment, Rule.BURST)

        if outgoing:
            spent_total += payment.amount_kopecks
            spent_count += 1


def _alert(payment: Payment, rule: Rule) -> Alert:
    return Alert(
        alert_id=uuid5(payment.id, rule),
        payment_id=payment.id,
        client_id=payment.client_id,
        ts=payment.ts,
        rule=rule,
    )
