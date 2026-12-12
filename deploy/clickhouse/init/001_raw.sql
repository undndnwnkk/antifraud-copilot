CREATE DATABASE IF NOT EXISTS antifraud;
CREATE DATABASE IF NOT EXISTS antifraud_truth;

CREATE TABLE IF NOT EXISTS antifraud.payments (
    id UUID DEFAULT generateUUIDv4(),
    ts DateTime64(3, 'UTC'),
    client_id UUID,
    card_id UUID,
    merchant_id UUID,
    device_id Nullable(UUID),
    operation String,
    counterparty_id Nullable(UUID),
    amount_kopecks Int64,
    currency LowCardinality(String),
    country LowCardinality(String),
    mcc LowCardinality(String)
)
ENGINE = MergeTree
ORDER BY (client_id, ts);

CREATE TABLE IF NOT EXISTS antifraud_truth.fraud_labels (
    payment_id UUID,
    scenario LowCardinality(String),
    case_id UUID,
    client_id UUID
)
ENGINE = MergeTree
ORDER BY case_id;
