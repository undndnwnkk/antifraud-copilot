-- +goose ENVSUB ON
-- +goose Up
CREATE TABLE IF NOT EXISTS case_memory (
    case_id uuid PRIMARY KEY,
    client_id uuid NOT NULL,
    rule text NOT NULL,
    recommendation text,
    scenario text,
    risk_score integer,
    action text NOT NULL CHECK (action IN ('approve', 'reject')),
    summary text NOT NULL,
    decided_at timestamptz NOT NULL,
    embedding vector(1024) NOT NULL
);

CREATE INDEX IF NOT EXISTS case_memory_embedding
    ON case_memory USING hnsw (embedding vector_cosine_ops);

GRANT SELECT ON case_memory TO ${KNOWLEDGE_RO_USER?set KNOWLEDGE_RO_USER};

-- +goose Down
DROP TABLE IF EXISTS case_memory;
