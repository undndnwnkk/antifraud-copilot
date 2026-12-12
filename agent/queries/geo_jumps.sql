SELECT
    payment_id,
    ts,
    prev_ts,
    prev_country,
    country,
    dateDiff('minute', prev_ts, ts) AS minutes_since_prev
FROM (
    SELECT
        id AS payment_id,
        ts,
        country,
        lagInFrame(country) OVER w AS prev_country,
        lagInFrame(ts) OVER w AS prev_ts,
        row_number() OVER w AS rn
    FROM payments
    WHERE client_id = {client_id:UUID}
      AND ts > {at:DateTime64(3, 'UTC')} - INTERVAL {days:UInt16} DAY
      AND ts <= {at:DateTime64(3, 'UTC')}
      AND operation != 'transfer_in'
    WINDOW w AS (ORDER BY ts, id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
)
WHERE rn > 1 AND country != prev_country
ORDER BY ts
LIMIT 300
