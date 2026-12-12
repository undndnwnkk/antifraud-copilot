SELECT
    uniqExact(day) AS active_days,
    sum(total_cnt) AS payments_cnt,
    sum(approved_cnt) AS approved_payments_cnt,
    sum(declined_cnt) AS declined_payments_cnt,
    round(sum(total_cnt) / nullIf(uniqExact(day), 0), 2) AS payments_per_active_day,
    intDiv(sum(sum_kopecks), nullIf(sum(approved_cnt), 0)) AS avg_check_kopecks,
    max(max_kopecks) AS max_check_kopecks,
    uniqExactMerge(uniq_merchants) AS merchants,
    uniqExactMerge(uniq_countries) AS countries
FROM client_daily
WHERE client_id = {client_id:UUID}
  AND day >= toDate({at:DateTime64(3, 'UTC')}) - {days:UInt16}
  AND day < toDate({at:DateTime64(3, 'UTC')})
LIMIT 1
