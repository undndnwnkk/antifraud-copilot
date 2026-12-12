-- +goose ENVSUB ON
-- +goose Up
CREATE TABLE IF NOT EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily (
    client_id UUID,
    day Date,
    cnt SimpleAggregateFunction(sum, UInt64),
    sum_kopecks SimpleAggregateFunction(sum, Int64),
    max_kopecks SimpleAggregateFunction(max, Int64),
    uniq_merchants AggregateFunction(uniqExact, UUID),
    uniq_countries AggregateFunction(uniqExact, String),
    declined_cnt SimpleAggregateFunction(sum, UInt64)
)
ENGINE = AggregatingMergeTree
ORDER BY (client_id, day);

CREATE MATERIALIZED VIEW IF NOT EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily_mv
TO ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily
AS SELECT
    client_id,
    toDate(ts) AS day,
    count() AS cnt,
    sumIf(amount_kopecks, status = 'approved') AS sum_kopecks,
    maxIf(amount_kopecks, status = 'approved') AS max_kopecks,
    uniqExactState(merchant_id) AS uniq_merchants,
    uniqExactState(country) AS uniq_countries,
    countIf(status = 'declined') AS declined_cnt
FROM ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.payments
WHERE operation != 'transfer_in'
GROUP BY client_id, day;

-- +goose Down
DROP VIEW IF EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily_mv;
DROP TABLE IF EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily;
