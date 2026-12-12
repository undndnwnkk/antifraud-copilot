-- +goose ENVSUB ON
-- +goose Up
CREATE TABLE IF NOT EXISTS ${CLICKHOUSE_TRUTH_DB?set CLICKHOUSE_TRUTH_DB}.fraud_labels (
    payment_id UUID,
    scenario LowCardinality(String),
    case_id UUID,
    client_id UUID
)
ENGINE = MergeTree
ORDER BY case_id;

-- +goose Down
DROP TABLE IF EXISTS ${CLICKHOUSE_TRUTH_DB?set CLICKHOUSE_TRUTH_DB}.fraud_labels;
