from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from typing import Any

from langfuse import Langfuse

from agent.case import Case
from agent.config import Settings
from agent.llm.base import LLMProvider
from agent.loop import Investigation
from agent.observability.metrics import AgentMetrics
from agent.observability.tracing import Observation, ObservationType, Tracing
from agent.tools.base import Tool
from agent.tools.catalog import CATALOG

type InvestigationRun = Callable[[LLMProvider, list[Tool]], Investigation]


class LangfuseClient:
    def __init__(self, client: Langfuse) -> None:
        self._client = client

    def start_as_current_observation(
        self,
        *,
        name: str,
        as_type: ObservationType,
        input: Any = None,
        metadata: Any = None,
    ) -> AbstractContextManager[Observation]:
        observation: AbstractContextManager[Observation] = (
            self._client.start_as_current_observation(
                name=name, as_type=as_type, input=input, metadata=metadata
            )
        )
        return observation

    def flush(self) -> None:
        self._client.flush()


class Observability:
    def __init__(
        self,
        metrics: AgentMetrics | None = None,
        gateway: str | None = None,
        tracing: Tracing | None = None,
    ) -> None:
        self._metrics = metrics
        self._gateway = gateway
        self._tracing = tracing

    def run(
        self,
        case: Case,
        provider: LLMProvider,
        tools: Sequence[Tool],
        run: InvestigationRun,
    ) -> Investigation:
        if self._tracing is None:
            investigation = run(provider, list(tools))
        else:
            with self._tracing.investigation(case) as span:
                investigation = run(
                    self._tracing.provider(provider), self._tracing.tools(list(tools))
                )
                self._tracing.finish(span, investigation)
        if self._metrics is not None and self._gateway is not None:
            self._metrics.observe(investigation)
            self._metrics.push(self._gateway)
        return investigation

    def close(self) -> None:
        if self._tracing is not None:
            self._tracing.flush()


KNOWN_TOOLS = frozenset(
    {tool.name for tool in CATALOG} | {"search_policies", "search_similar_cases"}
)


def make_observability(settings: Settings, mode: str = "live") -> Observability:
    tracing = None
    if settings.agent_langfuse_public_key and settings.agent_langfuse_secret_key:
        tracing = Tracing(
            LangfuseClient(
                Langfuse(
                    public_key=settings.agent_langfuse_public_key,
                    secret_key=settings.agent_langfuse_secret_key.get_secret_value(),
                    host=settings.langfuse_host,
                )
            ),
            mode,
        )
    metrics = AgentMetrics(KNOWN_TOOLS, mode) if settings.pushgateway_url else None
    return Observability(metrics, settings.pushgateway_url, tracing)
