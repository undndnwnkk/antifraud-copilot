# Progress

What is done, what was measured, what is left. Numbers here are real runs only, each with its date and setup; machine details are in [benchmarks.md](benchmarks.md).

## Done

| phase | what | PR |
|---|---|---|
| 0 | Repo skeleton, Go services with `/healthz`, local infra in Docker Compose (Kafka, ClickHouse, Redis, Postgres, Keycloak), `make smoke` | main |
| 1 | Python generator of synthetic payments with fraud scenarios (card testing, ATO, money mule), ground truth in `antifraud_truth` | main |
| 2 | goose migrations, `client_daily` materialized view, read-only `agent_ro`, six agent SQL queries with benchmarks | #1 |
| 3 | The agent: typed tools, tool loop with streaming, `Dossier`, LangGraph review graph with `interrupt`, case store stub, `agent_ro` quota, MCP server | phase 3 PR |

### Phase 3 in detail

- [x] Tools over `agent/queries/*.sql` with pydantic inputs and rows, `Registry`, validation and ClickHouse errors returned to the model as text, `truncated` flag (list queries fetch `LIMIT N+1`). `client_id` and the latest `at` come from the case, never from the model.
- [x] Manual tool loop with streaming (`agent/src/agent/loop.py`): limits on steps, tool calls and time; refusal, `max_tokens` and provider errors end the investigation as failed; token usage and cost in nano-USD.
- [x] `Dossier`: recommendation (`likely_fraud` / `needs_review` / `likely_legit`), scenario, risk score, evidence citing refs of real tool results; cited payment ids are checked against those results. No decision field.
- [x] LangGraph graph `investigate → human_review → record_decision`; `human_review` waits in `interrupt` until an analyst `Decision` comes in. SQLite checkpointer, so a review can wait across processes.
- [x] Case store stub on fixtures from the generator's `alerts.jsonl` (`FixtureCaseStore`), CLI `agent cases | investigate | decide | show`.
- [x] ClickHouse quota `agent_quota` for `agent_ro`; tests that `agent_ro` cannot write, lift its settings or read `antifraud_truth`.
- [x] Bonus: MCP server `agent mcp` with the same six tools over stdio.
- [x] Opt-in end-to-end test against the real LLM: `make py-test-llm`.

## Measurements

### Agent, first live runs (2026-12-17)

Setup: `claude-opus-5-5`, effort `medium`, automatic prompt caching, default dataset (`make gen`: 1,000 clients, 63,793 payments, 10 fraud episodes, 1,229 alerts). Six cases picked by script, each run once: for each scenario the latest alert whose payment is labelled with it, and three alerts on unlabelled payments, all of them `amount_spike` (the only rule with false alerts in this dataset). This is a smoke check of the pipeline, not an eval: the eval set and metrics are phase 5.

| case | recommendation | risk | turns | tool calls | wall time | input / output tokens | cost |
|---|---|---|---|---|---|---|---|
| card testing | likely_fraud, card_testing | 92 | 2 | 3 | 20.0 s | 13,212 / 2,177 | $0.0923 |
| ATO | likely_fraud, ato | 92 | 3 | 5 | 14.3 s | 16,921 / 1,572 | $0.0678 |
| money mule | likely_fraud, money_mule | 85 | 3 | 5 | 24.1 s | 21,670 / 2,629 | $0.1136 |
| false alert | likely_legit | 15 | 2 | 4 | 14.1 s | 9,885 / 1,582 | $0.0637 |
| false alert | needs_review, other | 60 | 3 | 6 | 16.8 s | 14,372 / 1,842 | $0.0670 |
| false alert | likely_legit | 30 | 3 | 6 | 18.7 s | 15,132 / 1,905 | $0.0716 |

- All 6 completed with a dossier that passed the evidence check on the first submit; no tool call was rejected.
- Median wall time 17.8 s (max 24.1 s), median cost $0.0697, total $0.4759. Input tokens include cache reads and writes.
- Tool calls (29) took 11.0 ms median, 17.9 ms max, measured in `Registry` around the ClickHouse query, as `agent_ro`.
- An earlier run on the *first* alert of a card testing episode recommended `likely_legit`: at that moment only one small payment from a new device exists, and the agent never sees past the alert. The eval set in phase 5 has to label alerts by what is visible at alert time, or judge by episode.

## Left

- Phase 4: RAG over fraud policies and typologies (Ollama `bge-m3`, pgvector), tools `search_policies`, `search_similar_cases`.
- Phase 5: eval set from ground truth, metrics (recommendation accuracy, evidence completeness, latency, cost), Claude vs a local model, CI on a small set; Langfuse, Prometheus, Grafana.
- Phase 6: Go services ingest, scoring, case-api, gateway; generator to Kafka; the agent on the real case-api with Client Credentials.
- Phases 7–9: analyst UI, DevOps (Docker, Helm, kind, Terraform, CI), final README.

## Simplifications

- Tool calls of one turn run one after another, not in parallel: `Registry` numbers refs in call order, and each query takes about 10 ms. The ClickHouse client itself runs without sessions and takes concurrent queries (the MCP server relies on it).
- The case store is JSON files next to a SQLite checkpointer; case-api with Postgres replaces it in phase 6.
- The MCP server takes any `client_id`: it is meant for an analyst's own MCP client and still runs as `agent_ro` under the quota. It is not exposed over the network.
- `agent mcp` reads the same settings as the agent, so LLM settings must be present even though it does not call the LLM.
