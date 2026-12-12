SELECT
    id,
    ts,
    operation,
    status,
    amount_kopecks,
    currency,
    merchant_id,
    mcc,
    country,
    device_id,
    card_id,
    counterparty_id
FROM payments
WHERE client_id = {client_id:UUID}
  AND ts > {at:DateTime64(3, 'UTC')} - INTERVAL {days:UInt16} DAY
  AND ts <= {at:DateTime64(3, 'UTC')}
ORDER BY ts DESC
LIMIT 1000
