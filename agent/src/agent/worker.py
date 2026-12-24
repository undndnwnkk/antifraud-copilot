import logging
import threading
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from confluent_kafka import Consumer, KafkaException, Message
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, ValidationError

from agent.case_api import CaseApiError, CaseRefusedError, DecisionDetails
from agent.graph import SAVE_INVESTIGATION, Remember, ReviewState, thread_config
from agent.llm.base import Usage
from agent.loop import Investigation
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
    RETRY_LATER = "retry_later"


STOPS = {Outcome.OUT_OF_BUDGET, Outcome.RETRY_LATER}


class RetryLaterError(RuntimeError):
    pass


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
        status_of: Callable[[UUID], str],
        max_investigations: int,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        on_spend: Callable[[], None] = lambda: None,
        check_data: Callable[[], None] = lambda: None,
    ) -> None:
        self._store = store
        self._graph = graph
        self._checkpointer = checkpointer
        self._remember_case = remember
        self._status_of = status_of
        self._on_spend = on_spend
        self._check_data = check_data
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
        status = self._status_of(case_id)
        if status != "queued":
            log.info("case %s is %s, not queued: investigation request skipped", case_id, status)
            return Outcome.SKIPPED
        state = self._graph.get_state(thread_config(case_id))
        if state.next == (SAVE_INVESTIGATION,):
            log.info("case %s: storing the investigation of an earlier run", case_id)
            self._run_graph(case_id, None)
        else:
            if self._left <= 0:
                return Outcome.OUT_OF_BUDGET
            try:
                self._check_data()
            except Exception as err:
                raise RetryLaterError(f"case {case_id}: no data to investigate: {err}") from err
            self._left -= 1
            self._on_spend()
            if state.values:
                self._checkpointer.delete_thread(str(case_id))
            self._run_graph(case_id, {"case_id": str(case_id)})
        self.investigated += 1
        investigation = self._store.get_investigation(case_id)
        log.info(
            "case %s investigated: %s %s",
            case_id,
            investigation.status if investigation else "missing",
            investigation.dossier.recommendation if investigation and investigation.dossier else "",
        )
        return Outcome.INVESTIGATED

    def _run_graph(self, case_id: UUID, start: ReviewState | None) -> None:
        config = thread_config(case_id)
        try:
            self._with_retries(
                case_id,
                lambda attempt: self._graph.invoke(start if attempt == 0 else None, config),
            )
        except RetryLaterError:
            raise
        except (CaseNotFoundError, CaseAlreadyDecidedError):
            self._checkpointer.delete_thread(str(case_id))
            raise
        except CaseRefusedError as err:
            log.error("case %s: %s", case_id, err)
            self._store_failure(case_id, f"case-api refused the investigation: {err}")
        except Exception as err:
            log.exception("case %s: the investigation crashed", case_id)
            self._store_failure(case_id, f"the agent crashed: {type(err).__name__}")

    def _with_retries(self, case_id: UUID, work: Callable[[int], object]) -> None:
        for attempt in range(self._attempts + 1):
            try:
                work(attempt)
                return
            except CaseRefusedError:
                raise
            except CaseApiError as err:
                if attempt == self._attempts:
                    raise RetryLaterError(
                        f"case {case_id}: the investigation is not stored: {err}"
                    ) from err
                log.warning("case %s: case-api failed (%s), retrying", case_id, err)
                self._sleep(2.0 ** (attempt + 1))

    def _store_failure(self, case_id: UUID, failure: str) -> None:
        done = self._graph.get_state(thread_config(case_id)).values.get("investigation")
        paid = Investigation.model_validate(done) if done else None
        failed = Investigation(
            case_id=case_id,
            status="failed",
            dossier=None,
            failure=failure,
            model=(paid.model if paid else "") or "unknown",
            steps=paid.steps if paid else 0,
            tool_calls=[],
            results=[],
            usage=paid.usage if paid else Usage(),
            cost_nano_usd=paid.cost_nano_usd if paid else None,
            elapsed_ms=paid.elapsed_ms if paid else 0,
        )
        self._with_retries(case_id, lambda _: self._store.save_investigation(failed))
        self._checkpointer.delete_thread(str(case_id))

    def _remember(self, case_id: UUID, details: DecisionDetails) -> Outcome:
        decision = self._store.get_decision(case_id)
        if decision is None:
            log.warning("case.decided for %s, but case-api holds no decision: skipped", case_id)
            return Outcome.SKIPPED
        if decision.action != details.action:
            log.warning(
                "case.decided for %s says %s, case-api holds %s: using case-api",
                case_id,
                details.action,
                decision.action,
            )
        log.info("case %s decided: %s by %s", case_id, decision.action, decision.analyst)
        config = thread_config(case_id)
        if self._graph.get_state(config).interrupts:
            self._graph.invoke(Command(resume=decision.model_dump(mode="json")), config)
            return Outcome.REMEMBERED
        try:
            self._remember_case(
                self._store.get_case(case_id), self._store.get_investigation(case_id), decision
            )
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
            except RetryLaterError as err:
                log.error("%s", err)
                return Outcome.RETRY_LATER
            except CaseRefusedError as err:
                log.error("%s for case %s skipped: %s", event.type, event.case_id, err)
                return Outcome.SKIPPED
            except CaseApiError as err:
                if attempt == self._attempts:
                    log.error("%s for case %s failed: %s", event.type, event.case_id, err)
                    return Outcome.RETRY_LATER
                log.warning(
                    "%s for case %s, attempt %d: %s", event.type, event.case_id, attempt, err
                )
                self._sleep(2.0**attempt)
            except Exception:
                log.exception("%s for case %s skipped", event.type, event.case_id)
                return Outcome.SKIPPED
        return Outcome.SKIPPED

    def run(
        self,
        source: EventSource,
        stopped: Callable[[], bool],
        heartbeat: Callable[[], None] = lambda: None,
    ) -> Outcome | None:
        while not stopped():
            heartbeat()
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
            if outcome in STOPS:
                return outcome
            source.commit(message)
        return None


class SpentBudget:
    def __init__(self, path: Path) -> None:
        self._path = path

    def spent(self) -> int:
        try:
            return int(self._path.read_text().strip() or "0")
        except FileNotFoundError:
            return 0

    def add(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(str(self.spent() + 1))
        tmp.replace(self._path)


class Heartbeat:
    def __init__(self, path: Path, interval: float = 15.0) -> None:
        self._path = path
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, name="heartbeat", daemon=True)

    def _beat(self) -> None:
        while True:
            self._path.touch()
            if self._stop.wait(self._interval):
                return

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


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
