# Progress

What is done, what was measured, what is left. Numbers here are real runs only, each with its date and setup; machine details are in [benchmarks.md](benchmarks.md).

## Done

| phase | what | PR |
|---|---|---|
| 0 | Repo skeleton, Go services with `/healthz`, local infra in Docker Compose (Kafka, ClickHouse, Redis, Postgres, Keycloak), `make smoke` | main |
| 1 | Python generator of synthetic payments with fraud scenarios (card testing, ATO, money mule), ground truth in `antifraud_truth` | main |
| 2 | goose migrations, `client_daily` materialized view, read-only `agent_ro`, six agent SQL queries with benchmarks | #1 |
| 3.1 | Agent skeleton: settings from env, `LLMProvider` protocol, Anthropic provider, Ollama stub | phase 3 PR |

## In progress: phase 3, the agent

- [ ] Tools over `agent/queries/*.sql` with pydantic inputs, `Registry`, validation errors returned to the model, `truncated` flag
- [ ] Manual tool loop with streaming
- [ ] `Dossier`: recommendation, risk score, evidence with references to tool results
- [ ] LangGraph graph with `interrupt` for the analyst's decision
- [ ] Case store stub on fixtures from the generator's alerts
- [ ] ClickHouse quota for `agent_ro`
- [ ] Bonus: MCP server with the same tools

## Measurements

None yet for phase 3.

## Left

Phases 4–9: RAG over policies and similar cases, evals and observability, Go services (ingest, scoring, case-api, gateway), analyst UI, DevOps (Docker, Helm, kind, Terraform, CI), final README.

## Simplifications

None yet.
