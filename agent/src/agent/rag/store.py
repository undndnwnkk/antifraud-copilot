from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

import psycopg
from psycopg.rows import class_row, dict_row
from pydantic import BaseModel, ConfigDict, SecretStr

from agent.rag.chunking import Chunk

type ChunkKey = tuple[str, int]


class StoredChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc: str
    position: int
    content_sha256: str


class PolicyHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc: str
    title: str
    section: str
    content: str
    score: float


class CaseHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: UUID
    rule: str
    recommendation: str | None
    scenario: str | None
    risk_score: int | None
    action: str
    summary: str
    decided_at: datetime
    score: float


class CaseMemory(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: UUID
    client_id: UUID
    rule: str
    recommendation: str | None
    scenario: str | None
    risk_score: int | None
    action: str
    summary: str
    decided_at: datetime


class KnowledgeSearch(Protocol):
    def search_policies(self, vector: Sequence[float], limit: int) -> list[PolicyHit]: ...

    def search_cases(
        self, vector: Sequence[float], limit: int, exclude_client_id: UUID
    ) -> list[CaseHit]: ...


def vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


def connect_knowledge(
    url: str,
    user: str,
    password: SecretStr,
    *,
    connect_timeout: int,
    statement_timeout_ms: int,
) -> psycopg.Connection[dict[str, object]]:
    return psycopg.connect(
        url,
        user=user,
        password=password.get_secret_value(),
        connect_timeout=connect_timeout,
        options=f"-c statement_timeout={statement_timeout_ms}",
        autocommit=True,
        row_factory=dict_row,
    )


class PgKnowledgeSearch:
    def __init__(self, conn: psycopg.Connection[dict[str, object]]) -> None:
        self._conn = conn

    def search_policies(self, vector: Sequence[float], limit: int) -> list[PolicyHit]:
        rows = self._conn.execute(
            "SELECT doc, title, section, content, "
            "1 - (embedding <=> %(v)s::vector) AS score "
            "FROM policy_chunks ORDER BY embedding <=> %(v)s::vector LIMIT %(limit)s",
            {"v": vector_literal(vector), "limit": limit},
        ).fetchall()
        return [PolicyHit.model_validate(row) for row in rows]

    def search_cases(
        self, vector: Sequence[float], limit: int, exclude_client_id: UUID
    ) -> list[CaseHit]:
        rows = self._conn.execute(
            "SELECT case_id, rule, recommendation, scenario, risk_score, action, summary, "
            "decided_at, 1 - (embedding <=> %(v)s::vector) AS score "
            "FROM case_memory WHERE client_id <> %(client)s "
            "ORDER BY embedding <=> %(v)s::vector LIMIT %(limit)s",
            {"v": vector_literal(vector), "limit": limit, "client": exclude_client_id},
        ).fetchall()
        return [CaseHit.model_validate(row) for row in rows]


class PgKnowledgeIndex:
    def __init__(self, conn: psycopg.Connection[dict[str, object]]) -> None:
        self._conn = conn

    def chunk_hashes(self) -> dict[ChunkKey, str]:
        with self._conn.cursor(row_factory=class_row(StoredChunk)) as cur:
            cur.execute("SELECT doc, position, content_sha256 FROM policy_chunks")
            return {(row.doc, row.position): row.content_sha256 for row in cur.fetchall()}

    def upsert_chunks(self, chunks: Sequence[tuple[Chunk, str, Sequence[float]]]) -> None:
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO policy_chunks "
                "(doc, position, title, section, content, content_sha256, embedding) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s::vector) "
                "ON CONFLICT (doc, position) DO UPDATE SET title = EXCLUDED.title, "
                "section = EXCLUDED.section, content = EXCLUDED.content, "
                "content_sha256 = EXCLUDED.content_sha256, embedding = EXCLUDED.embedding",
                [
                    (
                        chunk.doc,
                        chunk.position,
                        chunk.title,
                        chunk.section,
                        chunk.content,
                        digest,
                        vector_literal(vector),
                    )
                    for chunk, digest, vector in chunks
                ],
            )

    def delete_chunks(self, keys: Sequence[ChunkKey]) -> None:
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.executemany(
                "DELETE FROM policy_chunks WHERE doc = %s AND position = %s", list(keys)
            )

    def remember_case(self, memory: CaseMemory, vector: Sequence[float]) -> None:
        self._conn.execute(
            "INSERT INTO case_memory (case_id, client_id, rule, recommendation, scenario, "
            "risk_score, action, summary, decided_at, embedding) "
            "VALUES (%(case_id)s, %(client_id)s, %(rule)s, %(recommendation)s, %(scenario)s, "
            "%(risk_score)s, %(action)s, %(summary)s, %(decided_at)s, %(embedding)s::vector) "
            "ON CONFLICT (case_id) DO UPDATE SET client_id = EXCLUDED.client_id, "
            "rule = EXCLUDED.rule, recommendation = EXCLUDED.recommendation, "
            "scenario = EXCLUDED.scenario, risk_score = EXCLUDED.risk_score, "
            "action = EXCLUDED.action, summary = EXCLUDED.summary, "
            "decided_at = EXCLUDED.decided_at, embedding = EXCLUDED.embedding",
            {**memory.model_dump(), "embedding": vector_literal(vector)},
        )
