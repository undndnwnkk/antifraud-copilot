import logging
import time
from collections.abc import Callable
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from confluent_kafka import Consumer, KafkaException, Message
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, ValidationError

from agent.case_api import CaseApiError, DecisionDetails
from agent.graph import Remember, ReviewState, thread_config
from agent.store import CaseAlreadyDecidedError, CaseNotFoundError, CaseStore

CASE_EVENTS_TOPIC = "case-events"
INVESTIGATION_REQUESTED = "case.investigation_requested"
DECIDED = "case.decided"

log = logging.getLogger(__name__)


class CaseEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    type: str
    case_id: UUID
    requested_by: str | None = None
    decision: DecisionDetails | None = None


class Outcome(StrEnum):
    INVESTIGATED = "investigated"
    REMEMBERED = "remembered"
    SKIPPED = "skipped"
    OUT_OF_BUDGET = "out_of_budget"


class EventSource(Protocol):
    def poll(self, timeout: float) -> Message | None: ...

    def commit(self, message: Message) -> None: ...

    def close(self) -> None: ...


type ReviewGraph = CompiledStateGraph[ReviewState, None, ReviewState, ReviewState]


class Worker:
    def __init__(
        self,
        store: CaseStore,
        graph: ReviewGraph,
        checkpointer: BaseCheckpointSaver[Any],
        remember: Remember,
        max_investigations: int,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._store = store
        self._graph = graph
        self._checkpointer = checkpointer
        self._remember_case = remember
        self._left = max_investigations
        self._attempts = attempts
        self._sleep = sleep
        self.investigated = 0

    def handle(self, event: CaseEvent) -> Outcome:
        if event.type == INVESTIGATION_REQUESTED:
            return self._investigate(event.case_id)
        if event.type == DECIDED and event.decision is not None:
            return self._remember(event.case_id, event.decision)
        return Outcome.SKIPPED

    def _investigate(self, case_id: UUID) -> Outcome:
        store = self._store
        if store.get_decision(case_id) is not None:
            log.info("case %s is already decided, investigation skipped", case_id)
            return Outcome.SKIPPED
        if self._left <= 0:
            return Outcome.OUT_OF_BUDGET
        self._left -= 1
        config = thread_config(case_id)
        if self._graph.get_state(config).values:
            self._checkpointer.delete_thread(str(case_id))
        self._graph.invoke({"case_id": str(case_id)}, config)
        self.investigated += 1
        investigation = store.get_investigation(case_id)
        log.info(
            "case %s investigated: %s %s",
            case_id,
            investigation.status if investigation else "missing",
            investigation.dossier.recommendation if investigation and investigation.dossier else "",
        )
        return Outcome.INVESTIGATED

    def _remember(self, case_id: UUID, details: DecisionDetails) -> Outcome:
        decision = details.to_decision()
        config = thread_config(case_id)
        log.info("case %s decided: %s by %s", case_id, decision.action, decision.analyst)
        if self._graph.get_state(config).interrupts:
            self._graph.invoke(Command(resume=decision.model_dump(mode="json")), config)
            return Outcome.REMEMBERED
        store = self._store
        try:
            self._remember_case(store.get_case(case_id), store.get_investigation(case_id), decision)
        except Exception:
            log.exception("case %s was decided but not added to case memory", case_id)
        return Outcome.REMEMBERED

    def handle_with_retries(self, event: CaseEvent) -> Outcome:
        for attempt in range(1, self._attempts + 1):
            try:
                return self.handle(event)
            except (CaseNotFoundError, CaseAlreadyDecidedError) as err:
                log.warning("%s for case %s skipped: %s", event.type, event.case_id, err)
                return Outcome.SKIPPED
            except CaseApiError as err:
                if attempt == self._attempts:
                    log.error("%s for case %s failed: %s", event.type, event.case_id, err)
                    return Outcome.SKIPPED
                log.warning(
                    "%s for case %s, attempt %d: %s", event.type, event.case_id, attempt, err
                )
                self._sleep(2.0**attempt)
        return Outcome.SKIPPED

    def run(self, source: EventSource, stopped: Callable[[], bool]) -> None:
        while not stopped():
            message = source.poll(1.0)
            if message is None:
                continue
            if message.error() is not None:
                log.warning("kafka: %s", message.error())
                continue
            try:
                event = CaseEvent.model_validate_json(message.value() or b"")
            except ValidationError as err:
                log.warning("unreadable case event at offset %s skipped: %s", message.offset(), err)
                source.commit(message)
                continue
            outcome = self.handle_with_retries(event)
            if outcome is Outcome.OUT_OF_BUDGET:
                log.warning(
                    "investigation budget of this run is used up (%d); case %s stays queued "
                    "and is picked up by the next run",
                    self.investigated,
                    event.case_id,
                )
                return
            source.commit(message)


class KafkaEvents:
    def __init__(self, consumer: Consumer) -> None:
        self._consumer = consumer

    def poll(self, timeout: float) -> Message | None:
        return self._consumer.poll(timeout)

    def commit(self, message: Message) -> None:
        self._consumer.commit(message=message, asynchronous=False)

    def close(self) -> None:
        self._consumer.close()


def make_consumer(brokers: str, group: str) -> KafkaEvents:
    consumer = Consumer(
        {
            "bootstrap.servers": brokers,
            "group.id": group,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "broker.address.family": "v4",
            "max.poll.interval.ms": 1_800_000,
        }
    )
    try:
        consumer.subscribe([CASE_EVENTS_TOPIC])
    except KafkaException:
        consumer.close()
        raise
    return KafkaEvents(consumer)
