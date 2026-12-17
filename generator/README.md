# generator

Synthetic payments generator for antifraud-copilot: builds a world of clients, cards and merchants,
generates their payments, injects fraud episodes, raises rule-based alerts and writes the dataset
to ClickHouse, then prints a report.

## Run

From the repo root, with infra up (`make up`):

```bash
make gen                                   # seed 42, 1000 clients, 30 days, into ClickHouse
make gen GEN_ARGS="--seed 7 --clients 200"
make gen GEN_ARGS="--dry-run"              # generate and report, write nothing to ClickHouse
```

From `generator/` the same command is `uv run generator [flags]` (or `uv run python -m generator`).

| Flag            | Default             | Meaning                                                    |
|-----------------|---------------------|------------------------------------------------------------|
| `--seed`        | 42                  | same seed, same dataset, down to every payment id          |
| `--clients`     | 1000                | number of clients                                          |
| `--days`        | 30                  | days of history from 2026-11-01, at least 3                |
| `--victim-rate` | 0.01                | share of clients hit by a fraud episode                    |
| `--ch-url`      | `CLICKHOUSE_*` env  | `http://user@host:8123/database`, see below                |
| `--alerts`      | `data/alerts.jsonl` | where alerts go, as JSON Lines (gitignored)                |
| `--dry-run`     | off                 | skip ClickHouse entirely                                   |
| `--sink`        | `clickhouse`        | `kafka` sends payments to topic `payments` (`KAFKA_BROKERS`) in time order, key `client_id`, with the client's time zone; labels still go to ClickHouse |

Exit codes: 0 done, 1 ClickHouse error (one line on stderr, no traceback), 2 bad flags or settings.

Exit codes: 0 done, 1 ClickHouse error, 2 bad flags or settings, 3 Kafka error (`--sink kafka`).

## Where the data goes

- `antifraud.payments`: every payment, the table the agent queries.
- `antifraud_truth.fraud_labels`: which payments are fraud. A separate database, so that read access
  to `antifraud` never reveals the answers.

Each run empties both tables and writes them again, so reruns never duplicate rows, and any past
run can be rebuilt from its seed. Connection settings come from `CLICKHOUSE_*` in the environment or
the repo's `.env`: `CLICKHOUSE_PASSWORD` is required, the rest default to the values in
`.env.example`. `--ch-url` overrides them, except the password: a URL with one is rejected, since
flags show in the process list; its database also moves labels to `<database>_truth`
(or `?truth_database=name`), so pointing at another database never touches the default labels.

## Develop

From the repo root: `make py-lint py-test`, `make py-fmt`; `make py-test-integration` runs the
tests marked `integration` against a running ClickHouse, in throwaway databases.
