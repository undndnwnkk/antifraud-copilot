import logging
from http.client import HTTPException
from uuid import uuid4

from prometheus_client import CollectorRegistry, Counter, Histogram, pushadd_to_gateway

from agent.loop import Investigation
from agent.prompts import SUBMIT_DOSSIER

log = logging.getLogger(__name__)

JOB = "antifraud-agent"
PUSH_TIMEOUT_SECONDS = 3


class AgentMetrics:
    def __init__(self, known_tools: frozenset[str] = frozenset(), mode: str = "live") -> None:
        self.registry = CollectorRegistry()
        self.instance = uuid4().hex
        self.mode = mode
        self.known_tools = known_tools
        self.investigations = Counter(
            "agent_investigations_total",
            "Investigations by outcome and recommendation.",
            ["model", "status", "recommendation"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "agent_investigation_seconds",
            "Wall time of one investigation.",
            ["model"],
            buckets=(5, 10, 20, 30, 60, 120, 300, 600, 1200, 1800),
            registry=self.registry,
        )
        self.steps = Histogram(
            "agent_investigation_steps",
            "Model turns per investigation.",
            ["model"],
            buckets=(1, 2, 3, 4, 6, 8, 12),
            registry=self.registry,
        )
        self.tokens = Counter(
            "agent_llm_tokens_total",
            "LLM tokens by kind.",
            ["model", "kind"],
            registry=self.registry,
        )
        self.cost = Counter(
            "agent_llm_cost_nano_usd_total",
            "LLM cost in nano-USD; models without a price are not counted.",
            ["model"],
            registry=self.registry,
        )
        self.tool_calls = Counter(
            "agent_tool_calls_total",
            "Tool calls by tool and outcome.",
            ["tool", "outcome"],
            registry=self.registry,
        )
        self.tool_seconds = Histogram(
            "agent_tool_seconds",
            "Duration of one tool call.",
            ["tool"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
            registry=self.registry,
        )

    def observe(self, investigation: Investigation) -> None:
        model = investigation.model or "unknown"
        dossier = investigation.dossier
        self.investigations.labels(
            model, investigation.status, dossier.recommendation.value if dossier else "none"
        ).inc()
        self.duration.labels(model).observe(investigation.elapsed_ms / 1000)
        self.steps.labels(model).observe(investigation.steps)
        usage = investigation.usage
        for kind, value in (
            ("input", usage.input_tokens),
            ("output", usage.output_tokens),
            ("cache_read", usage.cache_read_tokens),
            ("cache_write", usage.cache_write_tokens),
        ):
            self.tokens.labels(model, kind).inc(value)
        if investigation.cost_nano_usd is not None:
            self.cost.labels(model).inc(investigation.cost_nano_usd)
        for call in investigation.tool_calls:
            if call.name == SUBMIT_DOSSIER:
                continue
            tool = call.name if call.name in self.known_tools else "unknown"
            self.tool_calls.labels(tool, "error" if call.is_error else "ok").inc()
            self.tool_seconds.labels(tool).observe(call.elapsed_ms / 1000)

    def push(self, gateway: str) -> None:
        try:
            pushadd_to_gateway(
                gateway,
                job=JOB,
                registry=self.registry,
                grouping_key={"instance": self.instance, "mode": self.mode},
                timeout=PUSH_TIMEOUT_SECONDS,
            )
        except (OSError, HTTPException) as err:
            log.warning("metrics not pushed to %s: %s", gateway, err)
