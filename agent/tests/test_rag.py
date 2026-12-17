import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
import pytest

from agent.case import AlertRule, Case, Decision
from agent.dossier import Dossier
from agent.llm.base import Usage
from agent.loop import Investigation
from agent.rag.chunking import INTRO_SECTION, Chunk, chunk_markdown, split_long
from agent.rag.embeddings import EmbeddingError, OllamaEmbedder
from agent.rag.evaluation import RetrievalQuery, evaluate_retrieval, load_queries
from agent.rag.indexer import case_memory, index_knowledge, memory_text, remember_case
from agent.rag.store import CaseHit, CaseMemory, ChunkKey, PolicyHit, vector_literal

DOC = """# Typology: card testing

Short intro.

## Pattern

Small payments.

## Signals

- burst
- declines
"""


def test_chunks_follow_sections() -> None:
    chunks = chunk_markdown("typology-card-testing", DOC)
    assert [(c.position, c.section) for c in chunks] == [
        (0, INTRO_SECTION),
        (1, "Pattern"),
        (2, "Signals"),
    ]
    assert {c.title for c in chunks} == {"Typology: card testing"}
    assert chunks[2].content == "- burst\n- declines"
    assert chunks[1].embedding_text() == "Typology: card testing\nPattern\nSmall payments."


def test_long_section_is_split_by_paragraphs() -> None:
    text = "\n\n".join(["a" * 60] * 5)
    assert [len(piece) for piece in split_long(text, 130)] == [122, 122, 60]


def test_chunk_hash_changes_with_content() -> None:
    one = Chunk(doc="d", position=0, title="t", section="s", content="x")
    assert one.sha256("bge-m3") == one.model_copy().sha256("bge-m3")
    assert one.sha256("bge-m3") != one.model_copy(update={"content": "y"}).sha256("bge-m3")
    assert one.sha256("bge-m3") != one.sha256("other-model")


def test_vector_literal() -> None:
    assert vector_literal([0.5, -1, 2.25]) == "[0.5,-1.0,2.25]"


def embedder_with(handler: httpx.MockTransport, sleeps: list[float]) -> OllamaEmbedder:
    client = httpx.Client(base_url="http://ollama", transport=handler)
    return OllamaEmbedder(client, "bge-m3", dimensions=3, sleep=sleeps.append)


def test_embedder_batches_requests() -> None:
    sizes: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "bge-m3"
        sizes.append(len(body["input"]))
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3]] * len(body["input"])})

    vectors = embedder_with(httpx.MockTransport(handle), []).embed([f"t{n}" for n in range(40)])
    assert len(vectors) == 40
    assert sizes == [32, 8]


def test_embedder_retries_server_errors_with_backoff() -> None:
    statuses = iter([503, 503, 200])

    def handle(request: httpx.Request) -> httpx.Response:
        status = next(statuses)
        if status != 200:
            return httpx.Response(status, text="loading model")
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0, 0.0]]})

    sleeps: list[float] = []
    assert embedder_with(httpx.MockTransport(handle), sleeps).embed(["x"]) == [[1.0, 0.0, 0.0]]
    assert sleeps == [0.5, 1.0]


def test_embedder_does_not_retry_client_errors() -> None:
    calls: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(404, text='model "bge-m3" not found')

    with pytest.raises(EmbeddingError, match="HTTP 404"):
        embedder_with(httpx.MockTransport(handle), []).embed(["x"])
    assert len(calls) == 1


def test_embedder_gives_up_when_ollama_is_down() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    sleeps: list[float] = []
    with pytest.raises(EmbeddingError, match="ConnectError"):
        embedder_with(httpx.MockTransport(handle), sleeps).embed(["x"])
    assert len(sleeps) == 2


def test_embedder_checks_dimensions() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]]})

    with pytest.raises(EmbeddingError, match="returned 2 dimensions, expected 3"):
        embedder_with(httpx.MockTransport(handle), []).embed(["x"])


class FakeEmbedder:
    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return [[float(len(text)), 0.0] for text in texts]


class FakeIndex:
    def __init__(self) -> None:
        self.chunks: dict[ChunkKey, Chunk] = {}
        self.digests: dict[ChunkKey, str] = {}
        self.memories: list[CaseMemory] = []

    def chunk_hashes(self) -> dict[ChunkKey, str]:
        return dict(self.digests)

    def upsert_chunks(self, chunks: Sequence[tuple[Chunk, str, Sequence[float]]]) -> None:
        for chunk, digest, _ in chunks:
            self.chunks[(chunk.doc, chunk.position)] = chunk
            self.digests[(chunk.doc, chunk.position)] = digest

    def delete_chunks(self, keys: Sequence[ChunkKey]) -> None:
        for key in keys:
            del self.chunks[key]
            del self.digests[key]

    def remember_case(self, memory: CaseMemory, vector: Sequence[float]) -> None:
        self.memories.append(memory)


