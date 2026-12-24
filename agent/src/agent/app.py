import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, closing, contextmanager
from typing import Any
from uuid import UUID

import httpx
import psycopg
from clickhouse_connect.driver.client import Client
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph.state import CompiledStateGraph
from pydantic import SecretStr

from agent.case import Case, Decision
from agent.case_api import ApiCaseStore, TokenSource
from agent.ch import connect
from agent.config import Settings
from agent.graph import Investigator, ReviewState, build_graph, thread_config
from agent.llm.base import LLMProvider
from agent.llm.factory import make_provider
from agent.loop import Budget, EventSink, Investigation, investigate
from agent.observability.setup import Observability, make_observability
from agent.rag.embeddings import OllamaEmbedder
from agent.rag.indexer import case_memory, remember_case
from agent.rag.store import (
    CaseHit,
    PgKnowledgeIndex,
    PgKnowledgeSearch,
    PolicyHit,
    connect_knowledge,
)
from agent.store import CaseStore, FixtureCaseStore
from agent.tools.base import Tool
from agent.tools.catalog import CATALOG, BoundSqlTool
from agent.tools.knowledge import SearchPoliciesTool, SearchSimilarCasesTool
from agent.tools.registry import ClickHouseRunner, registry_for

CHECKPOINTS_FILE = "checkpoints.sqlite"

type PgConnection = psycopg.Connection[dict[str, object]]


class Lazy[T]:
    def __init__(
        self,
        open_: Callable[[], T],
        close: Callable[[T], None],
        alive: Callable[[T], bool] = lambda _: True,
    ) -> None:
        self._open = open_
        self._close = close
        self._alive = alive
        self._value: T | None = None

    def get(self) -> T:
        if self._value is not None and not self._alive(self._value):
            self.close()
        if self._value is None:
            self._value = self._open()
        return self._value

    def close(self) -> None:
        value, self._value = self._value, None
        if value is not None:
            self._close(value)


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


def check_clickhouse(client: Lazy[Client]) -> None:
    if not client.get().ping():
        raise ConnectionError("ClickHouse does not answer")


def make_store(settings: Settings, stack: ExitStack) -> CaseStore:
    if settings.case_store == "fixtures":
        return FixtureCaseStore(settings.case_alerts_path, settings.case_state_dir)
    if settings.agent_client_secret is None:
        raise ValueError("AGENT_CLIENT_SECRET is required when CASE_STORE=api")
    http = stack.enter_context(
        httpx.Client(base_url=settings.case_api_url, timeout=settings.case_api_timeout_seconds)
    )
    tokens = TokenSource(
        http,
        settings.oidc_issuer.rstrip("/") + "/protocol/openid-connect/token",
        settings.agent_client_id,
        settings.agent_client_secret,
    )
    return ApiCaseStore(http, tokens)


class LazyKnowledgeSearch:
    def __init__(self, conn: Lazy[PgConnection]) -> None:
        self._conn = conn

    def search_policies(self, vector: Sequence[float], limit: int) -> list[PolicyHit]:
        return PgKnowledgeSearch(self._conn.get()).search_policies(vector, limit)

    def search_cases(
        self, vector: Sequence[float], limit: int, exclude_client_id: UUID
    ) -> list[CaseHit]:
        return PgKnowledgeSearch(self._conn.get()).search_cases(vector, limit, exclude_client_id)


def connection_alive(conn: PgConnection) -> bool:
    return not conn.closed and not conn.broken


def knowledge_connection(settings: Settings, user: str, password: SecretStr) -> Lazy[PgConnection]:
    return Lazy(
        lambda: connect_knowledge(
            settings.knowledge_url,
            user,
            password,
            connect_timeout=settings.knowledge_connect_timeout_seconds,
            statement_timeout_ms=settings.knowledge_statement_timeout_ms,
        ),
        lambda conn: conn.close(),
        connection_alive,
    )


