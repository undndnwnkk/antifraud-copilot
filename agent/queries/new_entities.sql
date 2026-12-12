WITH history AS (
    SELECT ts, merchant_id, device_id, country
    FROM payments
    WHERE client_id = {client_id:UUID}
      AND ts > {at:DateTime64(3, 'UTC')} - INTERVAL {days:UInt16} DAY
      AND ts <= {at:DateTime64(3, 'UTC')}
      AND operation != 'transfer_in'
)
SELECT kind, entity, first_seen, payments_cnt
FROM (
    SELECT 'merchant' AS kind, toString(merchant_id) AS entity, min(ts) AS first_seen, count() AS payments_cnt
    FROM history
    GROUP BY merchant_id
    UNION ALL
    SELECT 'device' AS kind, toString(assumeNotNull(device_id)) AS entity, min(ts) AS first_seen, count() AS payments_cnt
    FROM history
    WHERE device_id IS NOT NULL
    GROUP BY device_id
    UNION ALL
    SELECT 'country' AS kind, country AS entity, min(ts) AS first_seen, count() AS payments_cnt
    FROM history
    GROUP BY country
)
WHERE first_seen > {at:DateTime64(3, 'UTC')} - INTERVAL {hours:UInt16} HOUR
ORDER BY first_seen, kind, entity
LIMIT 300
