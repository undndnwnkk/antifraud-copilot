# generator

Synthetic payments generator for antifraud-copilot.

```bash
uv sync                                  # create .venv from uv.lock
uv run python -m generator               # print a summary of the generated world
uv run python -m generator --sink ch     # also write to ClickHouse (needs make up)
```

`--sink ch` truncates and refills `antifraud.payments` and `antifraud_truth.fraud_labels`, so reruns
do not duplicate rows, and writes rule-based alerts to `data/alerts.jsonl` (gitignored) with their recall
over fraud episodes. Labels sit in their own database so that read access to `antifraud` never
reveals them. Connection settings come from `CLICKHOUSE_*` in the environment or the repo's
`.env`: `CLICKHOUSE_PASSWORD` is required, the rest default to the values in `.env.example`.

From the repo root: `make py-lint py-test`, `make py-fmt`; `make py-test-integration` runs the
tests marked `integration` against a running ClickHouse.
