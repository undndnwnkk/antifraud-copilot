-- +goose ENVSUB ON
-- +goose Up
CREATE TABLE IF NOT EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.payments (
    id UUID,
    ts DateTime64(3, 'UTC'),
    client_id UUID,
    card_id UUID,
    merchant_id UUID,
    device_id Nullable(UUID),
    operation Enum8('purchase' = 1, 'transfer_in' = 2, 'transfer_out' = 3, 'cash_withdrawal' = 4),
    status Enum8('approved' = 1, 'declined' = 2),
    counterparty_id Nullable(UUID),
    amount_kopecks Int64,
    currency LowCardinality(String),
    country LowCardinality(String),
    mcc LowCardinality(String),
    CONSTRAINT id_is_set CHECK id != toUUID('00000000-0000-0000-0000-000000000000')
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (client_id, ts);

-- +goose Down
DROP TABLE IF EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.payments;
