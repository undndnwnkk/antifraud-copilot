# Agent query catalog

Read-only SQL the agent runs against ClickHouse as `agent_ro`. Each file becomes one agent tool in phase 3, so the LLM picks a query and fills its parameters instead of writing SQL.

| query | parameters | returns | catches |
|---|---|---|---|
| `client_history` | `client_id`, `at`, `days` | the client's payments in `(at - days, at]`, newest first, up to 1000 | context for any case |
| `client_baseline` | `client_id`, `at`, `days` | usual behaviour from `client_daily` over the `days` before the day of `at`: active days, payments per active day, average and max approved check, merchants, countries | amounts far above the usual check (ATO, card testing cash-out) |
| `velocity` | `client_id`, `at`, `minutes` | spending in `(at - minutes, at]`: count, declined, sums, merchants, cards | card testing |
| `new_entities` | `client_id`, `at`, `days`, `hours` | merchants, devices and countries first seen in `(at - hours, at]`, with `days` of history before | ATO: new device, new country |
| `geo_jumps` | `client_id`, `at`, `days` | consecutive spending payments in different countries, with the gap in minutes | ATO, money mule cash-out abroad |
| `in_then_out` | `client_id`, `at`, `days`, `hours` | approved incoming transfers followed within `hours` by approved outgoing payments of at least 80% of the amount | money mule |

Parameter types: `client_id UUID`, `at DateTime64(3, 'UTC')`, `days`, `hours`, `minutes` `UInt16`. `at` is the moment under investigation, usually the alert's payment; every query reads only up to and including it, never `now()`.

## Rules for a new query

- ClickHouse server-side parameters only (`{name:Type}`), never string formatting: values travel apart from the SQL and are type-checked by the server.
- Filter by `client_id` and a time window on both sides, so the primary key `(client_id, ts)` cuts the read to a granule or two.
- A fixed `LIMIT` well under 10 000: `agent_ro` fails, not truncates, past `max_result_rows`.
- Money stays integer kopecks: `intDiv`, and percentages as `out * 10 >= in * 8`.
- No database prefix and no trailing `;`. Incoming transfers are not the client's own actions, so behaviour queries skip `transfer_in`.

## Tests

`generator/tests/test_agent_queries.py`: a static check of every file, then, as `agent_ro`, each query against every labelled episode of the scenario it targets. Only the test reads `fraud_labels`, as the owner. `EXPLAIN indexes = 1` is checked too: every read goes through the primary key starting with `client_id` and touches at most 4 granules. Needs `make up migrate gen`.

## Benchmark

1,011,939 payments (`make gen GEN_ARGS="--clients 16000"`), 20 clients per query, run as `agent_ro` with `days = 30`, `hours = 24`, `minutes = 30`; server time from `system.query_log`.

| query | median ms | max ms | median rows read | granules read / total, per table read |
|---|---|---|---|---|
| `client_history` | 5.4 | 6.1 | 16,384 | 1/128 |
| `client_baseline` | 7.2 | 8.4 | 8,192 | 1/46 |
| `velocity` | 4.1 | 4.7 | 8,192 | 1/128 |
| `new_entities` | 10.6 | 11.6 | 24,576 | 1/128, 1/128, 1/128 |
| `geo_jumps` | 4.2 | 4.8 | 8,192 | 1/128 |
| `in_then_out` | 7.5 | 8.8 | 16,384 | 1/128, 1/128 |

`new_entities` and `in_then_out` read `payments` several times because ClickHouse inlines a `WITH` subquery at each use; each read is still one granule.
