import psycopg
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agent.rag.embeddings import Embedder, EmbeddingError
from agent.rag.store import KnowledgeSearch
from agent.tools.base import ToolData, ToolError
from agent.tools.catalog import first_line
from agent.tools.models import CaseScope

SCORE_DIGITS = 3


class SearchInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str = Field(
        min_length=3,
        max_length=500,
        description="What to look for, in plain words, e.g. 'burst of small declined payments'.",
    )
    top_k: int = Field(default=4, ge=1, le=8, description="How many passages to return.")


class _KnowledgeTool:
    def __init__(self, embedder: Embedder, search: KnowledgeSearch) -> None:
        self._embedder = embedder
        self._search = search

    @property
    def input_model(self) -> type[BaseModel]:
        return SearchInput

    def _vector(self, name: str, query: str) -> list[float]:
        try:
            (vector,) = self._embedder.embed([query])
        except EmbeddingError as err:
            raise ToolError(f"{name} failed: {err}") from err
        return vector

    @staticmethod
    def _args(args: BaseModel) -> SearchInput:
        if not isinstance(args, SearchInput):
            raise ToolError("search got arguments of the wrong type")
        return args


class SearchPoliciesTool(_KnowledgeTool):
    name = "search_policies"
    description = (
        "Search the bank's fraud policies and typologies: how to recognise card testing, account "
        "takeover, money mules and scams, how to score risk, what evidence counts, what to do "
        "after a decision. Returns the most relevant passages with their document and section."
    )

    def run(self, scope: CaseScope, args: BaseModel) -> ToolData:
        search = self._args(args)
        vector = self._vector(self.name, search.query)
        try:
            hits = self._search.search_policies(vector, search.top_k)
        except psycopg.Error as err:
            raise ToolError(f"{self.name} failed: {first_line(str(err))}") from err
        rows: list[list[JsonValue]] = [
            [hit.doc, hit.section, round(hit.score, SCORE_DIGITS), hit.content] for hit in hits
        ]
        return ToolData(
            arguments=search.model_dump(),
            columns=["doc", "section", "score", "content"],
            rows=rows,
            truncated=False,
            source="knowledge",
        )


class SearchSimilarCasesTool(_KnowledgeTool):
    name = "search_similar_cases"
    description = (
        "Search past cases of other clients that an analyst has already decided, by a "
        "description of this case's pattern. Returns each case's alert rule, the dossier's "
        "recommendation and scenario, the analyst's decision (approve = legitimate, "
        "reject = fraud) and the summary. Precedent, not proof: the decision on this case "
        "still rests on this client's data."
    )

    def run(self, scope: CaseScope, args: BaseModel) -> ToolData:
        search = self._args(args)
        vector = self._vector(self.name, search.query)
        try:
            hits = self._search.search_cases(vector, search.top_k, scope.client_id)
        except psycopg.Error as err:
            raise ToolError(f"{self.name} failed: {first_line(str(err))}") from err
        rows: list[list[JsonValue]] = [
            [
                str(hit.case_id),
                hit.rule,
                hit.recommendation,
                hit.scenario,
                hit.risk_score,
                hit.action,
                round(hit.score, SCORE_DIGITS),
                hit.summary,
            ]
            for hit in hits
        ]
        return ToolData(
            arguments=search.model_dump(),
            columns=[
                "case_id",
                "rule",
                "recommendation",
                "scenario",
                "risk_score",
                "analyst_action",
                "score",
                "summary",
            ],
            rows=rows,
            truncated=False,
            source="knowledge",
        )
