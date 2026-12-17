WITH
    incoming AS (
        SELECT id, ts, amount_kopecks
        FROM payments
        WHERE client_id = {client_id:UUID}
          AND ts > {at:DateTime64(3, 'UTC')} - INTERVAL {days:UInt16} DAY
          AND ts <= {at:DateTime64(3, 'UTC')}
          AND operation = 'transfer_in'
          AND status = 'approved'
    ),
    outgoing AS (
        SELECT ts, amount_kopecks
        FROM payments
        WHERE client_id = {client_id:UUID}
          AND ts > {at:DateTime64(3, 'UTC')} - INTERVAL {days:UInt16} DAY
          AND ts <= {at:DateTime64(3, 'UTC')}
          AND operation != 'transfer_in'
          AND status = 'approved'
    )
SELECT
    i.id AS in_payment_id,
    i.ts AS in_ts,
    i.amount_kopecks AS in_kopecks,
    sum(o.amount_kopecks) AS out_kopecks,
    count() AS out_cnt,
    max(o.ts) AS last_out_ts
FROM incoming AS i
CROSS JOIN outgoing AS o
WHERE o.ts > i.ts
  AND o.ts <= i.ts + INTERVAL {hours:UInt16} HOUR
GROUP BY i.id, i.ts, i.amount_kopecks
HAVING out_kopecks * 10 >= in_kopecks * 8
ORDER BY in_ts
LIMIT 301
