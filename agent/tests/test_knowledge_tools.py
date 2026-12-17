import json
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg

from agent.llm.base import ToolCall
from agent.rag.embeddings import EmbeddingError
from agent.rag.store import CaseHit, PolicyHit
from agent.tools.knowledge import SearchPoliciesTool, SearchSimilarCasesTool
from agent.tools.models import CaseScope
from agent.tools.registry import Registry

SCOPE = CaseScope(
    client_id=UUID(int=2), at=datetime(2026, 11, 7, 3, 1, tzinfo=UTC), case_id=UUID(int=1)
)


class Embedder:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self._error:
            raise self._error
        self.texts.extend(texts)
        return [[0.1, 0.2] for _ in texts]


class Search:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error
        self.excluded: list[UUID | None] = []

    def search_policies(self, vector: Sequence[float], limit: int) -> list[PolicyHit]:
        if self._error:
            raise self._error
        return [
            PolicyHit(
                doc="typology-card-testing",
                title="Typology: card testing",
                section="Pattern",
                content="Small payments with declines.",
                score=0.63719,
            )
        ][:limit]

    def search_cases(
        self, vector: Sequence[float], limit: int, exclude_case_id: UUID | None
    ) -> list[CaseHit]:
        self.excluded.append(exclude_case_id)
        return [
            CaseHit(
                case_id=UUID(int=9),
                rule="burst",
                recommendation="likely_fraud",
                scenario="card_testing",
                risk_score=88,
                action="reject",
                summary="Burst of declines.",
                decided_at=datetime(2026, 11, 8, tzinfo=UTC),
                score=0.71,
            )
        ]


class NoRunner:
    def rows(self, sql: str, parameters: Mapping[str, object]) -> list[dict[str, Any]]:
        raise AssertionError("no SQL in these tests")


def registry(embedder: Embedder, search: Search) -> Registry:
    return Registry(
        NoRunner(),
        SCOPE,
        extra_tools=[
            SearchPoliciesTool(embedder, search),
            SearchSimilarCasesTool(embedder, search),
        ],
    )


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id="c1", name=name, arguments=arguments)


def test_knowledge_tools_are_offered_next_to_sql_tools() -> None:
    names = [spec.name for spec in registry(Embedder(), Search()).specs()]
    assert names[-2:] == ["search_policies", "search_similar_cases"]
    assert len(names) == 8


def test_search_policies_returns_passages_with_a_ref() -> None:
    embedder = Embedder()
    outcome = registry(embedder, Search()).execute(call("search_policies", query="card testing"))
    assert not outcome.is_error
    body = json.loads(outcome.text)
    assert body["ref"] == "E1"
    assert body["arguments"] == {"query": "card testing", "top_k": 4}
    assert body["columns"] == ["doc", "section", "score", "content"]
    assert body["rows"] == [
        ["typology-card-testing", "Pattern", 0.637, "Small payments with declines."]
    ]
    assert embedder.texts == ["card testing"]


def test_similar_cases_exclude_the_current_case() -> None:
    search = Search()
    outcome = registry(Embedder(), search).execute(
        call("search_similar_cases", query="burst", top_k=2)
    )
    assert not outcome.is_error
    assert search.excluded == [UUID(int=1)]
    row = json.loads(outcome.text)["rows"][0]
    assert row[:6] == [str(UUID(int=9)), "burst", "likely_fraud", "card_testing", 88, "reject"]


def test_query_is_validated() -> None:
    outcome = registry(Embedder(), Search()).execute(call("search_policies", query="x"))
    assert outcome.is_error
    assert "query: String should have at least 3 characters" in outcome.text


def test_embedding_failure_is_text_for_the_model() -> None:
    failing = Embedder(EmbeddingError("embedding with bge-m3 failed: ConnectError"))
    outcome = registry(failing, Search()).execute(call("search_policies", query="card testing"))
    assert outcome.is_error
    assert outcome.text == "search_policies failed: embedding with bge-m3 failed: ConnectError"


def test_database_failure_is_text_for_the_model() -> None:
    search = Search(psycopg.OperationalError("connection refused\nmore"))
    outcome = registry(Embedder(), search).execute(call("search_policies", query="card testing"))
    assert outcome.is_error
    assert outcome.text == "search_policies failed: connection refused"


def test_loop_cites_a_policy_passage_in_the_dossier() -> None:
    from agent.case import AlertRule, Case
    from agent.llm.base import Completed, Message, Response, StreamEvent, ToolSpec
    from agent.loop import investigate
    from agent.prompts import SUBMIT_DOSSIER

    case = Case(
        case_id=UUID(int=1),
        client_id=UUID(int=2),
        payment_id=UUID(int=3),
        alert_ts=datetime(2026, 11, 7, 3, 1, tzinfo=UTC),
        rule=AlertRule.BURST,
    )
    dossier = {
        "recommendation": "needs_review",
        "scenario": "card_testing",
        "risk_score": 55,
        "summary": "Pattern matches the card testing typology; data to confirm is missing.",
        "evidence": [{"ref": "E1", "claim": "Typology: bursts of small declined payments"}],
    }
    turns = [
        [ToolCall(id="a", name="search_policies", arguments={"query": "card testing burst"})],
        [ToolCall(id="b", name=SUBMIT_DOSSIER, arguments=dossier)],
    ]

    class Provider:
        def complete(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> Response:
            raise AssertionError

        def stream(
            self, system: str, messages: list[Message], tools: list[ToolSpec]
        ) -> Iterator[StreamEvent]:
            assert "search_policies" in system
            yield Completed(response=Response(stop_reason="tool_use", tool_calls=turns.pop(0)))

    result = investigate(case, Provider(), registry(Embedder(), Search()))
    assert result.status == "completed"
    assert result.results[0].tool == "search_policies"
    assert result.dossier is not None
