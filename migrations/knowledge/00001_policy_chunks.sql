-- +goose ENVSUB ON
-- +goose Up
CREATE TABLE IF NOT EXISTS policy_chunks (
    doc text NOT NULL,
    position integer NOT NULL,
    title text NOT NULL,
    section text NOT NULL,
    content text NOT NULL,
    content_sha256 text NOT NULL,
    embedding vector(1024) NOT NULL,
    PRIMARY KEY (doc, position)
);

CREATE INDEX IF NOT EXISTS policy_chunks_embedding
    ON policy_chunks USING hnsw (embedding vector_cosine_ops);

GRANT SELECT ON policy_chunks TO ${KNOWLEDGE_RO_USER?set KNOWLEDGE_RO_USER};

-- +goose Down
DROP TABLE IF EXISTS policy_chunks;
