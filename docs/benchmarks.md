# Benchmarks

All numbers below were measured on one machine, on 2026-12-12.

| | |
|---|---|
| CPU | AMD Ryzen 5 7535HS, 6 cores / 12 threads |
| RAM | 14 GiB |
| Disk | NVMe SSD |
| OS | Fedora, Linux 7.2.11 |
| ClickHouse | 26.8.61.11 in Docker 29.9.1, container limited to 2 GiB |
| Python | 3.12.16, `clickhouse-connect` over HTTP |

Dataset: `make gen GEN_ARGS="--clients 16000"`, 30 days, 1,011,939 payments, 1,166 fraud labels.

## How it was measured

- **Generation and insert:** `make gen GEN_ARGS="--clients 16000"` run 5 times in a row; each stage's wall time comes from the generator's own report; the table shows the median of the 5 runs. `sink` is the insert into ClickHouse: truncating the tables, writing payments in batches of 10,000 (which also fills `client_daily` through its materialized view), writing labels and the alerts file.
- **Queries:** server-side time from `system.query_log` (`event_time_microseconds - query_start_time_microseconds`), median of 20 runs. Two states of the table:
  - *after gen*: right after `make gen`, while `payments` still has 8 unmerged parts;
  - *merged*: after `OPTIMIZE TABLE ... FINAL`, one part per table, the state background merges converge to.
- **MV vs raw:** average daily spending of a client over 30 days, from `client_daily` against the same aggregate straight from `payments`; both return the same numbers. *One client* is the client with the most payments, 20 runs; *all clients* groups the whole window, 20 runs. Run as the owner.
- **Agent queries** (`agent/queries/*.sql`): as `agent_ro`, 20 different clients, one run each, `at` = the client's last payment, `days = 30`, `hours = 24`, `minutes = 30`. Granules are read from `EXPLAIN indexes = 1`, primary key section, on the merged table.

## Results

| measurement | median, after gen | median, merged | max, merged | rows read, merged | granules read, merged |
|---|---|---|---|---|---|
| generate: world | 0.31 s | | | | |
| generate: payments | 15.62 s | | | | |
| generate: fraud | 0.67 s | | | | |
| generate: alerts | 1.68 s | | | | |
| insert into ClickHouse (`sink`) | 13.64 s | | | | |
| generate and insert, total | 31.98 s | | | | |
| MV, one client | 4.92 ms | 3.41 ms | | 8,192 | |
| raw, one client | 11.44 ms | 4.42 ms | | 8,192 | |
| MV, all clients | 28.63 ms | 25.88 ms | | 373,671 | |
| raw, all clients | 81.89 ms | 72.41 ms | | 1,011,939 | |
| `client_history` | 19.1 ms | 6.2 ms | 7.4 ms | 16,384 | 1 of 128 |
| `client_baseline` | 12.9 ms | 8.0 ms | 9.2 ms | 8,192 | 1 of 46 |
| `velocity` | 5.0 ms | 4.1 ms | 4.5 ms | 8,192 | 1 of 128 |
| `new_entities` | 27.4 ms | 10.4 ms | 12.5 ms | 24,576 | 1 of 128, three reads |
| `geo_jumps` | 11.7 ms | 5.0 ms | 5.8 ms | 8,192 | 1 of 128 |
| `in_then_out` | 21.4 ms | 8.0 ms | 9.1 ms | 16,384 | 1 of 128, two reads |

## Reading the numbers

- Every agent query stays under 100 ms in both states; the slowest single run right after gen was 30.9 ms (`new_entities`).
- Right after gen each query reads one granule per unmerged part, 8 instead of 1, which is why it is 2–3 times slower than on the merged table. The primary key still narrows every part to the client's rows.
- The MV pays off on wide scans: over all clients it reads 2.7 times fewer rows and is about 3 times faster. For one client the raw table is already narrowed by `ORDER BY (client_id, ts)`, so on a merged table both read a single granule.
- Insert runs at about 74,000 payments per second, materialized view included; generation itself, mostly Python object creation, takes slightly longer than the insert.
