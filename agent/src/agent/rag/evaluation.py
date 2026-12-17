import statistics
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict, TypeAdapter

from agent.rag.embeddings import Embedder
from agent.rag.store import KnowledgeSearch

RETRIEVAL_SET = Path(__file__).resolve().parents[3] / "evals" / "retrieval.jsonl"
DEPTH = 5


class RetrievalQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str
    doc: str


class QueryResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    query: str
    expected: str
    found: list[str]
    rank: int | None
    ms: float


class RetrievalReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    queries: int
    recall_at_1: float
    recall_at_3: float
    recall_at_5: float
    mrr: float
    median_ms: float
    max_ms: float
    results: list[QueryResult]


def load_queries(path: Path = RETRIEVAL_SET) -> list[RetrievalQuery]:
    adapter = TypeAdapter(RetrievalQuery)
    return [adapter.validate_json(line) for line in path.read_text().splitlines() if line.strip()]


def unique_docs(docs: list[str]) -> list[str]:
    seen: list[str] = []
    for doc in docs:
        if doc not in seen:
            seen.append(doc)
    return seen


def evaluate_retrieval(
    queries: list[RetrievalQuery],
    embedder: Embedder,
    search: KnowledgeSearch,
    clock: Callable[[], float] = time.perf_counter,
) -> RetrievalReport:
    if not queries:
        raise ValueError("the retrieval set is empty")
    results: list[QueryResult] = []
    for item in queries:
        started = clock()
        (vector,) = embedder.embed([item.query])
        hits = search.search_policies(vector, DEPTH * 3)
        elapsed = (clock() - started) * 1000
        found = unique_docs([hit.doc for hit in hits])[:DEPTH]
        rank = found.index(item.doc) + 1 if item.doc in found else None
        results.append(
            QueryResult(query=item.query, expected=item.doc, found=found, rank=rank, ms=elapsed)
        )

    def recall(k: int) -> float:
        return sum(r.rank is not None and r.rank <= k for r in results) / len(results)

    return RetrievalReport(
        queries=len(results),
        recall_at_1=recall(1),
        recall_at_3=recall(3),
        recall_at_5=recall(5),
        mrr=sum(1 / r.rank for r in results if r.rank) / len(results),
        median_ms=statistics.median(r.ms for r in results),
        max_ms=max(r.ms for r in results),
        results=results,
    )
