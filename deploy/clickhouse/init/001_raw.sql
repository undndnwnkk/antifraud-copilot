CREATE DATABASE IF NOT EXISTS antifraud;
CREATE DATABASE IF NOT EXISTS antifraud_truth;

CREATE TABLE IF NOT EXISTS antifraud.payments (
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
ORDER BY (client_id, ts);

CREATE TABLE IF NOT EXISTS antifraud_truth.fraud_labels (
    payment_id UUID,
    scenario LowCardinality(String),
    case_id UUID,
    client_id UUID
)
ENGINE = MergeTree
ORDER BY case_id;
