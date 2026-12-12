SELECT
    count() AS payments_cnt,
    countIf(status = 'declined') AS declined_cnt,
    sum(amount_kopecks) AS sum_kopecks,
    sumIf(amount_kopecks, status = 'approved') AS approved_kopecks,
    uniqExact(merchant_id) AS merchants,
    uniqExact(card_id) AS cards,
    min(ts) AS first_ts,
    max(ts) AS last_ts
FROM payments
WHERE client_id = {client_id:UUID}
  AND ts > {at:DateTime64(3, 'UTC')} - INTERVAL {minutes:UInt16} MINUTE
  AND ts <= {at:DateTime64(3, 'UTC')}
  AND operation != 'transfer_in'
LIMIT 1
