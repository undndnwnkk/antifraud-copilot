-- +goose ENVSUB ON
-- +goose Up
CREATE TABLE IF NOT EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily (
    client_id UUID,
    day Date COMMENT 'UTC date of ts: client time zones (UTC+2..UTC+12) are ignored, so a night payment in Vladivostok lands on the previous day',
    total_cnt SimpleAggregateFunction(sum, UInt64) COMMENT 'Spending payments (all but transfer_in), approved and declined',
    approved_cnt SimpleAggregateFunction(sum, UInt64) COMMENT 'Approved spending payments; average check = sum_kopecks / approved_cnt',
    declined_cnt SimpleAggregateFunction(sum, UInt64) COMMENT 'Declined spending payments',
    sum_kopecks SimpleAggregateFunction(sum, Int64) COMMENT 'Sum of approved spending, kopecks',
    max_kopecks SimpleAggregateFunction(max, Int64) COMMENT 'Largest approved spending, kopecks; 0 when nothing was approved',
    uniq_merchants AggregateFunction(uniqExact, UUID) COMMENT 'Distinct merchants of all spending payments; read with uniqExactMerge',
    uniq_countries AggregateFunction(uniqExact, String) COMMENT 'Distinct countries of all spending payments; read with uniqExactMerge'
)
ENGINE = AggregatingMergeTree
ORDER BY (client_id, day)
COMMENT 'Daily spending per client, filled by client_daily_mv on insert into payments; always read with GROUP BY client_id, day';

CREATE MATERIALIZED VIEW IF NOT EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily_mv
TO ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily
AS SELECT
    client_id,
    toDate(ts) AS day,
    count() AS total_cnt,
    countIf(status = 'approved') AS approved_cnt,
    countIf(status = 'declined') AS declined_cnt,
    sumIf(amount_kopecks, status = 'approved') AS sum_kopecks,
    maxIf(amount_kopecks, status = 'approved') AS max_kopecks,
    uniqExactState(merchant_id) AS uniq_merchants,
    uniqExactState(country) AS uniq_countries
FROM ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.payments
WHERE operation != 'transfer_in'
GROUP BY client_id, day;

-- +goose Down
DROP VIEW IF EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily_mv;
DROP TABLE IF EXISTS ${CLICKHOUSE_DB?set CLICKHOUSE_DB}.client_daily;
