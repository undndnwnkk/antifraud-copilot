import logging
from collections.abc import Callable
from typing import Any, NotRequired, TypedDict
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from agent.case import Case, Decision
from agent.loop import EventSink, Investigation, LoopEvent
from agent.store import CaseStore
from agent.tools.registry import describe_validation_error

type Investigator = Callable[[Case, EventSink], Investigation]
type Remember = Callable[[Case, Investigation | None, Decision], None]

INVESTIGATE = "investigate"
SAVE_INVESTIGATION = "save_investigation"
HUMAN_REVIEW = "human_review"
RECORD_DECISION = "record_decision"
REMEMBER_CASE = "remember_case"

log = logging.getLogger(__name__)


class ReviewState(TypedDict):
    case_id: str
    investigation: NotRequired[dict[str, Any]]
    decision: NotRequired[dict[str, Any]]


def review_request(investigation: Investigation, error: str | None) -> dict[str, Any]:
    return {
        "case_id": str(investigation.case_id),
        "status": investigation.status,
        "failure": investigation.failure,
        "dossier": investigation.dossier.model_dump(mode="json") if investigation.dossier else None,
        "expects": Decision.model_json_schema(),
        "error": error,
    }


def build_graph(
    store: CaseStore,
    investigator: Investigator,
    checkpointer: BaseCheckpointSaver[Any],
    remember: Remember | None = None,
) -> CompiledStateGraph[ReviewState, None, ReviewState, ReviewState]:
    def investigate_case(state: ReviewState) -> dict[str, Any]:
        case = store.get_case(UUID(state["case_id"]))
        writer = get_stream_writer()

        def forward(event: LoopEvent) -> None:
            writer(event.model_dump(mode="json"))

        investigation = investigator(case, forward)
        return {"investigation": investigation.model_dump(mode="json")}

    def save_investigation(state: ReviewState) -> dict[str, Any]:
        store.save_investigation(Investigation.model_validate(state["investigation"]))
        return {}

    def human_review(state: ReviewState) -> dict[str, Any]:
        investigation = Investigation.model_validate(state["investigation"])
        error: str | None = None
        while True:
            answer = interrupt(review_request(investigation, error))
            try:
                decision = Decision.model_validate(answer)
            except ValidationError as err:
                error = f"invalid decision: {describe_validation_error(err)}"
                continue
            return {"decision": decision.model_dump(mode="json")}

    def record_decision(state: ReviewState) -> dict[str, Any]:
        decision = Decision.model_validate(state["decision"])
        store.record_decision(UUID(state["case_id"]), decision)
        return {}

    def remember_case(state: ReviewState) -> dict[str, Any]:
        if remember is None:
            return {}
        case_id = UUID(state["case_id"])
        try:
            remember(
                store.get_case(case_id),
                store.get_investigation(case_id),
                Decision.model_validate(state["decision"]),
            )
        except Exception:
            log.exception("case %s was decided but not added to case memory", case_id)
        return {}

    graph = StateGraph(ReviewState)
    graph.add_node(INVESTIGATE, investigate_case)
    graph.add_node(SAVE_INVESTIGATION, save_investigation)
    graph.add_node(HUMAN_REVIEW, human_review)
    graph.add_node(RECORD_DECISION, record_decision)
    graph.add_node(REMEMBER_CASE, remember_case)
    graph.add_edge(START, INVESTIGATE)
    graph.add_edge(INVESTIGATE, SAVE_INVESTIGATION)
    graph.add_edge(SAVE_INVESTIGATION, HUMAN_REVIEW)
    graph.add_edge(HUMAN_REVIEW, RECORD_DECISION)
    graph.add_edge(RECORD_DECISION, REMEMBER_CASE)
    graph.add_edge(REMEMBER_CASE, END)
    return graph.compile(checkpointer=checkpointer)


def thread_config(case_id: UUID) -> RunnableConfig:
    return {"configurable": {"thread_id": str(case_id)}}