class Knowledge:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._http = httpx.Client(base_url=settings.ollama_url)
        self.query_embedder = OllamaEmbedder(
            self._http,
            settings.embed_model,
            max_attempts=2,
            timeout_seconds=settings.embed_query_timeout_seconds,
        )
        self.index_embedder = OllamaEmbedder(
            self._http, settings.embed_model, timeout_seconds=settings.embed_timeout_seconds
        )
        self._reader = knowledge_connection(
            settings, settings.knowledge_ro_user, settings.knowledge_ro_password
        )
        self._memory = knowledge_connection(
            settings, settings.knowledge_memory_user, settings.knowledge_memory_password
        )
        self._owner: Lazy[PgConnection] | None = None

    def tools(self) -> list[Tool]:
        search = self.search()
        return [
            SearchPoliciesTool(self.query_embedder, search),
            SearchSimilarCasesTool(self.query_embedder, search),
        ]

    def search(self) -> LazyKnowledgeSearch:
        return LazyKnowledgeSearch(self._reader)

    def index(self) -> PgKnowledgeIndex:
        if self._owner is None:
            password = self._settings.knowledge_db_password
            if password is None:
                raise ValueError("indexing needs KNOWLEDGE_DB_PASSWORD, the knowledge owner")
            self._owner = knowledge_connection(
                self._settings, self._settings.knowledge_db_user, password
            )
        return PgKnowledgeIndex(self._owner.get())

    def remember(self, case: Case, investigation: Investigation | None, decision: Decision) -> None:
        remember_case(
            case_memory(case, investigation, decision),
            self.query_embedder,
            PgKnowledgeIndex(self._memory.get()),
        )

    def close(self) -> None:
        with ExitStack() as stack:
            stack.callback(self._http.close)
            stack.callback(self._memory.close)
            stack.callback(self._reader.close)
            if self._owner is not None:
                stack.callback(self._owner.close)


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
    observability: Observability | None = None,
) -> Investigator:
    observing = observability or Observability()
    budget = Budget(max_steps=settings.agent_max_steps, max_seconds=settings.agent_max_seconds)

    def run(case: Case, on_event: EventSink) -> Investigation:
        connected = client.get() if isinstance(client, Lazy) else client
        runner = ClickHouseRunner(connected)
        tools: list[Tool] = [*(BoundSqlTool(tool, runner) for tool in CATALOG), *extra_tools]

        def attempt(used_provider: LLMProvider, used_tools: list[Tool]) -> Investigation:
            registry = registry_for(case.scope(), used_tools, settings.agent_max_tool_calls)
            return investigate(
                case, used_provider, registry, budget, on_event, model=settings.llm_model
            )

        return observing.run(case, provider, tools, attempt)

    return run


type ReviewGraph = CompiledStateGraph[ReviewState, None, ReviewState, ReviewState]


class App:
    def __init__(
        self,
        settings: Settings,
        store: CaseStore,
        graph: ReviewGraph,
        knowledge: Knowledge,
        checkpointer: SqliteSaver,
        check_data: Callable[[], None],
    ) -> None:
        self.settings = settings
        self.store = store
        self.graph = graph
        self.knowledge = knowledge
        self.checkpointer = checkpointer
        self.check_data = check_data


@contextmanager
def open_app(settings: Settings) -> Iterator[App]:
    settings.case_state_dir.mkdir(parents=True, exist_ok=True)
    client = lazy_clickhouse(settings)
    try:
        with (
            ExitStack() as stack,
            open_knowledge(settings) as knowledge,
            closing(
                sqlite3.connect(settings.case_state_dir / CHECKPOINTS_FILE, check_same_thread=False)
            ) as conn,
        ):
            store = make_store(settings, stack)
            observability = make_observability(settings)
            try:
                investigator = make_investigator(
                    settings, client, make_provider(settings), knowledge.tools(), observability
                )
                checkpointer = SqliteSaver(conn)
                graph = build_graph(store, investigator, checkpointer, knowledge.remember)
                yield App(
                    settings=settings,
                    store=store,
                    graph=graph,
                    knowledge=knowledge,
                    checkpointer=checkpointer,
                    check_data=lambda: check_clickhouse(client),
                )
            finally:
                observability.close()
    finally:
        client.close()


def pending_review(app: App, case_id: UUID) -> dict[str, Any] | None:
    state = app.graph.get_state(thread_config(case_id))
    if not state.interrupts:
        return None
    value = state.interrupts[0].value
    return value if isinstance(value, dict) else None
