import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from typing import Any
from uuid import UUID

from clickhouse_connect.driver.client import Client
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph.state import CompiledStateGraph

from agent.case import Case
from agent.ch import connect
from agent.config import Settings
from agent.graph import Investigator, ReviewState, build_graph, thread_config
from agent.llm.base import LLMProvider
from agent.llm.factory import make_provider
from agent.loop import Budget, EventSink, Investigation, investigate
from agent.store import FixtureCaseStore
from agent.tools.registry import ClickHouseRunner, Registry

CHECKPOINTS_FILE = "checkpoints.sqlite"


def connect_clickhouse(settings: Settings) -> Client:
    return connect(
        settings.ch_url,
        settings.ch_agent_user,
        settings.ch_agent_password,
        connect_timeout=settings.ch_connect_timeout_seconds,
        send_receive_timeout=settings.ch_send_receive_timeout_seconds,
    )


def make_store(settings: Settings) -> FixtureCaseStore:
    return FixtureCaseStore(settings.case_alerts_path, settings.case_state_dir)


class LazyClickHouse:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: Client | None = None

    def get(self) -> Client:
        if self._client is None:
            self._client = connect_clickhouse(self._settings)
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


def make_investigator(
    settings: Settings, client: Client | LazyClickHouse, provider: LLMProvider
) -> Investigator:
    budget = Budget(max_steps=settings.agent_max_steps, max_seconds=settings.agent_max_seconds)

    def run(case: Case, on_event: EventSink) -> Investigation:
        connected = client.get() if isinstance(client, LazyClickHouse) else client
        registry = Registry(
            ClickHouseRunner(connected), case.scope(), max_calls=settings.agent_max_tool_calls
        )
        return investigate(case, provider, registry, budget, on_event)

    return run


type ReviewGraph = CompiledStateGraph[ReviewState, None, ReviewState, ReviewState]


class App:
    def __init__(self, settings: Settings, store: FixtureCaseStore, graph: ReviewGraph) -> None:
        self.settings = settings
        self.store = store
        self.graph = graph


@contextmanager
def open_app(settings: Settings) -> Iterator[App]:
    settings.case_state_dir.mkdir(parents=True, exist_ok=True)
    client = LazyClickHouse(settings)
    try:
        with closing(
            sqlite3.connect(settings.case_state_dir / CHECKPOINTS_FILE, check_same_thread=False)
        ) as conn:
            store = make_store(settings)
            investigator = make_investigator(settings, client, make_provider(settings))
            graph = build_graph(store, investigator, SqliteSaver(conn))
            yield App(settings=settings, store=store, graph=graph)
    finally:
        client.close()


def pending_review(app: App, case_id: UUID) -> dict[str, Any] | None:
    state = app.graph.get_state(thread_config(case_id))
    if not state.interrupts:
        return None
    value = state.interrupts[0].value
    return value if isinstance(value, dict) else None
