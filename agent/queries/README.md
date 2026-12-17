# Agent query catalog

Read-only SQL the agent runs against ClickHouse as `agent_ro`. Each file is one agent tool (`src/agent/tools/catalog.py`): the LLM picks a tool and fills its window parameters instead of writing SQL; `client_id` and the upper bound of `at` come from the case, never from the model.

| query | parameters | returns | catches |
|---|---|---|---|
| `client_history` | `client_id`, `at`, `days` | the client's payments in `(at - days, at]`, newest first, up to 200 | context for any case |
| `client_baseline` | `client_id`, `at`, `days` | usual behaviour from `client_daily` over the `days` before the day of `at`: active days, payments per active day, average and max approved check, merchants, countries | amounts far above the usual check (ATO, card testing cash-out) |
| `velocity` | `client_id`, `at`, `minutes` | spending in `(at - minutes, at]`: count, declined, sums, merchants, cards | card testing |
| `new_entities` | `client_id`, `at`, `days`, `hours` | merchants, devices and countries first seen in `(at - hours, at]`, with `days` of history before | ATO: new device, new country |
| `geo_jumps` | `client_id`, `at`, `days` | consecutive spending payments in different countries, with the gap in minutes | ATO, money mule cash-out abroad |
| `in_then_out` | `client_id`, `at`, `days`, `hours` | approved incoming transfers followed within `hours` by approved outgoing payments of at least 80% of the amount | money mule |

Parameter types: `client_id UUID`, `at DateTime64(3, 'UTC')`, `days`, `hours`, `minutes` `UInt16`. `at` is the moment under investigation, usually the alert's payment; every query reads only up to and including it, never `now()`.

## Rules for a new query

- ClickHouse server-side parameters only (`{name:Type}`), never string formatting: values travel apart from the SQL and are type-checked by the server.
- Filter by `client_id` and a time window on both sides, so the primary key `(client_id, ts)` cuts the read to a granule or two.
- A fixed `LIMIT` well under 10 000: `agent_ro` fails, not truncates, past `max_result_rows`. A query that returns a list ends in `LIMIT N+1`: the tool returns N rows and sets `truncated` when the extra row came back. Aggregates end in `LIMIT 1`.
- Money stays integer kopecks: `intDiv`, and percentages as `out * 10 >= in * 8`.
- No database prefix and no trailing `;`. Incoming transfers are not the client's own actions, so behaviour queries skip `transfer_in`.

## Tests

`agent/tests/test_agent_queries.py`: a static check of every file, then, as `agent_ro`, each query against every labelled episode of the scenario it targets. Only the test reads `fraud_labels`, as the owner. `EXPLAIN indexes = 1` is checked too: every read goes through the primary key starting with `client_id` and touches at most 2 granules per part. Needs `make up migrate gen`.

## Benchmark

Timings on 1M payments, right after `make gen` and on a merged table, with granules read: [docs/benchmarks.md](../../docs/benchmarks.md).