def test_indexing_embeds_only_what_changed(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(DOC)
    (tmp_path / "b.md").write_text("# B\n\n## One\n\ntext")
    embedder, index = FakeEmbedder(), FakeIndex()

    first = index_knowledge(tmp_path, embedder, index, "bge-m3")
    assert (first.documents, first.chunks, first.embedded, first.deleted) == (2, 4, 4, 0)

    second = index_knowledge(tmp_path, embedder, index, "bge-m3")
    assert (second.embedded, second.unchanged) == (0, 4)

    (tmp_path / "a.md").write_text(DOC.replace("Small payments.", "Tiny payments."))
    (tmp_path / "b.md").unlink()
    third = index_knowledge(tmp_path, embedder, index, "bge-m3")
    assert (third.chunks, third.embedded, third.deleted) == (3, 1, 1)
    assert set(index.chunks) == {("a", 0), ("a", 1), ("a", 2)}

    other_model = index_knowledge(tmp_path, embedder, index, "other-model")
    assert other_model.embedded == 3


def test_indexing_refuses_a_missing_or_empty_directory(tmp_path: Path) -> None:
    index = FakeIndex()
    index.digests[("a", 0)] = "x"
    with pytest.raises(FileNotFoundError):
        index_knowledge(tmp_path / "missing", FakeEmbedder(), index, "bge-m3")
    with pytest.raises(ValueError, match="refusing to empty the index"):
        index_knowledge(tmp_path, FakeEmbedder(), index, "bge-m3")
    assert index.digests == {("a", 0): "x"}


def test_knowledge_base_documents_chunk_cleanly() -> None:
    from agent.rag.indexer import KNOWLEDGE_DIR, load_chunks

    chunks = load_chunks(KNOWLEDGE_DIR)
    docs = {chunk.doc for chunk in chunks}
    assert 10 <= len(docs) <= 15
    assert all(chunk.section != INTRO_SECTION for chunk in chunks)
    assert all(chunk.title != chunk.doc for chunk in chunks)


def test_retrieval_set_points_at_existing_documents() -> None:
    from agent.rag.indexer import KNOWLEDGE_DIR

    docs = {path.stem for path in KNOWLEDGE_DIR.glob("*.md")}
    queries = load_queries()
    assert len(queries) >= 20
    assert {query.doc for query in queries} <= docs


CASE = Case(
    case_id=UUID(int=1),
    client_id=UUID(int=2),
    payment_id=UUID(int=3),
    alert_ts=datetime(2026, 11, 7, 3, 1, tzinfo=UTC),
    rule=AlertRule.BURST,
)
DECISION = Decision(
    action="reject",
    analyst="a",
    comment="client confirmed",
    decided_at=datetime(2026, 11, 8, tzinfo=UTC),
)


def investigation(dossier: Dossier | None) -> Investigation:
    return Investigation(
        case_id=CASE.case_id,
        status="completed" if dossier else "failed",
        dossier=dossier,
        failure=None if dossier else "the model refused to continue",
        model="m",
        steps=1,
        tool_calls=[],
        results=[],
        usage=Usage(),
        cost_nano_usd=0,
        elapsed_ms=1.0,
    )


def test_case_memory_from_a_dossier() -> None:
    dossier = Dossier.model_validate(
        {
            "recommendation": "likely_fraud",
            "scenario": "card_testing",
            "risk_score": 88,
            "summary": "Burst of declines on a new device.",
            "evidence": [{"ref": "E1", "claim": "7 payments, 5 declined"}],
        }
    )
    memory = case_memory(CASE, investigation(dossier), DECISION)
    assert (memory.scenario, memory.recommendation, memory.risk_score) == (
        "card_testing",
        "likely_fraud",
        88,
    )
    assert memory.summary == "Burst of declines on a new device.\nAnalyst: client confirmed"
    assert memory_text(memory).startswith("Alert rule burst. Scenario card_testing.")


def test_case_memory_without_a_dossier() -> None:
    memory = case_memory(CASE, investigation(None), DECISION)
    assert memory.recommendation is None
    assert memory.summary.startswith("Investigation failed: the model refused to continue")


def test_remember_case_embeds_and_stores() -> None:
    embedder, index = FakeEmbedder(), FakeIndex()
    remember_case(case_memory(CASE, None, DECISION), embedder, index)
    assert len(index.memories) == 1
    assert "Analyst decision reject" in embedder.texts[0]


class FakeSearch:
    def __init__(self, docs: list[str]) -> None:
        self._docs = docs

    def search_policies(self, vector: Sequence[float], limit: int) -> list[PolicyHit]:
        return [
            PolicyHit(doc=doc, title=doc, section="s", content="c", score=0.5)
            for doc in self._docs[:limit]
        ]

    def search_cases(
        self, vector: Sequence[float], limit: int, exclude_client_id: UUID
    ) -> list[CaseHit]:
        return []


def test_retrieval_metrics() -> None:
    queries = [
        RetrievalQuery(query="q1", doc="a"),
        RetrievalQuery(query="q2", doc="b"),
        RetrievalQuery(query="q3", doc="z"),
    ]
    with pytest.raises(ValueError, match="empty"):
        evaluate_retrieval([], FakeEmbedder(), FakeSearch([]))
    ticks = iter([0.0, 0.1, 0.0, 0.2, 0.0, 0.3])
    report = evaluate_retrieval(
        queries, FakeEmbedder(), FakeSearch(["a", "a", "b", "c"]), clock=lambda: next(ticks)
    )
    assert [r.rank for r in report.results] == [1, 2, None]
    assert report.results[0].found == ["a", "b", "c"]
    assert report.recall_at_1 == pytest.approx(1 / 3)
    assert report.recall_at_3 == pytest.approx(2 / 3)
    assert report.mrr == pytest.approx((1 + 0.5) / 3)
    assert report.median_ms == pytest.approx(200.0)
