from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from agent.case import Case, Decision
from agent.loop import Investigation
from agent.rag.chunking import Chunk, chunk_markdown
from agent.rag.embeddings import Embedder
from agent.rag.store import CaseMemory, ChunkKey

KNOWLEDGE_DIR = Path(__file__).resolve().parents[3] / "knowledge"


class KnowledgeIndex(Protocol):
    def chunk_hashes(self) -> dict[ChunkKey, str]: ...

    def upsert_chunks(self, chunks: Sequence[tuple[Chunk, str, Sequence[float]]]) -> None: ...

    def delete_chunks(self, keys: Sequence[ChunkKey]) -> None: ...

    def remember_case(self, memory: CaseMemory, vector: Sequence[float]) -> None: ...


class IndexReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    documents: int
    chunks: int
    embedded: int
    unchanged: int
    deleted: int


def load_chunks(directory: Path) -> list[Chunk]:
    if not directory.is_dir():
        raise FileNotFoundError(f"knowledge directory {directory} does not exist")
    chunks: list[Chunk] = []
    for path in sorted(directory.glob("*.md")):
        chunks.extend(chunk_markdown(path.stem, path.read_text(encoding="utf-8")))
    return chunks


def index_knowledge(
    directory: Path, embedder: Embedder, index: KnowledgeIndex, model: str
) -> IndexReport:
    chunks = load_chunks(directory)
    if not chunks:
        raise ValueError(f"no Markdown sections in {directory}; refusing to empty the index")
    stored = index.chunk_hashes()
    changed = [
        chunk for chunk in chunks if stored.get((chunk.doc, chunk.position)) != chunk.sha256(model)
    ]
    if changed:
        vectors = embedder.embed([chunk.embedding_text() for chunk in changed])
        index.upsert_chunks(
            [
                (chunk, chunk.sha256(model), vector)
                for chunk, vector in zip(changed, vectors, strict=True)
            ]
        )
    current = {(chunk.doc, chunk.position) for chunk in chunks}
    stale = sorted(key for key in stored if key not in current)
    if stale:
        index.delete_chunks(stale)
    return IndexReport(
        documents=len({chunk.doc for chunk in chunks}),
        chunks=len(chunks),
        embedded=len(changed),
        unchanged=len(chunks) - len(changed),
        deleted=len(stale),
    )


def case_memory(case: Case, investigation: Investigation | None, decision: Decision) -> CaseMemory:
    dossier = investigation.dossier if investigation else None
    if dossier is not None:
        summary = dossier.summary
    elif investigation is not None and investigation.failure:
        summary = f"Investigation failed: {investigation.failure}"
    else:
        summary = "No investigation."
    if decision.comment:
        summary = f"{summary}\nAnalyst: {decision.comment}"
    return CaseMemory(
        case_id=case.case_id,
        client_id=case.client_id,
        rule=case.rule.value,
        recommendation=dossier.recommendation.value if dossier else None,
        scenario=dossier.scenario.value if dossier else None,
        risk_score=dossier.risk_score if dossier else None,
        action=decision.action,
        summary=summary,
        decided_at=decision.decided_at,
    )


def memory_text(memory: CaseMemory) -> str:
    return (
        f"Alert rule {memory.rule}. Scenario {memory.scenario or 'unknown'}. "
        f"Analyst decision {memory.action}.\n{memory.summary}"
    )


def remember_case(memory: CaseMemory, embedder: Embedder, index: KnowledgeIndex) -> None:
    (vector,) = embedder.embed([memory_text(memory)])
    index.remember_case(memory, vector)
