from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest

from agent.rag.embeddings import OllamaEmbedder
from agent.rag.evaluation import evaluate_retrieval, load_queries
from agent.rag.indexer import KNOWLEDGE_DIR, index_knowledge, memory_text
from agent.rag.store import CaseMemory, PgKnowledgeIndex, PgKnowledgeSearch

pytestmark = pytest.mark.integration

PgConnection = psycopg.Connection[dict[str, object]]


@pytest.fixture
def indexed(knowledge_owner: PgConnection, embedder: OllamaEmbedder) -> None:
    index_knowledge(KNOWLEDGE_DIR, embedder, PgKnowledgeIndex(knowledge_owner), embedder.model)


@pytest.mark.ollama
def test_indexing_twice_embeds_nothing_new(
    indexed: None, knowledge_owner: PgConnection, embedder: OllamaEmbedder
) -> None:
    report = index_knowledge(
        KNOWLEDGE_DIR, embedder, PgKnowledgeIndex(knowledge_owner), embedder.model
    )
    assert report.embedded == 0
    assert report.deleted == 0
    assert report.unchanged == report.chunks > 0


@pytest.mark.ollama
def test_reader_finds_the_matching_typology(
    indexed: None, knowledge_reader: PgConnection, embedder: OllamaEmbedder
) -> None:
    (vector,) = embedder.embed(["burst of small declined payments at game merchants"])
    hits = PgKnowledgeSearch(knowledge_reader).search_policies(vector, 3)
    assert hits[0].doc == "typology-card-testing"
    assert hits[0].score > hits[-1].score > 0


def test_reader_cannot_write(knowledge_reader: PgConnection) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        knowledge_reader.execute("DELETE FROM policy_chunks")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        knowledge_reader.execute("CREATE TABLE knowledge_scratch (x int)")


def test_memory_role_writes_only_case_memory(knowledge_memory: PgConnection) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        knowledge_memory.execute("DELETE FROM policy_chunks")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        knowledge_memory.execute("DELETE FROM case_memory")


@pytest.mark.ollama
def test_case_memory_is_searchable_and_excludes_the_current_client(
    knowledge_owner: PgConnection,
    knowledge_memory: PgConnection,
    knowledge_reader: PgConnection,
    embedder: OllamaEmbedder,
) -> None:
    memories = [
        CaseMemory(
            case_id=uuid4(),
            client_id=uuid4(),
            rule="burst",
            recommendation="likely_fraud",
            scenario="card_testing",
            risk_score=88,
            action="reject",
            summary=summary,
            decided_at=datetime(2026, 11, 8, tzinfo=UTC),
        )
        for summary in (
            "Burst of 7 small payments at game merchants, 5 declined, new device at night.",
            "Incoming transfer sent out within two hours to an ATM and a crypto exchange abroad.",
        )
    ]
    index = PgKnowledgeIndex(knowledge_memory)
    try:
        for memory in memories:
            (vector,) = embedder.embed([memory_text(memory)])
            index.remember_case(memory, vector)
        (query,) = embedder.embed(["burst of declined card payments at games"])
        search = PgKnowledgeSearch(knowledge_reader)
        hits = search.search_cases(query, 10, uuid4())
        ours = [hit.case_id for hit in hits if hit.case_id in {m.case_id for m in memories}]
        assert ours[0] == memories[0].case_id
        same_client = search.search_cases(query, 10, memories[0].client_id)
        assert memories[0].case_id not in {hit.case_id for hit in same_client}
    finally:
        knowledge_owner.execute(
            "DELETE FROM case_memory WHERE case_id = ANY(%s)", ([m.case_id for m in memories],)
        )


@pytest.mark.ollama
def test_retrieval_quality(
    indexed: None, knowledge_reader: PgConnection, embedder: OllamaEmbedder
) -> None:
    report = evaluate_retrieval(load_queries(), embedder, PgKnowledgeSearch(knowledge_reader))
    misses = [r.query for r in report.results if r.rank is None or r.rank > 3]
    assert report.recall_at_3 >= 0.9, misses
    assert report.mrr >= 0.8
