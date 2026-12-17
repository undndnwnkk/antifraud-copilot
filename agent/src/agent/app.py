import logging
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from typing import Any
from uuid import UUID

import httpx
import psycopg
from clickhouse_connect.driver.client import Client
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph.state import CompiledStateGraph

from agent.case import Case, Decision
from agent.ch import connect
from agent.config import Settings
from agent.graph import Investigator, ReviewState, build_graph, thread_config
from agent.llm.base import LLMProvider
from agent.llm.factory import make_provider
from agent.loop import Budget, EventSink, Investigation, investigate
from agent.rag.embeddings import EmbeddingError, OllamaEmbedder
from agent.rag.indexer import case_memory, remember_case
from agent.rag.store import (
    CaseHit,
    PgKnowledgeIndex,
    PgKnowledgeSearch,
    PolicyHit,
    connect_knowledge,
)
from agent.store import FixtureCaseStore
from agent.tools.base import Tool
from agent.tools.knowledge import SearchPoliciesTool, SearchSimilarCasesTool
from agent.tools.registry import ClickHouseRunner, Registry

CHECKPOINTS_FILE = "checkpoints.sqlite"

log = logging.getLogger(__name__)

type PgConnection = psycopg.Connection[dict[str, object]]


class Lazy[T]:
    def __init__(self, open_: Callable[[], T], close: Callable[[T], None]) -> None:
        self._open = open_
        self._close = close
        self._value: T | None = None

    def get(self) -> T:
        if self._value is None:
            self._value = self._open()
        return self._value

    def close(self) -> None:
        if self._value is not None:
            self._close(self._value)
            self._value = None


def connect_clickhouse(settings: Settings) -> Client:
    return connect(
        settings.ch_url,
        settings.ch_agent_user,
        settings.ch_agent_password,
        connect_timeout=settings.ch_connect_timeout_seconds,
        send_receive_timeout=settings.ch_send_receive_timeout_seconds,
    )


def lazy_clickhouse(settings: Settings) -> Lazy[Client]:
    return Lazy(lambda: connect_clickhouse(settings), lambda client: client.close())


def make_store(settings: Settings) -> FixtureCaseStore:
    return FixtureCaseStore(settings.case_alerts_path, settings.case_state_dir)


class LazyKnowledgeSearch:
    def __init__(self, conn: Lazy[PgConnection]) -> None:
        self._conn = conn

    def search_policies(self, vector: Sequence[float], limit: int) -> list[PolicyHit]:
        return PgKnowledgeSearch(self._conn.get()).search_policies(vector, limit)

    def search_cases(
        self, vector: Sequence[float], limit: int, exclude_case_id: UUID | None
    ) -> list[CaseHit]:
        return PgKnowledgeSearch(self._conn.get()).search_cases(vector, limit, exclude_case_id)


def knowledge_connection(settings: Settings, writer: bool) -> Lazy[PgConnection]:
    user = settings.knowledge_db_user if writer else settings.knowledge_ro_user
    password = settings.knowledge_db_password if writer else settings.knowledge_ro_password
    return Lazy(
        lambda: connect_knowledge(
            settings.knowledge_url,
            user,
            password,
            connect_timeout=settings.knowledge_connect_timeout_seconds,
            statement_timeout_ms=settings.knowledge_statement_timeout_ms,
        ),
        lambda conn: conn.close(),
    )


class Knowledge:
    def __init__(self, settings: Settings) -> None:
        self._http = httpx.Client(
            base_url=settings.ollama_url, timeout=settings.embed_timeout_seconds
        )
        self.embedder = OllamaEmbedder(self._http, settings.embed_model)
        self._reader = knowledge_connection(settings, writer=False)
        self._writer = knowledge_connection(settings, writer=True)

    def tools(self) -> list[Tool]:
        search = LazyKnowledgeSearch(self._reader)
        return [
            SearchPoliciesTool(self.embedder, search),
            SearchSimilarCasesTool(self.embedder, search),
        ]

    def search(self) -> LazyKnowledgeSearch:
        return LazyKnowledgeSearch(self._reader)

    def index(self) -> PgKnowledgeIndex:
        return PgKnowledgeIndex(self._writer.get())

    def remember(self, case: Case, investigation: Investigation | None, decision: Decision) -> None:
        try:
            remember_case(case_memory(case, investigation, decision), self.embedder, self.index())
        except (EmbeddingError, psycopg.Error) as err:
            log.warning("case %s not added to case memory: %s", case.case_id, err)

    def close(self) -> None:
        self._reader.close()
        self._writer.close()
        self._http.close()


@contextmanager
def open_knowledge(settings: Settings) -> Iterator[Knowledge]:
    knowledge = Knowledge(settings)
    try:
        yield knowledge
    finally:
        knowledge.close()


def make_investigator(
    settings: Settings,
    client: Client | Lazy[Client],
    provider: LLMProvider,
    extra_tools: Sequence[Tool] = (),
) -> Investigator:
    budget = Budget(max_steps=settings.agent_max_steps, max_seconds=settings.agent_max_seconds)

    def run(case: Case, on_event: EventSink) -> Investigation:
        connected = client.get() if isinstance(client, Lazy) else client
        registry = Registry(
            ClickHouseRunner(connected),
            case.scope(),
            max_calls=settings.agent_max_tool_calls,
            extra_tools=extra_tools,
        )
        return investigate(case, provider, registry, budget, on_event)

    return run


type ReviewGraph = CompiledStateGraph[ReviewState, None, ReviewState, ReviewState]


class App:
    def __init__(
        self,
        settings: Settings,
        store: FixtureCaseStore,
        graph: ReviewGraph,
        knowledge: Knowledge,
    ) -> None:
        self.settings = settings
        self.store = store
        self.graph = graph
        self.knowledge = knowledge


@contextmanager
def open_app(settings: Settings) -> Iterator[App]:
    settings.case_state_dir.mkdir(parents=True, exist_ok=True)
    client = lazy_clickhouse(settings)
    try:
        with (
            open_knowledge(settings) as knowledge,
            closing(
                sqlite3.connect(settings.case_state_dir / CHECKPOINTS_FILE, check_same_thread=False)
            ) as conn,
        ):
            store = make_store(settings)
            investigator = make_investigator(
                settings, client, make_provider(settings), knowledge.tools()
            )
            graph = build_graph(store, investigator, SqliteSaver(conn), knowledge.remember)
            yield App(settings=settings, store=store, graph=graph, knowledge=knowledge)
    finally:
        client.close()


def pending_review(app: App, case_id: UUID) -> dict[str, Any] | None:
    state = app.graph.get_state(thread_config(case_id))
    if not state.interrupts:
        return None
    value = state.interrupts[0].value
    return value if isinstance(value, dict) else None
